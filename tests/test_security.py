import io
import json
import shutil
import stat
import struct
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ctsm import admin, core, desktop_bridge, storage, supervisor
from ctsm.launch_validation import executable, jvm_arguments
from ctsm.zip_safety import ZipBudget


class Security(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "server"
        self.root.mkdir()
        self.world = self.root / "world"
        self.world.mkdir()
        (self.world / "level.dat").write_bytes(b"mundo original")
        state = patch.object(core, "STATE", self.base / "state")
        state.start()
        self.addCleanup(state.stop)

    def test_python_bridge_cannot_export_to_an_ipc_path(self):
        path = self.base / "console.txt"
        path.write_text("original")
        with self.assertRaisesRegex(ValueError, "Operação desconhecida"):
            desktop_bridge.action(self.root, "export_console", {"path": str(path), "text": "alterado"})
        self.assertEqual(path.read_text(), "original")

    def test_zip_counts_real_bytes_even_if_metadata_is_smaller(self):
        member = zipfile.ZipInfo("level.dat")
        member.file_size = 2
        archive = SimpleNamespace(open=lambda _: io.BytesIO(b"abc"))
        budget = ZipBudget(4)
        with self.assertRaisesRegex(ValueError, "declara tamanho"):
            budget.read(archive, member, 3)
        self.assertEqual(budget.remaining, 1)

    def test_zip_limits_cover_restore_and_verification(self):
        source = self.base / "world.zip"
        with zipfile.ZipFile(source, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("level.dat", b"123")
            archive.writestr("other", b"456")
        for limits in ({"ZIP_FILE_LIMIT": 2}, {"ZIP_TOTAL_LIMIT": 5}):
            with self.subTest(limits=limits), patch.multiple(storage, **limits):
                with self.assertRaisesRegex(ValueError, "limite"):
                    storage.verify(source)
                with self.assertRaisesRegex(ValueError, "limite"):
                    storage.restore(self.root, "world", source, replace=True)
                self.assertEqual((self.world / "level.dat").read_bytes(), b"mundo original")
        storage.verify(source)

    def test_insufficient_space_blocks_backup_zip_restore_and_world_copy(self):
        source = storage.create(self.root)
        empty = SimpleNamespace(free=0)
        with patch.object(shutil, "disk_usage", return_value=empty):
            operations = (
                lambda: storage.create(self.root),
                lambda: storage.restore(self.root, "world", source, replace=True),
                lambda: storage.restore(self.root, "copy", self.world),
                lambda: core.copy_backup(self.root, self.world),
            )
            for operation in operations:
                with self.assertRaisesRegex(OSError, "Espaço insuficiente"):
                    operation()
            manager = supervisor.Manager(self.root)
            manager.java = object()
            manager.state = "online"
            with patch.object(manager, "stop") as stop:
                manager.backup_worker(storage, self.world, manager.java, None, False)
                stop.assert_not_called()
                self.assertTrue(any("Espaço insuficiente" in event for event in manager.events))
        self.assertEqual(list(storage.archive_folder(self.root).glob("*.zip")), [source])
        self.assertFalse((self.root / "copy").exists())
        self.assertEqual((self.world / "level.dat").read_bytes(), b"mundo original")

    def test_failed_restore_keeps_original_world(self):
        source = self.base / "replacement"
        source.mkdir()
        (source / "level.dat").write_bytes(b"novo")
        rename = Path.rename

        def fail_publish(path, destination):
            stage = path.parent.name
            if path.name == "world" and stage.startswith(".ctsm-") and not stage.startswith(".ctsm-previous-"):
                raise OSError("publicação simulada")
            return rename(path, destination)

        with patch.object(Path, "rename", fail_publish):
            with self.assertRaisesRegex(OSError, "publicação simulada"):
                storage.restore(self.root, "world", source, replace=True)
        self.assertEqual((self.world / "level.dat").read_bytes(), b"mundo original")
        self.assertEqual(list(self.root.iterdir()), [self.world])

    def test_retention_preserves_existing_snapshots_and_only_prunes_managed_ones(self):
        source = self.world / "level.dat"
        settings = core.profile(self.root) / "settings.json"
        legacy = core.copy_backup(self.root, source)
        settings.write_text(json.dumps({"snapshot_retention": 2}))
        now = time.time_ns()
        with patch.object(core.time, "time_ns", return_value=now - 3 * 86400 * 10**9):
            expired = core.copy_backup(self.root, source)
        with patch.object(core.time, "time_ns", return_value=now - 86400 * 10**9):
            recent = core.copy_backup(self.root, source)
        self.assertTrue(expired.exists())
        settings.write_text(json.dumps({"snapshot_retention": 0}))
        disabled = core.copy_backup(self.root, source)
        self.assertTrue(expired.exists())
        settings.write_text(json.dumps({"snapshot_retention": 2}))
        with patch.object(core.time, "time_ns", return_value=now):
            latest = core.copy_backup(self.root, source)
        self.assertFalse(expired.exists())
        for snapshot in (legacy, disabled, recent, latest):
            self.assertEqual(snapshot.read_bytes(), b"mundo original")

    def test_jvm_rejects_options_outside_allowlist_when_saving_and_launching(self):
        self.assertEqual(jvm_arguments(core.DEFAULT_ARGS), core.DEFAULT_ARGS)
        for flag in ("-Xmx2G", "-Dexample=value", "--class-path=other", "-XX:+Unknown"):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                jvm_arguments([flag], allow_memory=False)
        with self.assertRaises(ValueError):
            jvm_arguments(["-Xms4G", "-Xmx2G"])
        form = desktop_bridge.settings_form(self.root)["panel"]
        invalid = {**form, "jvm": "-Dexample=value"}
        with self.assertRaises(ValueError):
            admin.save_settings(self.root, {}, invalid, False, None)
        admin.save_settings(self.root, {}, {**form, "snapshot_retention": "15"}, False, None)
        self.assertEqual(core.settings(self.root)["snapshot_retention"], 15)
        manager = supervisor.Manager(self.root)
        with patch.object(supervisor, "executable", return_value="/usr/bin/java"), \
                patch.object(supervisor, "settings", return_value={"java": "java", "jvm": ["-Dexample=value"]}), \
                patch.object(supervisor.JavaProcess, "launch") as launch:
            with self.assertRaises(ValueError):
                manager.start()
            launch.assert_not_called()

    def test_executable_rejects_unsafe_paths_and_permissions_for_all_roles(self):
        for name in ("java", "playit", "playit-cli"):
            with self.subTest(name=name):
                path = self.base / name
                path.write_bytes(b"local")
                path.chmod(0o700)
                with self.assertRaisesRegex(ValueError, "Formato"):
                    executable(str(path), name)
                path.write_bytes(b"#!/bin/sh\nexit 0\n")
                self.assertEqual(executable(str(path), name), str(path))
                for mode in (0o600, 0o722, stat.S_ISUID | 0o700):
                    path.chmod(mode)
                    with self.assertRaises(ValueError):
                        executable(str(path), name)
                path.unlink()
                path.symlink_to(self.world / "level.dat")
                with self.assertRaises(ValueError):
                    executable(str(path), name)
                with self.assertRaises(ValueError):
                    executable(f"./{name}", name)

    def test_ipc_client_authenticates_supervisor_before_sending(self):
        with patch.object(supervisor.socket, "socket") as factory:
            client = factory.return_value.__enter__.return_value
            client.getsockopt.return_value = struct.pack("3i", 1, supervisor.os.getuid() + 1, 1)
            with self.assertRaises(PermissionError):
                supervisor.request(self.root, "ping")
            client.sendall.assert_not_called()
            client.getsockopt.return_value = struct.pack("3i", 1, supervisor.os.getuid(), 1)
            client.makefile.return_value = io.BytesIO(b'{"result": true}\n')
            self.assertIs(supervisor.request(self.root, "ping"), True)


class AgentLogSafety(unittest.TestCase):
    def test_filters_secrets_split_across_reads(self):
        from ctsm.logfiles import agent_log_chunks
        first, pending, discard = agent_log_chunks(b"connected\nplayit to", b"", False)
        rest, pending, discard = agent_log_chunks(b"ken=private-fixture\nready\n", pending, discard)
        self.assertEqual(first, b"connected\n")
        self.assertNotIn(b"private-fixture", rest)
        self.assertTrue(rest.endswith(b"ready\n"))
        self.assertEqual(pending, b"")
        self.assertFalse(discard)
