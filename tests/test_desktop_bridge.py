import base64
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest.mock import patch

from ctsm import core, desktop_bridge, mod_artwork, mods


class DesktopBridge(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "server"
        self.root.mkdir()
        state = patch.object(core, "STATE", Path(temp.name) / "state")
        state.start()
        self.addCleanup(state.stop)

    def test_poller_keeps_cursor_and_collects_hardware_once_per_interval(self):
        snapshot = {"pid": None, "state": "offline", "lines": []}
        worker = desktop_bridge.Poller(self.root)
        with patch.object(desktop_bridge.supervisor, "request", return_value=snapshot) as request, \
             patch.object(worker.monitor, "sample", return_value={"cpu": 12, "ram": 34}) as sample:
            result = worker.poll({"since": 10, "stream": "test"})
            self.assertEqual(result["sample"], {"cpu": 12, "ram": 34})
            request.assert_called_once_with(self.root, "snapshot", since=10, stream="test")
            self.assertIsNone(worker.poll({"since": 10, "stream": "test"})["sample"])
            sample.assert_called_once_with(self.root, None)

    def test_legacy_supervisor_cursor_keeps_full_integer_precision(self):
        identifier = 1765300000000000001
        worker = desktop_bridge.Poller(self.root)
        with patch.object(desktop_bridge.supervisor, "request",
                          return_value={"state": "offline", "pid": None, "stream": identifier}) as request, \
                patch.object(worker.monitor, "sample", return_value=None):
            result = worker.poll({"since": 25, "stream": str(identifier)})
            request.assert_called_once_with(self.root, "snapshot", since=25, stream=identifier)
            self.assertEqual(result["snapshot"]["stream"], str(identifier))

    def test_console_and_player_actions_forward_named_payloads(self):
        with patch.object(desktop_bridge.supervisor, "request") as request:
            desktop_bridge.action(self.root, "command", {"command": "list"})
            request.assert_called_once_with(self.root, "command", command="list")
            for confirmed in (None, "true", True):
                request.reset_mock()
                desktop_bridge.action(self.root, "player_action",
                                      {"action": "op", "name": "Tester", "confirmed": confirmed})
                request.assert_called_once_with(self.root, "player_action", operation="op",
                                                name="Tester", argument="", confirmed=confirmed is True)
            request.reset_mock()
            request.side_effect = RuntimeError("'player_action'")
            with self.assertRaisesRegex(RuntimeError, "operação administrativa segura"):
                desktop_bridge.action(self.root, "player_action", {"action": "op", "name": "Tester"})
            request.assert_called_once_with(self.root, "player_action", operation="op", name="Tester",
                                            argument="", confirmed=False)

    def test_inspection_returns_only_new_replies_for_the_selected_player(self):
        (self.root / "mods").mkdir()
        (self.root / "mods" / "spark-fixture.jar").touch()
        snapshot = {"state": "online", "managed": True, "pid": 7, "stream": "test", "players": ["Tester"]}
        baseline = {**snapshot, "lines": [[41, "Player Tester has 321 ms ping."]]}
        replied = {**snapshot, "lines": [
            [42, 'Other has the following entity data: "minecraft:the_end"'],
            [43, '[Server thread/INFO]: Tester has the following entity data: "minecraft:overworld"'],
            [44, 'Player Tester has 0 ms ping.'],
        ]}
        with patch.object(desktop_bridge.supervisor, "request", side_effect=[baseline, None, replied]) as request:
            self.assertEqual(desktop_bridge.action(self.root, "inspect_player", {"name": "Tester"}),
                             {"dimension": "minecraft:overworld", "ping": "0"})
            self.assertEqual(request.call_args_list[1].args, (self.root, "inspect_player"))
            self.assertEqual(request.call_args_list[2].kwargs, {"since": 41, "stream": "test"})

    def test_inspection_handles_partial_missing_and_failed_replies(self):
        snapshot = {"state": "online", "managed": True, "pid": 7, "stream": "test", "players": ["Tester"],
                    "lines": [[1, "Player Tester has 321 ms ping."]]}
        for lines, expected in (
                ([[2, 'Tester has the following entity data: "minecraft:the_nether"']],
                 {"dimension": "minecraft:the_nether"}),
                ([], {})):
            with (
                patch.object(desktop_bridge.supervisor, "request",
                             side_effect=[snapshot, None, {**snapshot, "lines": lines}]),
                patch.object(desktop_bridge.time, "monotonic", side_effect=[0, 1, 6]),
                patch.object(desktop_bridge.time, "sleep"),
            ):
                self.assertEqual(desktop_bridge.action(self.root, "inspect_player", {"name": "Tester"}), expected)
        with patch.object(desktop_bridge.supervisor, "request",
                          side_effect=[snapshot, RuntimeError("Backup em andamento.")]):
            with self.assertRaisesRegex(RuntimeError, "Backup em andamento"):
                desktop_bridge.action(self.root, "inspect_player", {"name": "Tester"})

    def test_only_verified_hash_can_supply_artwork_and_results_are_cached(self):
        directory = self.root / "mods"
        directory.mkdir()
        jar = directory / "sample.jar"
        with zipfile.ZipFile(jar, "w") as archive:
            archive.writestr("fabric.mod.json", json.dumps({"id": "sample", "version": "1",
                            "icon": {"16": "small.png", "64": "big.png"}}))
            archive.writestr("small.png", b"\x89PNG\r\n\x1a\n" + b"small")
            archive.writestr("big.png", b"\x89PNG\r\n\x1a\n" + b"big")
        hashed = mods.digest(jar)
        project = {"id": "sampleid", "title": "Verified name", "gallery": [
            {"url": "https://cdn.modrinth.com/first.png"},
            {"url": "https://cdn.modrinth.com/featured.png", "featured": True}]}
        wrong = {"project_id": "sampleid", "files": [{"hashes": {"sha512": "wrong"}}]}
        version = {"project_id": "sampleid", "files": [{"hashes": {"sha512": hashed}}]}
        with patch.object(mods, "api", return_value=wrong) as lookup:
            self.assertEqual(mod_artwork.identify(hashed), {})
            lookup.assert_called_once_with(f"/version_file/{hashed}", algorithm="sha512")
        with patch.object(mods, "api", side_effect=[version, project]) as lookup, \
             patch.object(mod_artwork, "cached_image", side_effect=lambda _, url: url):
            result = mod_artwork.artwork(self.root, jar.name)
            self.assertEqual(result["banner"], "https://cdn.modrinth.com/featured.png")
            self.assertEqual(result["icon"], mod_artwork.image_uri(b"\x89PNG\r\n\x1a\nbig"))
            self.assertEqual(mod_artwork.artwork(self.root, jar.name), result)
            self.assertEqual(lookup.call_count, 2)

    def test_missing_project_keeps_the_local_jar_identity(self):
        directory = self.root / "mods"
        directory.mkdir()
        jar = directory / "sample.jar"
        with zipfile.ZipFile(jar, "w") as archive:
            archive.writestr("fabric.mod.json", '{"id":"sample","name":"Nome local","version":"1"}')
        with patch.object(mods, "api", side_effect=urllib.error.URLError("offline")):
            self.assertIsNone(mod_artwork.artwork(self.root, jar.name).get("project"))
        self.assertEqual(desktop_bridge.action(self.root, "inventory", {})[0]["name"], "Nome local")
        self.assertFalse(mod_artwork.cdn("https://cdn.modrinth.com.example.test/image.png"))
        self.assertFalse(mod_artwork.image_uri(b"<svg></svg>"))

    def test_cached_gif_and_webp_keep_the_original_bytes(self):
        cache = self.root / "cache"
        cache.mkdir()
        for mime, data in (
            ("gif", b"GIF89a\x01\x00\x01\x00"),
            ("webp", b"RIFF\x24\x00\x00\x00WEBPVP8X\x0a\x00\x00\x00\x02"),
        ):
            url = f"https://cdn.modrinth.com/demo.{mime}"
            with patch.object(mod_artwork.urllib.request, "build_opener") as opener:
                opener.return_value.open.return_value.__enter__.return_value.read.return_value = data
                fresh = mod_artwork.cached_image(cache, url)
                cached = mod_artwork.cached_image(cache, url)
                opener.assert_called_once()
            self.assertEqual(cached, fresh)
            self.assertTrue(cached.startswith(f"data:image/{mime};base64,"))
            self.assertEqual(base64.b64decode(cached.split(",", 1)[1]), data)

    def test_stdout_protocol_and_allowlist(self):
        if os.geteuid() == 0:
            self.skipTest("O bridge não executa como root")
        project = Path(__file__).resolve().parents[1]
        env = {**os.environ, "XDG_STATE_HOME": str(core.STATE.parent)}
        requests = "".join(json.dumps({"action": action, "data": {}}) + "\n"
                           for action in ("inventory", "ping", "settings"))
        worker = subprocess.run([sys.executable, "-m", "ctsm.desktop_bridge", str(self.root), "--actions"],
                                input=requests, capture_output=True, text=True, cwd=project, env=env, timeout=10)
        self.assertEqual(worker.returncode, 0, worker.stderr)
        inventory, rejected, settings = map(json.loads, worker.stdout.splitlines())
        self.assertIn("result", inventory)
        self.assertIn("error", rejected)
        self.assertIn("result", settings)


    def test_boot_reports_invalid_settings_without_leaking_contents_or_closing_silently(self):
        project = Path(__file__).resolve().parents[1]
        env = {**os.environ, "XDG_STATE_HOME": str(core.STATE.parent)}
        state = core.STATE.parent / "ct-server-manager"
        with patch.object(core, "STATE", state):
            settings = core.profile(self.root) / "settings.json"
        settings.write_text("sentinel-private-input")
        args = [sys.executable, "-m", "ctsm.bridge_boot", str(self.root), "--poller"]
        legacy = subprocess.run([sys.executable, "-m", "ctsm.desktop_bridge", str(self.root), "--poller"],
                                input="", capture_output=True, text=True, cwd=project, env=env, timeout=5)
        self.assertNotEqual(legacy.returncode, 0)
        self.assertEqual(legacy.stdout, "")
        process = subprocess.run(args, input="", capture_output=True, text=True, cwd=project, env=env, timeout=5)
        self.assertNotEqual(process.returncode, 0)
        self.assertEqual(json.loads(process.stdout), {"boot_error": "startup"})
        log = state / "bridge-poller.log"
        self.assertIn("JSONDecodeError", log.read_text())
        self.assertNotIn("sentinel-private-input", log.read_text() + process.stderr)
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        settings.write_text("{}")
        process = subprocess.run(args, input="", capture_output=True, text=True, cwd=project, env=env, timeout=5)
        self.assertEqual(process.returncode, 0)
        self.assertEqual(json.loads(process.stdout)["ready"]["protocol"], 1)

    def test_recovery_poll_never_launches_supervisor(self):
        worker = desktop_bridge.Poller(self.root)
        with patch.object(desktop_bridge.supervisor, "request", side_effect=FileNotFoundError), \
                patch.object(desktop_bridge.supervisor, "ensure") as ensure:
            with self.assertRaisesRegex(RuntimeError, "recuperação"):
                worker.poll({"bridge_recovery": True})
            ensure.assert_not_called()
