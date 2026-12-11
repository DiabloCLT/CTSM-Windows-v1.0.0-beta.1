import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from ctsm import core, desktop_bridge, mods, supervisor
from ctsm.diagnostics import Diagnostics
from ctsm.monitor import Monitor, committed_heap, heap_flag


class Monitoring(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.root = root / "server"
        self.root.mkdir()
        state = patch.object(core, "STATE", root / "state")
        state.start()
        self.addCleanup(state.stop)

    def test_monitor_replaces_pid_and_distinguishes_first_cpu_from_zero(self):
        monitor = Monitor()
        with (subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"]) as first,
              subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"]) as second,
              patch.object(monitor, "read_gpu", return_value={})):
            try:
                a = monitor.sample(self.root, first.pid)["server"]
                self.assertIsNone(a["cpu"])
                self.assertGreater(a["ram"], 0)
                self.assertIsNotNone(monitor.sample(self.root, first.pid)["server"]["cpu"])
                b = monitor.sample(self.root, second.pid)["server"]
                self.assertIsNone(b["cpu"])
                self.assertNotEqual(a["identity"], b["identity"])
                self.assertNotIn(first.pid, monitor.tracked)
                self.assertIsNone(monitor.sample(self.root, None)["server"])
                self.assertNotIn(second.pid, monitor.tracked)
            finally:
                first.terminate()
                second.terminate()

    def test_heap_is_available_only_from_measured_capacity_or_explicit_flags(self):
        self.assertEqual(committed_heap("OCM NGC OGC\n0 512 1024\n"), 1536 * 1024)
        self.assertIsNone(committed_heap("NGC OGC\nNaN -\n"))
        self.assertIsNone(committed_heap("NGC OGC\n0 0\n"))
        self.assertEqual(heap_flag(["-Xmx1G", "-Xmx512m"], "-Xmx"), 512 * 1024**2)
        self.assertIsNone(heap_flag([], "-Xmx"))

    def test_poll_failure_then_reconnect_with_new_pid_forces_new_sample(self):
        old = {"state": "online", "pid": 21, "stream": "first"}
        new = {"state": "offline", "pid": None, "stream": "second"}
        worker = desktop_bridge.Poller(self.root)
        with (patch.object(supervisor, "request", side_effect=[old, ConnectionResetError(), new, new]),
              patch.object(worker.monitor, "sample", return_value={}) as sample,
              patch.object(supervisor, "ensure") as ensure):
            first = worker.poll({})
            with self.assertRaises(ConnectionResetError):
                worker.poll({})
            hidden = worker.poll({"hidden": True})
            self.assertNotEqual(first["identity"], hidden["identity"])
            self.assertIsNone(hidden["sample"])
            worker.poll({})
            self.assertEqual([call.args[1] for call in sample.call_args_list], [21, None])
            ensure.assert_not_called()

    def test_tick_metrics_are_unavailable_offline_or_when_stale(self):
        manager = supervisor.Manager(self.root)
        manager.ready = True
        manager.parse("TPS from last 5s, 1m:")
        manager.parse("19.0, 18.0, 17.0")
        self.assertEqual(manager.snapshot(0)["tps"], 19.0)
        manager.tps_at -= 80
        self.assertIsNone(manager.snapshot(0)["tps"])
        manager.tps_at += 80
        manager.ready = False
        self.assertIsNone(manager.snapshot(0)["tps"])

    def test_diagnoses_evidence_once_and_ignores_chat(self):
        diagnostics = Diagnostics()
        evidence = "[00:00:01] [Server thread/WARN]: **** FAILED TO BIND TO PORT!"
        snapshot = {"stream": "one", "lines": [
            (1, "[00:00:00] [Server thread/INFO]: <Jogador> OutOfMemoryError"),
            (2, evidence), (3, evidence),
        ], "events": ["00:00:02  Java encerrou inesperadamente (código 1)."]}
        first = diagnostics.update(snapshot)
        self.assertEqual({problem["category"] for problem in first}, {"Porta", "Encerramento"})
        self.assertEqual(len(first), 2)
        self.assertEqual(next(issue for issue in first if issue["category"] == "Porta")["evidence"], evidence)
        self.assertEqual(diagnostics.update(snapshot), first)
        self.assertEqual(diagnostics.update({"stream": "two"}), [])

    def test_fabric_metadata_unknown_version_and_bad_archives(self):
        folder = self.root / "mods"
        folder.mkdir()

        def jar(name, metadata):
            with zipfile.ZipFile(folder / name, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("fabric.mod.json", json.dumps(metadata))
                archive.writestr("never-run.class", b"fixture")

        jar("valid.jar", {"id": "valid", "version": "1.0", "depends": {"minecraft": ">=1.21", "other": "*"}})
        jar("invalid.jar", {"id": "invalid", "depends": ["minecraft"]})
        (folder / "broken.jar").write_bytes(b"PK\x03\x04truncated")
        rows = {row["file"]: row for row in mods.inventory(self.root)}
        self.assertTrue(rows["valid.jar"]["fabric"])
        self.assertEqual(rows["valid.jar"]["missing"], ["other"])
        self.assertEqual(rows["valid.jar"]["warnings"], ["Compatibilidade com minecraft indeterminada"])
        known = {row["file"]: row for row in mods.inventory(self.root, "1.20")}
        self.assertEqual(known["valid.jar"]["incompatible"], ["minecraft"])
        for name in ("invalid.jar", "broken.jar"):
            self.assertIn("error", rows[name])

    def test_zip_index_limits_before_zipfile_parsing(self):
        path = self.root / "oversized.jar"
        with zipfile.ZipFile(path, "w") as jar:
            jar.writestr("fabric.mod.json", "{}")
        data = bytearray(path.read_bytes())
        offset = data.rindex(b"PK\x05\x06")
        data[offset + 12:offset + 16] = (9 * 1024**2).to_bytes(4, "little")
        path.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "Índice"):
            mods.read_archive(path)
