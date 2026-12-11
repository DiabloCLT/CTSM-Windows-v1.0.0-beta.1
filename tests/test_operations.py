import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ctsm import admin, core, desktop_bridge, operations, profiles, storage, supervisor


class Operations(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.root = self.make_server("server", 25565)
        state = patch.object(core, "STATE", self.folder / "state")
        state.start()
        self.addCleanup(state.stop)

    def make_server(self, name, port):
        root = self.folder / name
        root.mkdir()
        (root / "server.jar").touch()
        (root / "server.properties").write_text(f"server-port={port}\n")
        return root

    def add_schedule(self, kind="backup", warning=5, authorized=False):
        first = int(time.time()) + warning * 60 + 20
        rows = operations.edit_schedule(self.root, {"operation": "create", "kind": kind, "hours": 2,
            "warning": warning, "first": first, "authorized": authorized})
        return next(row for row in rows if row["kind"] == kind)

    def test_preferences_and_bounded_history(self):
        values = {**operations.DEFAULTS, "delivery": "interface", "notifications": ["reconnect"],
                  "history_limit": 25}
        operations.save_preferences(self.root, values)
        self.assertEqual(operations.preferences(self.root), values)
        for change in ({"history_limit": True}, {"delivery": "other"}, {"pause_schedules": "yes"},
                       {"notifications": ["reconnect", "reconnect"]}, {"notifications": ["unexpected"]}):
            with self.assertRaises(ValueError):
                operations.save_preferences(self.root, {**values, **change})
        for _ in range(36):
            operations.record(self.root, "admin", "manual", "op · Testador")
        rows = operations.activity(self.root)
        self.assertEqual(len(rows), 25)
        self.assertEqual(rows[0][0], 36)
        self.assertEqual(rows[-1][0], 12)

    def test_notifications_dedupe_across_reconnect_and_do_not_replay(self):
        operations.save_preferences(self.root, {**operations.DEFAULTS, "delivery": "interface"})
        worker = desktop_bridge.Poller(self.root)
        operations.record(self.root, "backup_done", "manual")
        self.assertEqual(worker.notices({"stream": "original"}, None, [])[0], [])
        worker.disconnected = True
        first, _ = worker.notices({"stream": "new"}, None, [])
        self.assertEqual(first, [{"message": operations.EVENTS["reconnect"][1], "severity": "info"}])
        worker.disconnected = True
        self.assertEqual(worker.notices({"stream": "third"}, None, [])[0], [])
        operations.record(self.root, "backup_done", "manual", "test-secret")
        notice, _ = worker.notices({"stream": "third"}, None, [])
        self.assertEqual(len(notice), 1)
        self.assertNotIn("test-secret", str(notice))

    def test_native_notification_failure_falls_back_and_success_does_not_repeat(self):
        worker = desktop_bridge.Poller(self.root)
        worker.native = "/test/notify-send"
        worker.notices({"stream": "a"}, None, [])
        with patch.object(desktop_bridge.subprocess, "run") as native:
            native.return_value.returncode = 1
            operations.record(self.root, "backup_done", "automatic")
            self.assertTrue(worker.notices({"stream": "a"}, None, [])[0])
            native.return_value.returncode = 0
            operations.record(self.root, "critical")
            self.assertFalse(worker.notices({"stream": "a"}, None, [])[0])
            worker.notices({"stream": "a"}, None, [])
            self.assertEqual(native.call_count, 2)

    def test_claim_survives_supervisor_reconstruction_and_clock_changes(self):
        row = self.add_schedule()
        with self.assertRaises(ValueError):
            self.add_schedule()
        backup = Mock()
        with patch.object(supervisor.Manager, "backup", backup):
            manager = supervisor.Manager(self.root)
            first = row["next"]
            warning = operations.claim_schedule(self.root, first - 300)
            manager.run_schedule(*warning)
            self.assertIsNone(operations.claim_schedule(self.root, first - 299))
            manager.run_schedule(*operations.claim_schedule(self.root, first))
            recreated = supervisor.Manager(self.root)
            self.assertIsNone(operations.claim_schedule(recreated.root, first - 100))
            self.assertIsNone(operations.claim_schedule(recreated.root, first + 20))
            backup.assert_called_once_with(automatic=True, occurrence=(row["id"], first))
            self.assertEqual(operations.schedules(self.root)[0]["next"], first + 7200)

    def test_legacy_claim_survives_supervisor_restart(self):
        manager = supervisor.Manager(self.root)
        manager.last_backup = 0
        with patch.object(supervisor.Manager, "backup") as backup:
            manager.run_legacy_backup(1, 302)
            supervisor.Manager(self.root).run_legacy_backup(1, 303)
            backup.assert_called_once_with(automatic=True, legacy=1)
        self.assertGreater(operations.legacy_due(self.root, 1), time.time())

    def test_pause_cancel_and_skip_restart_without_auth_or_warning(self):
        with self.assertRaises(ValueError):
            self.add_schedule("restart")
        row = self.add_schedule("restart", authorized=True)
        operations.edit_schedule(self.root, {"operation": "pause", "id": row["id"]})
        self.assertIsNone(operations.claim_schedule(self.root, row["next"]))
        operations.edit_schedule(self.root, {"operation": "resume", "id": row["id"]})
        manager = supervisor.Manager(self.root)
        with patch.object(manager, "stop") as stop:
            manager.run_schedule(*operations.claim_schedule(self.root, row["next"]))
            stop.assert_not_called()
        operations.edit_schedule(self.root, {"operation": "cancel", "id": row["id"]})
        self.assertIsNone(operations.claim_schedule(self.root, row["next"] + 7200))

    def test_restart_requires_recent_empty_player_list_from_managed_server(self):
        manager = supervisor.Manager(self.root)
        process = Mock()
        process.poll.return_value = None
        manager.java = process
        manager.state = "online"
        row = {"next": time.time(), "id": "restart", "warning": 1}
        def reply(line):
            if line == "list":
                text = f"[00:00:00] [Server thread/INFO]: There are {count} of a max of 20 players online: {names}"
                manager.log(text)
                manager.parse(text)
        process.command.side_effect = reply
        with patch.object(manager, "stop") as stop:
            count, names = 1, "Testador"
            manager.scheduled_warning = process, "restart", row["next"], time.monotonic() - 61
            self.assertFalse(manager.scheduled_restart(row))
            count, names = 0, ""
            manager.scheduled_warning = process, "restart", row["next"], time.monotonic() - 61
            self.assertTrue(manager.scheduled_restart(row))
            stop.assert_called_once_with(restart=True)

    def test_player_operations_validate_and_audit_without_contents(self):
        manager = supervisor.Manager(self.root)
        manager.ready = True
        with patch.object(manager, "command") as command:
            with self.assertRaises(ValueError):
                manager.player_action({"operation": "pardon", "name": "Tester"})
            for name in ("@a", "a b", "line\nstop", None):
                with self.assertRaises(ValueError):
                    manager.player_action({"operation": "op", "name": name, "confirmed": True})
            command.assert_not_called()
            manager.player_action({"operation": "op", "name": "Tester", "confirmed": True})
            command.assert_called_once_with("op Tester")
            manager.player_action({"operation": "tell", "name": "Tester", "argument": "private text"})
        self.assertNotIn("private text", str(operations.activity(self.root)))
        self.assertIn("op · Tester", str(operations.activity(self.root)))
        (self.root / "banned-players.json").write_text(json.dumps([
            {"name": "Good", "uuid": "e71103bc-6d78-4df1-9ce9-ce5e210acb5b"},
            {"name": "Bad", "uuid": "../path"},
            {"name": "@a", "uuid": "e71103bc-6d78-4df1-9ce9-ce5e210acb5b"}]))
        self.assertEqual(desktop_bridge.players(self.root)["banned"], ["Good"])
        with self.assertRaises(ValueError):
            admin.player_command("tell", "Tester", "command\rstop")

    def test_registry_rejects_aliases_and_concurrent_port_ownership(self):
        same_port = self.make_server("same", 25565)
        with self.assertRaisesRegex(ValueError, "Porta"):
            profiles.register(self.root, same_port, "register")
        other = self.make_server("other", 25566)
        alias = self.folder / "alias"
        alias.symlink_to(other)
        profiles.register(self.root, alias, "register")
        profiles.rename(other, "Perfil secundário")
        rows = profiles.list_profiles(self.root)
        self.assertEqual(len(rows), 2)
        self.assertEqual(profiles.resolve(self.root, rows[1]["id"]), str(other))
        with self.assertRaises(ValueError):
            profiles.register(self.root, other, "duplicate")

    def test_export_and_import_allowlisted_settings_only(self):
        (core.profile(self.root) / "settings.json").write_text(json.dumps(
            {"java": "/private/java", "address": "secret-address", "playit": "/private/playit", "token": "secret-token"}))
        exported = json.dumps(profiles.portable(self.root))
        self.assertNotIn("secret", exported)
        self.assertNotIn("/private", exported)
        fixture = self.make_server("import", 25567)
        profiles.register(self.root, fixture, "import", exported)
        self.assertFalse(core.settings(fixture)["playit_auto"])
        self.assertEqual(core.settings(fixture)["playit_scope"], "isolated")
        self.assertEqual(list(sorted(p.name for p in fixture.iterdir())), ["server.jar", "server.properties"])
        for raw in ("{", "[]", exported.replace('"version": 1', '"version": true'),
                    exported.replace('"version": 1', '"version": 1, "version": 1'),
                    exported.replace('"-Xms2G"', '"-javaagent:../../unsafe.jar"'),
                    exported.replace('"interval": 2', '"interval": 0')):
            with self.assertRaises(ValueError, msg=raw):
                profiles.decode(raw)

    def test_playit_shared_profile_cannot_control_twice(self):
        first = supervisor.Manager(self.root)
        second = supervisor.Manager(self.make_server("other", 25566))
        with first.playit_control():
            pass
        with self.assertRaisesRegex(RuntimeError, "outro perfil"), second.playit_control():
            self.fail("A segunda sessão obteve controle do mesmo agente")

    def test_cleanup_removes_abandoned_managed_stages_only(self):
        folder = storage.archive_folder(self.root)
        stage = folder / ".ctsm-backup-fixture"
        stage.mkdir(mode=0o700)
        (stage / "backup.zip").touch()
        old = time.time() - 90000
        os.utime(stage, (old, old))
        unrelated = folder / "manual.zip"
        unrelated.touch()
        link = folder / ".ctsm-backup-link"
        link.symlink_to(self.root, target_is_directory=True)
        with core.lock(self.root, "operation.lock"), self.assertRaises(RuntimeError):
            storage.clean_staging(self.root)
        self.assertTrue(stage.exists())
        storage.clean_staging(self.root)
        self.assertFalse(stage.exists())
        self.assertTrue(unrelated.is_file())
        self.assertTrue(link.is_symlink())


    def test_crash_between_claim_and_dispatch_records_uncertain_outcome(self):
        row = self.add_schedule("cleanup", authorized=True)
        program = """
import os, sys
from pathlib import Path
from ctsm import core, operations
core.STATE = Path(sys.argv[1])
assert operations.claim_schedule(Path(sys.argv[2]), float(sys.argv[3]))[0] == "run"
os._exit(19)
"""
        child = subprocess.run([sys.executable, "-c", program, str(core.STATE), str(self.root), str(row["next"])],
                               timeout=3, capture_output=True)
        self.assertEqual(child.returncode, 19, child.stderr)
        with patch.object(storage, "clean_staging") as cleanup:
            supervisor.Manager(self.root)
            supervisor.Manager(self.root)
            self.assertIsNone(operations.claim_schedule(self.root, row["next"]))
            cleanup.assert_not_called()
        interrupted = [item for item in operations.activity(self.root) if item[2] == "schedule_interrupted"]
        self.assertEqual(len(interrupted), 1)
        self.assertIn(row["id"], interrupted[0][4])

    def test_join_after_first_empty_reply_aborts_restart(self):
        manager = supervisor.Manager(self.root)
        process = Mock()
        process.poll.return_value = None
        manager.java, manager.state = process, "online"
        row = {"id": "test", "next": time.time(), "warning": 1}
        manager.scheduled_warning = process, row["id"], row["next"], time.monotonic() - 61
        def command(line):
            if line != "list":
                return
            empty = "[00:00:00] [Server thread/INFO]: There are 0 of a max of 20 players online: "
            manager.log(empty)
            manager.parse(empty)
            if process.command.call_count == 1:
                joined = "[00:00:01] [Server thread/INFO]: LatePlayer joined the game"
                manager.log(joined)
                manager.parse(joined)
        process.command.side_effect = command
        with patch.object(manager, "stop") as stop:
            self.assertFalse(manager.scheduled_restart(row))
            stop.assert_not_called()
