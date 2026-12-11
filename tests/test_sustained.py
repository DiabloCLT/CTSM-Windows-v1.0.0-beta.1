import json
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

import psutil

from ctsm import core, desktop_bridge, mod_artwork, mods, supervisor
from ctsm.fabric_versions import matches, minecraft_version
from ctsm.logfiles import follow
from ctsm.monitor import Monitor, committed_heap
from ctsm.soak import Child, summarize


class Sustained(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        state = patch.object(core, "STATE", self.root / "state")
        state.start()
        self.addCleanup(state.stop)

    def test_fabric_ranges_wildcards_and_opaque_versions(self):
        for version, predicate, expected in (
            ("1.2.0.5", "1.2.0.x", True), ("1.2.1-beta.1", "1.2.0.x", False),
            ("1.2-beta.2", ">=1.2-beta.1 <1.2", True), ("1.2-beta.11", "<1.2-beta.2", False),
            ("1.2.0+build", "=1.2", True), ("1.2", [">1.3", "1.2.X"], True),
            ("1.0", ">=2.0 || <3.0", None), ("1.2", ">1.x", None),
            ("26w01a", ">=1.21", None), ("nightly", "=nightly", True),
            ("1.2", "~1.2.0 >=1.2", True), (None, "", True),
        ):
            with self.subTest(version=version, predicate=predicate):
                self.assertIs(matches(version, predicate), expected)
        self.assertEqual(minecraft_version("1.21-pre2"), "1.21-beta.2")
        self.assertEqual(minecraft_version("1.16-rc1"), "1.16-rc.9")

    def test_inventory_cache_invalidates_when_jar_changes(self):
        folder = self.root / "mods"
        folder.mkdir()
        jar = folder / "test.jar"
        cache = desktop_bridge.InventoryCache()
        def write(version):
            with zipfile.ZipFile(jar, "w") as archive:
                archive.writestr("fabric.mod.json", json.dumps({"id": "test", "version": version}))
        write("1.0")
        with patch.object(mods, "read_archive", wraps=mods.read_archive) as read:
            self.assertEqual(cache.inventory(self.root, "1.21")[0]["version"], "1.0")
            self.assertEqual(cache.inventory(self.root, "1.21")[0]["version"], "1.0")
            self.assertEqual(read.call_count, 1)
            write("2.0")
            self.assertEqual(cache.inventory(self.root, "1.21")[0]["version"], "2.0")
            self.assertEqual(read.call_count, 2)

    def test_artwork_budget_preserves_existing_entries(self):
        existing = self.root / "existing.image"
        existing.write_bytes(b"1234")
        with patch.object(mod_artwork, "CACHE_LIMIT", 5):
            mod_artwork.cache_write(self.root / "new.image", b"abcd")
            self.assertFalse((self.root / "new.image").exists())
            self.assertEqual(existing.read_bytes(), b"1234")

    def test_jvm_fallback_formats_and_collectors(self):
        self.assertEqual(committed_heap("warning\nOC NGC OGC\n- 1,5 2.0\n"), 3584)
        self.assertEqual(committed_heap("OC EC S1C S0C\n4 3 2 1\n"), 10 * 1024)
        for collector in ("UseG1GC", "UseParallelGC", "UseZGC"):
            with self.subTest(collector=collector):
                monitor = Monitor()
                process = Mock(pid=25)
                process.create_time.return_value = 100
                process.cmdline.return_value = ["java", "-XX:MaxHeapSize=128M", f"-XX:+{collector}", "-jar", "fixture.jar"]
                with (patch.object(monitor, "jvm_tool", return_value="/usr/bin/jstat"),
                      patch("ctsm.monitor.subprocess.check_output", return_value="NGC OGC\n512 1024\n") as jstat):
                    result = monitor.heap_usage(process, 5)
                    self.assertEqual(result["heap_max"], 128 * 1024**2)
                    self.assertEqual(result["heap_committed"], None if collector == "UseZGC" else 1536 * 1024)
                    monitor.heap_usage(process, 6)
                    self.assertEqual(jstat.call_count, 0 if collector == "UseZGC" else 1)

    def test_inaccessible_jvm_and_no_tool_preserve_unknown_values(self):
        monitor = Monitor()
        process = Mock(pid=25)
        process.create_time.return_value = 100
        process.cmdline.side_effect = psutil.AccessDenied(25)
        self.assertTrue(all(value is None for value in monitor.heap_usage(process, 1).values()))
        process.cmdline.side_effect = None
        process.cmdline.return_value = ["java", "-Xmx64M", "-jar", "fixture.jar"]
        with patch.object(monitor, "jvm_tool", return_value=None):
            reading = monitor.heap_usage(process, 200)
        self.assertEqual(reading["heap_max"], 64 * 1024**2)
        self.assertIsNone(reading["heap_committed"])

    def test_log_reader_resumes_without_replaying_delivered_line(self):
        path = self.root / "java-live.log"
        path.write_bytes(b"first\nsecond\n")
        process = Mock()
        process.poll.return_value = None
        lines = follow(path, process)
        self.addCleanup(lines.close)
        self.assertEqual(next(lines), (b"first\n", False))
        stat = Path.stat
        attempts = 0
        def outage(target, *args, **kwargs):
            nonlocal attempts
            attempts += 1
            if target == path and attempts == 1:
                raise PermissionError("fixture sem acesso")
            return stat(target, *args, **kwargs)
        with (patch.object(Path, "stat", outage), patch("ctsm.logfiles.time.sleep"),
              self.assertLogs("ctsm.logfiles", level="WARNING")):
            self.assertEqual(next(lines), (b"second\n", False))

    def test_playit_reconnect_refreshes_cached_log(self):
        manager = supervisor.Manager(self.root)
        manager.agent_logs.write_text("primeiro\n")
        running = {"state": "running", "data": {"tunnels": []}}
        with (patch.object(manager, "playit_command", side_effect=[running, ConnectionRefusedError(), running]),
              patch.object(manager, "attach_agent_logs"), patch.object(manager, "find_agent", return_value=False)):
            manager.poll_agent()
            self.assertEqual(list(manager.playit_lines), ["primeiro"])
            manager.poll_agent()
            self.assertEqual(manager.agent_status, "Parado")
            manager.agent_logs.write_text("segundo\n")
            manager.poll_agent()
            self.assertEqual(manager.agent_status, "Conectado")
            self.assertEqual(list(manager.playit_lines), ["segundo"])

    def test_sample_failure_does_not_disconnect_supervisor(self):
        worker = desktop_bridge.Poller(self.root)
        snapshot = {"pid": None, "stream": "fixture", "state": "offline"}
        with (patch.object(supervisor, "request", return_value=snapshot),
              patch.object(worker.monitor, "sample", side_effect=[PermissionError("fixture"), {"cpu": 0}])):
            first = worker.poll({})
            self.assertEqual(first["snapshot"], snapshot)
            self.assertIsNone(first["sample"])
            self.assertIn("indisponível", worker.poll({})["telemetry_error"])
            worker.next_sample = 0
            self.assertIsNone(worker.poll({})["telemetry_error"])

    def test_partial_frame_and_safe_cancellation(self):
        code = "import sys; sys.stdin.readline(); sys.stdout.write(chr(123)); sys.stdout.flush()"
        with (self.root / "fixture.log").open("wb") as log:
            child = Child([sys.executable, "-c", code], log)
            self.addCleanup(child.close)
            with self.assertRaises(ConnectionResetError):
                child.exchange({"fixture": True}, threading.Event())
            child.close()
        destination = self.root / "results"
        process = subprocess.Popen(
            [sys.executable, "-m", "ctsm.soak", "--smoke-seconds", "30",
             "--interval", ".5", "--cycle-seconds", "2", "--output", str(destination)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            line = process.stdout.readline()
            self.assertIn("Resultados em", line)
            process.send_signal(signal.SIGTERM)
            output, errors = process.communicate(timeout=8)
            self.assertEqual(process.returncode, 0, errors + output)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
            process.stdout.close()
            process.stderr.close()
        result, = destination.glob("*/summary.json")
        self.assertEqual(json.loads(result.read_text())["status"], "cancelled")

    def test_growth_is_only_a_signal_and_needs_sustained_increases(self):
        def rows(values):
            return [{"rss_mib": value, "cpu_core_pct": None, "threads": 1, "fds": 4, "children": 0}
                    for value in values]
        self.assertFalse(summarize(rows([20] * 3 + [25] * 3 + [20] * 3))["sustained_rss_growth_signal"])
        self.assertTrue(summarize(rows([20] * 3 + [22] * 3 + [24] * 3))["sustained_rss_growth_signal"])

