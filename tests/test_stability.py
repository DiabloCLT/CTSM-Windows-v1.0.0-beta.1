import io
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ctsm import core, mods, storage, supervisor
from ctsm.logfiles import capture, follow


class Stability(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / "server"
        self.world = self.root / "world"
        self.world.mkdir(parents=True)
        (self.world / "level.dat").write_bytes(b"fixture")
        state = patch.object(core, "STATE", self.base / "state")
        state.start()
        self.addCleanup(state.stop)
        self.manager = supervisor.Manager(self.root)

    def exchange(self, action):
        handler = supervisor.Handler.__new__(supervisor.Handler)
        handler.request = Mock()
        handler.request.getsockopt.return_value = struct.pack("3i", 1, supervisor.os.getuid(), 1)
        handler.server = SimpleNamespace(manager=self.manager)
        handler.rfile = io.BytesIO(json.dumps({"action": action}).encode() + b"\n")
        handler.wfile = io.BytesIO()
        handler.handle()
        return json.loads(handler.wfile.getvalue())

    def test_ipc_snapshot_and_ping_do_not_wait_for_slow_operations(self):
        entered, release = threading.Event(), threading.Event()

        def blocked():
            with self.manager.transition, self.manager.agent_gate:
                entered.set()
                release.wait(2)

        thread = threading.Thread(target=blocked, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(1))
        self.assertEqual(self.exchange("ping"), {"result": True})
        self.assertEqual(self.exchange("snapshot")["result"]["state"], "offline")
        self.assertIn("andamento", self.exchange("start")["error"])
        self.assertIn("andamento", self.exchange("start_agent")["error"])

    def test_restart_requires_explicit_confirmation(self):
        self.assertIn("Confirme", self.exchange("restart")["error"])

    def test_frames_enforce_deadline_size_and_complete_lines(self):
        def frame(data, limit=1024):
            return supervisor.Frames(io.BytesIO(data), Mock(), limit)
        with self.assertRaises(TimeoutError):
            frame(b'{"result": true}\n').read(time.monotonic() - 1)
        with self.assertRaises(ConnectionResetError):
            frame(b'{"result":').read(time.monotonic() + 1)
        with self.assertRaises(ValueError):
            frame(b"abcdefgh", limit=4).read(time.monotonic() + 1)
        frames = frame(b'1\n2\n')
        self.assertEqual(frames.read(time.monotonic() + 1), 1)
        self.assertEqual(frames.read(time.monotonic() + 1), 2)

    def test_modrinth_body_budget_rejects_oversize_and_expired_transfers(self):
        self.assertEqual(list(mods.http_chunks(io.BytesIO(b"ab"), 2, 1)), [b"ab"])
        with self.assertRaises(ValueError):
            list(mods.http_chunks(io.BytesIO(b"abc"), 2, 1))
        with self.assertRaises(TimeoutError):
            list(mods.http_chunks(io.BytesIO(b"ab"), 2, 0))

    def test_capture_rotates_recent_segments_and_keeps_legacy_log(self):
        legacy = self.base / "java.log"
        legacy.write_text("histórico")
        path = self.base / "java-live.log"
        with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'x' * 3500000)"],
                              stdout=subprocess.PIPE) as process:
            capture(process, path, {"log_mib": 1, "log_segments": 2})
            self.assertEqual(process.wait(timeout=2), 0)
        logs = list(self.base.glob("java-live.log*"))
        self.assertEqual(len(logs), 3)
        self.assertTrue(all(0 < entry.stat().st_size <= 1024**2 for entry in logs))
        self.assertEqual(legacy.read_text(), "histórico")

    def test_console_follows_rotation_without_replaying_old_segment(self):
        path = self.base / "java-live.log"
        path.write_bytes(b"antes\n")
        process = Mock()
        process.poll.return_value = None
        lines = follow(path, process, recovered=True)
        self.addCleanup(lines.close)
        self.assertEqual(next(lines), (b"antes\n", True))
        path.rename(path.with_suffix(".old"))
        path.write_bytes(b"depois\n")
        self.assertEqual(next(lines), (b"depois\n", False))
        process.poll.return_value = 0
        with self.assertRaises(StopIteration):
            next(lines)

    def test_unexpected_zero_exit_clears_java_state_without_restarting(self):
        manager = self.manager
        process = Mock(worker=None)
        process.wait.return_value = 0
        process.live_process.return_value = None
        manager.java, manager.ready, manager.state = process, True, "online"
        self.assertEqual(manager.snapshot(0)["state"], "desligando")
        with patch.object(supervisor, "follow", side_effect=OSError("log indisponível")), \
                self.assertLogs(supervisor.LOG, level="ERROR"):
            manager.read_java(process, False)
        self.assertIsNone(manager.java)
        self.assertEqual(manager.state, "erro")
        self.assertEqual(manager.retry_at, 0)

    def test_playit_unexpected_exit_reports_code(self):
        manager = self.manager
        manager.agent = Mock(returncode=23)
        manager.agent.poll.return_value = 23
        with patch.object(manager, "playit_command", side_effect=ConnectionRefusedError), \
                patch.object(manager, "available_playit", return_value=None), \
                patch.object(manager, "find_agent", return_value=False):
            manager.poll_agent()
        self.assertIsNone(manager.agent)
        self.assertIn("23", manager.snapshot(0)["playit_error"])

    def ready_java(self):
        manager = self.manager
        manager.java = process = Mock(pid=123, created=456)
        manager.state = "online"
        manager.version = "fixture"
        manager.last_poll = time.monotonic()
        log = []
        replies = {"save-off": supervisor.SAVE_OFF, "save-all flush": supervisor.FLUSHED,
                   "save-on": supervisor.SAVE_ON}

        def command(value):
            log.append(value)
            if value in replies:
                line = "[Server thread/INFO]: " + replies[value]
                manager.log(line)
                manager.parse(line)

        process.poll.return_value = None
        process.command.side_effect = command
        with zipfile.ZipFile(self.root / "server.jar", "w") as jar:
            jar.writestr("META-INF/MANIFEST.MF", "Main-Class: net.minecraft.bundler.Main\r\n")
            jar.writestr("META-INF/versions.list", "fixture")
        return log, replies

    def test_scheduled_online_backup_flushes_snapshots_and_reenables_before_zip(self):
        manager = self.manager
        commands, _ = self.ready_java()
        (manager.folder / "settings.json").write_text('{"backup_hours": 1}')
        manager.last_backup = 0
        completed = threading.Event()
        prune = storage.prune_automatic

        def snapshot(action, *paths):
            if action == "snapshot":
                self.assertEqual(commands, ["save-off", "save-all flush"])
                shutil.copytree(paths[-2], paths[-1])
            elif action == "delete":
                shutil.rmtree(paths[0])

        def done(*args):
            self.assertEqual(commands, ["save-off", "save-all flush", "save-on"])
            prune(*args)
            completed.set()

        with patch.object(storage, "btrfs_snapshot_command", return_value=snapshot), \
                patch.object(storage, "prune_automatic", side_effect=done):
            manager.tick_once()
            self.assertTrue(completed.wait(3), manager.events)
            deadline = time.monotonic() + 2
            while manager.backup_pending and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertFalse(manager.backup_pending)
        backup, = storage.archive_folder(self.root).glob("auto-*.zip")
        storage.verify(backup)
        self.assertFalse(manager.save_marker.exists())
        self.assertEqual((self.world / "level.dat").read_bytes(), b"fixture")
        self.assertEqual(commands, ["save-off", "save-all flush", "save-on"])

    def test_online_backup_defers_without_snapshot_support_or_disk_space(self):
        manager = self.manager
        commands, _ = self.ready_java()
        with patch.object(storage, "btrfs_snapshot_command", side_effect=ValueError("sem subvolume")):
            with self.assertRaisesRegex(ValueError, "subvolume"):
                manager.online_backup(storage, self.world, manager.java)
        with patch.object(shutil, "disk_usage", return_value=SimpleNamespace(free=0)), \
                patch.object(storage, "btrfs_snapshot_command") as snapshot:
            with self.assertRaisesRegex(OSError, "Espaço insuficiente"):
                manager.online_backup(storage, self.world, manager.java)
            snapshot.assert_not_called()
        self.assertEqual(commands, [])
        self.assertEqual(list(storage.archive_folder(self.root).glob("*.zip")), [])

    def test_failed_snapshot_restores_save_on_and_missing_ack_is_retried(self):
        manager = self.manager
        commands, _ = self.ready_java()
        with patch.object(storage, "btrfs_snapshot_command", return_value=Mock(side_effect=OSError("snapshot falhou"))):
            with self.assertRaisesRegex(OSError, "snapshot falhou"):
                manager.online_backup(storage, self.world, manager.java)
        self.assertEqual(commands, ["save-off", "save-all flush", "save-on"])
        self.assertFalse(manager.save_marker.exists())

        save_command = manager.save_command

        def timeout(process, command, expected, seconds):
            if command in {"save-all flush", "save-on"}:
                raise TimeoutError(command)
            return save_command(process, command, expected, seconds)

        with patch.object(storage, "btrfs_snapshot_command", return_value=Mock()), \
                patch.object(manager, "save_command", side_effect=timeout):
            with self.assertRaises(TimeoutError):
                manager.online_backup(storage, self.world, manager.java)
        self.assertTrue(manager.save_marker.exists())
        manager.retry_save_on(manager.java)
        self.assertFalse(manager.save_marker.exists())
        self.assertEqual(commands[-1], "save-on")
        self.assertEqual(list(storage.archive_folder(self.root).glob("*.zip")), [])
