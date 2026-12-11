import hashlib
import io
import json
import os
import stat
import struct
from types import SimpleNamespace
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from ctsm import admin, core, integrations, mods, status, storage, supervisor
from ctsm.monitor import Monitor
from ctsm.fabric_versions import matches


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        state = patch.object(core, "STATE", base / "state")
        state.start()
        self.addCleanup(state.stop)
        self.root = base / "server"
        self.root.mkdir()
        self.world = self.root / "meu mundo"
        self.world.mkdir()
        (self.world / "level.dat").write_bytes(b"mundo")
        (self.root / "server.properties").write_bytes("# comentário\r\ncustom=value\r\nlevel-name=meu mundo\r\n".encode())
        (self.root / "mods").mkdir()

    def make_mod(self, filename, **properties):
        with zipfile.ZipFile(self.root / "mods" / filename, "w") as archive:
            archive.writestr("fabric.mod.json", json.dumps(properties))

    def test_properties_preserve_unknown_bytes(self):
        core.edit_properties(self.root / "server.properties", {"level-name": "novo", "motd": "Olá"})
        self.assertEqual((self.root / "server.properties").read_bytes(),
                         b"# coment\xc3\xa1rio\r\ncustom=value\r\nlevel-name=novo\r\nmotd=Ol\xc3\xa1\r\n")

    def test_properties_java_escaping_and_continuation(self):
        path = self.root / "server.properties"
        path.write_bytes(b"motd=\\u00a7aOla\\nJogadores\\\n  Bem-vindos\nunknown=value\n")
        self.assertEqual(core.properties(path)["motd"], "§aOla\nJogadoresBem-vindos")
        core.edit_properties(path, {"motd": "§bCT\nServidor"})
        self.assertEqual(core.properties(path), {"motd": "§bCT\nServidor", "unknown": "value"})

    def test_backup_restore_and_dimensions(self):
        nether = self.world / "dimensions/minecraft/the_nether"
        nether.mkdir(parents=True)
        (nether / "chunk").write_text("região")
        archive = storage.create(self.root)
        storage.verify(archive)
        storage.reset_dimension(self.root, self.world.name, "DIM-1")
        self.assertFalse(nether.exists())
        storage.restore(self.root, "importado", archive)
        self.assertEqual((self.root / "importado/dimensions/minecraft/the_nether/chunk").read_text(), "região")
        self.assertEqual(storage.worlds(self.root), ["importado", "meu mundo"])

    def test_restore_rejects_traversal_and_symlink(self):
        bad = self.root / "bad.zip"
        for dangerous in ("../escape", "link"):
            with self.subTest(dangerous=dangerous):
                with zipfile.ZipFile(bad, "w") as archive:
                    archive.writestr("level.dat", b"data")
                    entry = zipfile.ZipInfo(dangerous)
                    if dangerous == "link":
                        entry.create_system = 3
                        entry.external_attr = stat.S_IFLNK << 16
                    archive.writestr(entry, "level.dat")
                with self.assertRaises(ValueError):
                    storage.restore(self.root, "rejected", bad)
                self.assertFalse((self.root / "rejected").exists())

    def test_offline_lock_prevents_changes(self):
        with core.lock(self.root, "java.lock"):
            with self.assertRaises(RuntimeError):
                storage.select(self.root, "new", create=True)
        with patch("ctsm.core.external", return_value=123):
            with self.assertRaises(RuntimeError):
                storage.create(self.root)

    def test_mod_inventory_and_mutations(self):
        self.make_mod("one.jar", id="same", depends={"unknown": "*"}, breaks={"other": "*"})
        self.make_mod("two.jar", id="same")
        self.make_mod("other.jar", id="other")
        data = mods.inventory(self.root)
        self.assertEqual(data[0]["missing"], ["unknown"])
        self.assertTrue(data[0]["duplicate"])
        self.assertEqual(data[0]["conflicts"], ["other"])
        mods.mutate(self.root, "one.jar", "toggle")
        self.assertTrue((self.root / "mods/one.jar.disabled").is_file())
        self.assertTrue(list((core.profile(self.root) / "alteracoes").glob("*/one.jar")))
        mods.mutate(self.root, "one.jar.disabled", "remove")
        self.assertFalse((self.root / "mods/one.jar.disabled").exists())

    def test_fabric_version_predicates(self):
        self.assertTrue(matches("26.3+fabric", ">=26.3 <26.4"))
        self.assertTrue(matches("26.3.4", ["~26.3", "=27.0"]))
        self.assertFalse(matches("26.4-rc.1", "26.3.x"))
        self.assertTrue(matches("0.20.1", "^0.19.5"))
        self.assertFalse(matches("1.0-a.11", "<1.0-a.2"))
        self.assertTrue(matches("1.4", "=1.4.0"))
        self.assertIsNone(matches(None, ">=25"))

    def test_mod_install_rejects_incompatible_before_network(self):
        with patch("ctsm.mods.api") as api:
            with self.assertRaises(ValueError):
                mods.install(self.root, {"game_versions": ["25"], "loaders": ["fabric"]}, "26.3")
            api.assert_not_called()

    def test_modrinth_install_verifies_hash_and_dependencies(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("fabric.mod.json", json.dumps({
                "id": "exemplo", "version": "1.0", "depends": {"dependency": ">=2.0"}}))
        content = buffer.getvalue()
        url = "https://cdn.modrinth.com/data/exemplo/versions/v/example.jar"
        class Reply(io.BytesIO):
            def geturl(self):
                return url
        artifact = {"url": url, "filename": "example.jar", "size": len(content),
                    "hashes": {"sha512": "invalid"}}
        version = {"project_id": "exemplo", "game_versions": ["26.3"], "loaders": ["fabric"], "files": [artifact]}
        with patch("ctsm.mods.api", return_value={"server_side": "required"}), patch(
                "ctsm.mods.urllib.request.urlopen", side_effect=lambda *_args, **_kw: Reply(content)):
            with self.assertRaisesRegex(ValueError, "SHA-512"):
                mods.install(self.root, version, "26.3")
            artifact["hashes"]["sha512"] = hashlib.sha512(content).hexdigest()
            self.make_mod("dependency.jar", id="dependency", version="1.5")
            with self.assertRaisesRegex(ValueError, "depend"):
                mods.install(self.root, version, "26.3")
            self.make_mod("dependency.jar", id="dependency", version="2.1")
            self.assertEqual(mods.install(self.root, version, "26.3").read_bytes(), content)

    def test_automatic_backup_retention_preserves_manual_archives(self):
        manual = storage.create(self.root)
        for _ in range(3):
            storage.prune_automatic(self.root, storage.create(self.root), 2)
        self.assertTrue(manual.is_file())
        self.assertEqual(len(list(storage.archive_folder(self.root).glob("auto-*.zip"))), 2)

    def test_datapack_no_overwrite(self):
        pack = self.root / "teste.zip"
        with zipfile.ZipFile(pack, "w") as archive:
            archive.writestr("pack.mcmeta", "{}")
        storage.datapack(self.root, self.world.name, pack)
        with self.assertRaises(FileExistsError):
            storage.datapack(self.root, self.world.name, pack)
        storage.datapack(self.root, self.world.name, pack, remove=True)

    def test_datapack_rejects_entries_outside_archive_root(self):
        pack = self.root / "malformed.zip"
        with zipfile.ZipFile(pack, "w") as archive:
            archive.writestr("pack.mcmeta", "{}")
            archive.writestr("../outside.txt", "fixture")
        with self.assertRaises(ValueError):
            storage.datapack(self.root, self.world.name, pack)
        self.assertFalse((self.world / "datapacks" / pack.name).exists())

    def test_admin_commands_use_name_and_validate_input(self):
        self.assertEqual(admin.player_command("whitelist add", "Jogador"), "whitelist add Jogador")
        self.assertEqual(admin.player_command("tp", "Jogador", "1 64 -4"), "tp Jogador 1 64 -4")
        with self.assertRaises(ValueError):
            admin.player_command("kick", "@a")
        with self.assertRaises(ValueError):
            admin.player_command("tell", "Jogador", "olá\nstop")

    def test_integrations(self):
        self.assertIn("chunky radius 512", integrations.chunky_commands("minecraft:overworld", 0, 0, 512, "square"))
        self.assertEqual(integrations.tunnels(["abc.ply.gg:1234 => 127.0.0.1:25565",
                                              "other.ply.gg"]), ["abc.ply.gg:1234"])
        voice = self.root / "config/voicechat"
        voice.mkdir(parents=True)
        (voice / "voicechat-server.properties").write_text("port=24454\n")
        self.assertEqual(integrations.details(self.root, None)["voice"]["port"], "24454")

    def test_minecraft_status_packet_bounds(self):
        data = b'{"players":{"online":2}}'
        stream = io.BytesIO(status.packet(b"\x00" + status.packet(data)))
        self.assertEqual(status.read_response(stream)["players"]["online"], 2)
        with self.assertRaises(ValueError):
            status.read_response(io.BytesIO(status.varint(65537)))

    def test_spark_parser_uses_explicit_headers(self):
        manager = supervisor.Manager(self.root)
        manager.parse("1.0, 1.0, 1.0")
        self.assertIsNone(manager.tps)
        manager.parse("TPS from last 5s, 10s, 1m, 5m, 15m:")
        manager.parse(" *20.0, 19.8, 18.0, 17.0, 16.0")
        manager.parse("Tick durations (min/med/95%ile/max ms) from last 10s, 1m:")
        manager.parse(" 3.4/5.8/11.0/23.0; 3.2/5.3/10.0/23.0")
        self.assertEqual(manager.tps, 20)
        self.assertEqual(manager.mspt, 5.8)
        manager.parse("Teste joined the game")
        manager.parse("[⚡] Player Teste has 42 ms ping.")
        manager.parse('Teste has the following entity data: "minecraft:the_end"')
        metrics = manager.snapshot(0)["player_metrics"]["Teste"]
        self.assertEqual(metrics, {"ping": "42", "dimension": "minecraft:the_end"})

    def test_hardware_sample(self):
        sample = Monitor().sample(self.root, os.getpid())
        self.assertGreater(sample["disk"], 0)
        self.assertTrue(sample["cores"])
        self.assertGreater(sample["server"]["ram"], 0)

    def test_playit_start_status_and_stop(self):
        manager = supervisor.Manager(self.root)
        home = self.root.parent / "home"
        workdir = home / "playit"
        workdir.mkdir(parents=True)
        config = home / ".config/playit_gg"
        config.mkdir(parents=True)
        binary = workdir / "playit"
        binary.write_text("#!/bin/sh\nexit 0\n")
        binary.chmod(0o700)
        hello = {"message_kind": "hello", "data": {"protocol": {"ipc_version": 3}}}
        response = {"message_kind": "response", "data": {
            "ipc_version": 3, "request_id": 1, "response": {
                "type": "state", "data": {"state": "running", "data": {"tunnels": [
                    {"display_address": "minecraft.ply.gg", "is_disabled": False},
                    {"display_address": "disabled.ply.gg", "is_disabled": True},
                ]}},
            },
        }}
        with (patch.dict(os.environ, {"HOME": str(home)}),
              patch.object(supervisor.socket, "socket") as socket,
              patch.object(supervisor.subprocess, "Popen") as popen):
            client = socket.return_value.__enter__.return_value
            client.connect.side_effect = ConnectionRefusedError
            with self.assertRaisesRegex(RuntimeError, "Credencial"):
                manager.start_agent()
            (config / "playit.toml").touch()
            process = popen.return_value
            process.poll.return_value = None
            manager.start_agent()
            manager.start_agent()
            popen.assert_called_once()
            args = popen.call_args
            self.assertEqual(args.args[0][1:3], ["-m", "ctsm.logfiles"])
            self.assertEqual(args.args[0][-6:], [str(workdir), str(binary), "--socket-path", str(config / "playit.sock"),
                                                 "--secret-path", str(config / "playit.toml")])
            self.assertTrue(args.kwargs["start_new_session"])

            client.connect.side_effect = None
            client.makefile.return_value = io.BytesIO(
                b"".join(json.dumps(frame).encode() + b"\n" for frame in (hello, response))
            )
            manager.agent_logs.write_text("Log de teste\nsecret=exemplo\n")
            manager.poll_agent()
            shot = manager.snapshot(0)
            self.assertEqual(shot["agent"], "Conectado")
            self.assertEqual(shot["playit_addresses"], ["minecraft.ply.gg"])
            self.assertEqual(shot["playit_logs"], ["Log de teste"])
            self.assertEqual(json.loads(client.sendall.call_args.args[0])["request"], {"type": "get_state"})

            manager.stop_agent()
            process.send_signal.assert_called_once_with(supervisor.signal.SIGINT)

            manager.agent = None
            manager.start_agent()
            popen.assert_called_once()  # O socket já responde antes de lançar outro processo.
            response["data"]["response"] = {"type": "stop", "data": {"accepted": True}}
            client.makefile.return_value = io.BytesIO(
                b"".join(json.dumps(frame).encode() + b"\n" for frame in (hello, response))
            )
            manager.stop_agent()
            self.assertEqual(json.loads(client.sendall.call_args.args[0])["request"], {"type": "stop"})

    def test_supervisor_process_lifecycle_and_backup(self):
        executable = self.root / "java"
        executable.write_text("""#!/usr/bin/env python3
import sys
print('[00:00:00] [Server thread/INFO]: Starting minecraft server version 26.3', flush=True)
print('[00:00:01] [Server thread/INFO]: Done (1.0s)!', flush=True)
print('[00:00:02] [Server thread/INFO]: Teste joined the game', flush=True)
for line in sys.stdin:
    if line.strip() == 'stop':
        break
    if line.strip() == 'simular-falha':
        sys.exit(42)
""")
        executable.chmod(0o700)
        (self.root / "server.jar").touch()
        core.atomic(core.profile(self.root) / "settings.json", json.dumps({"java": str(executable), "jvm": []}).encode())
        manager = supervisor.Manager(self.root)
        reader_threads = []
        read_java = manager.read_java

        def follow_java(*args):
            reader_threads.append(threading.current_thread())
            return read_java(*args)

        manager.read_java = follow_java
        launch_agent = patch.object(manager, "start_agent")
        start_agent = launch_agent.start()
        self.addCleanup(launch_agent.stop)

        def until(predicate, seconds=6):
            deadline = time.monotonic() + seconds
            while not predicate() and time.monotonic() < deadline:
                time.sleep(.03)
            self.assertTrue(predicate())

        try:
            with manager.mutex:
                pid = manager.start()
                with self.assertRaises(RuntimeError):
                    manager.start()
            until(lambda: start_agent.call_count == 1)
            start_agent.assert_called_once_with()
            until(lambda: "Teste" in manager.players)
            self.assertEqual(manager.version, "26.3")
            self.assertEqual(manager.state, "online")
            with manager.mutex:
                manager.backup(allow_stop=True)
            until(lambda: manager.java is not None and manager.java.pid != pid and manager.ready)
            self.assertTrue(list(storage.archive_folder(self.root).glob("*.zip")))
            until(lambda: start_agent.call_count == 2)
            with manager.mutex:
                manager.command("simular-falha")
            until(lambda: manager.state == "erro")
            with core.db(self.root) as conn:
                self.assertGreaterEqual(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 1)
        finally:
            if manager.java:
                manager.java.kill()
                manager.java.wait()
            for thread in reader_threads:
                thread.join(timeout=2)
                self.assertFalse(thread.is_alive())

    def test_ipc_handler_serialization_and_uid(self):
        manager = supervisor.Manager(self.root)
        server = SimpleNamespace(manager=manager)
        def exchange(payload, uid):
            wire = io.BytesIO()
            handler = supervisor.Handler.__new__(supervisor.Handler)
            handler.request = SimpleNamespace(settimeout=lambda _: None,
                                              getsockopt=lambda *_: struct.pack("3i", 123, uid, 123))
            handler.server = server
            handler.rfile = io.BytesIO(payload)
            handler.wfile = wire
            handler.handle()
            return wire.getvalue()

        self.assertEqual(json.loads(exchange(b'{"action":"ping"}\n', os.getuid())), {"result": True})
        status = json.loads(exchange(b'{"action":"snapshot"}\n', os.getuid()))
        self.assertEqual(status["result"]["state"], "offline")
        self.assertIn("error", json.loads(exchange(b'{"action":"nao-existe"}\n', os.getuid())))
        self.assertEqual(exchange(b'{"action":"start"}\n', os.getuid() + 1), b"")

    def test_external_log_cursor(self):
        folder = self.root / "logs"
        folder.mkdir()
        path = folder / "latest.log"
        path.write_text("primeiro\n")
        manager = supervisor.Manager(self.root)
        manager.read_external()
        with path.open("a") as stream:
            stream.write("segundo\n")
        manager.read_external()
        manager.read_external()
        self.assertEqual([line for _, line in manager.lines], ["primeiro", "segundo"])


if __name__ == "__main__":
    unittest.main()
