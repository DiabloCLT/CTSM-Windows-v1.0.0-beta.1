"""Transporte privado do desktop. O supervisor continua usando o socket Unix atual."""
import argparse
import base64
import json
import os
import shutil
import subprocess
import shlex
import sqlite3
import sys
import time
from urllib.parse import quote
from pathlib import Path

from . import admin, integrations, mods, operations, profiles, status, storage, supervisor
from . import core
from .core import SETTINGS_DEFAULTS, atomic, child, db, lock, profile, properties, read_json, settings
from .mod_artwork import artwork, image_uri
from .monitor import Monitor
from .platform_io import WINDOWS
from .diagnostics import Diagnostics


class Poller:
    def __init__(self, root):
        self.root = root
        self.monitor = Monitor()
        self.diagnostics = Diagnostics()
        self.telemetry_error = None
        self.identity = None
        self.next_sample = self.next_probe = 0
        self.external_status = {}
        self.config = settings(root)
        self.notice_cursor = None
        self.previous_snapshot = None
        self.disconnected = False
        self.resource_samples = 0
        self.resource_alert = False
        self.critical_categories = set()
        self.native = None if WINDOWS else shutil.which("notify-send")

    def poll(self, data):
        root = self.root
        since = int(data.get("since", 0))
        stream = data.get("stream")
        if isinstance(stream, str) and len(stream) <= 24 and stream.isascii() and stream.isdecimal():
            stream = int(stream)
        try:
            snapshot = supervisor.request(root, "snapshot", since=since, stream=stream)
        except (ConnectionRefusedError, FileNotFoundError):
            if data.get("bridge_recovery") is True or stream is not None or self.previous_snapshot is not None:
                raise RuntimeError("Supervisor indisponível durante a recuperação da conexão.") from None
            supervisor.ensure(root)
            try:
                snapshot = supervisor.request(root, "snapshot", since=since, stream=stream)
            except (OSError, RuntimeError, TimeoutError):
                self.disconnected = True
                raise
        except (OSError, RuntimeError, TimeoutError):
            self.disconnected = True
            raise
        if isinstance(snapshot.get("stream"), int):
            snapshot = {**snapshot, "stream": str(snapshot["stream"])}
        now = time.monotonic()
        identity = snapshot.get("stream"), snapshot["pid"], snapshot.get("process_started")
        if identity != self.identity:
            self.identity = identity
            self.telemetry_error = None
            self.next_sample = self.next_probe = 0
            self.external_status = {}
        if snapshot["state"] == "externo":
            if now >= self.next_probe:
                self.next_probe = now + 5
                try:
                    self.external_status = status.probe(root)
                except (OSError, EOFError, ValueError):
                    self.external_status = {}
            snapshot["external_status"] = self.external_status
        else:
            self.next_probe = 0
            self.external_status = {}
        sample = None
        if not data.get("hidden") and now >= self.next_sample:
            self.config = settings(root)
            try:
                sample = self.monitor.sample(root, snapshot["pid"])
                self.telemetry_error = None
            except (OSError, ValueError) as error:
                self.telemetry_error = f"Coleta temporariamente indisponível. {error}"
            started = snapshot.get("process_started")
            server = sample.get("server") if sample else None
            if started is not None and server and server["identity"] != f"{snapshot['pid']}:{started}":
                sample["server"] = None
            self.next_sample = now + self.config["interval"]
        diagnostics = self.diagnostics.update(snapshot)
        try:
            notices, prefs = self.notices(snapshot, sample, diagnostics)
        except (OSError, sqlite3.Error, ValueError):
            notices, prefs = [], operations.DEFAULTS
        return {"root": str(root), "name": profiles.registry().get(str(root), root.name), "snapshot": snapshot, "sample": sample,
                "address": self.config["address"], "identity": ":".join(map(str, identity)),
                "diagnostics": diagnostics, "telemetry_error": self.telemetry_error,
                "notices": notices, "preferences": prefs, "interval": self.config["interval"]}

    def notices(self, snapshot, sample, diagnostics):
        root = self.root
        prefs = operations.preferences(root)
        previous = self.previous_snapshot
        stream = snapshot.get("stream") or ""
        if self.notice_cursor is None:
            self.notice_cursor = max((row[0] for row in operations.activity(root)), default=0)
        if previous is not None and (self.disconnected or previous != stream):
            operations.audit(root, "reconnect", cooldown=120)
        categories = {item["category"] for item in diagnostics
                      if item["severity"] == "erro" and item["category"] != "Encerramento"}
        if previous is not None and categories - self.critical_categories:
            operations.audit(root, "critical", cooldown=120)
        self.critical_categories = categories
        if sample:
            high = max(sample.get("cpu", 0), sample.get("ram", 0)) >= 90
            self.resource_samples = min(3, self.resource_samples + 1) if high else 0
            if self.resource_samples == 3 and high:
                if not self.resource_alert:
                    operations.audit(root, "resources", cooldown=300)
                self.resource_alert = True
            elif not high:
                self.resource_alert = False
        self.previous_snapshot = stream
        self.disconnected = False
        notices = []
        seen = set()
        for identifier, timestamp, code, _, _ in operations.activity(root, self.notice_cursor):
            self.notice_cursor = identifier
            if code not in prefs["notifications"] or code in seen or time.time() - timestamp > 120:
                continue
            seen.add(code)
            severity, message = operations.EVENTS[code]
            notices.append({"message": message, "severity": severity})
        if notices and prefs["delivery"] == "native" and self.native:
            try:
                result = subprocess.run(
                    [self.native, "--app-name=CT Server Manager", "--expire-time=5500",
                     "--urgency=" + ("low" if all(item["severity"] == "info" for item in notices) else "normal"),
                     "CT Server Manager", "\n".join(item["message"] for item in notices)],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=.75, check=False,
                )
                if result.returncode == 0:
                    notices.clear()
            except (OSError, subprocess.TimeoutExpired):
                pass
        return notices, prefs


class InventoryCache:
    def __init__(self):
        self.key = None
        self.rows = None

    def inventory(self, root, version):
        files = []
        for path in sorted((root / "mods").glob("*.jar*")):
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            files.append((path.name, info.st_ino, info.st_dev, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
        key = root, version, tuple(files), repr(mods.profile_versions(root, version))
        if key == self.key:
            return self.rows
        rows = mods.inventory(root, version)
        self.key = self.rows = None
        if not any(row.get("error") for row in rows) and len(json.dumps(rows, ensure_ascii=False)) <= 1_000_000:
            self.key, self.rows = key, rows
        return rows


def players(root):
    def entries(file):
        try:
            values = read_json(child(root, file), [])
        except (OSError, ValueError):
            return None
        if not isinstance(values, list):
            return None
        return [entry["name"] for entry in values if isinstance(entry, dict)
                and isinstance(entry.get("name"), str) and admin.NAME.fullmatch(entry["name"])
                and isinstance(entry.get("uuid"), str) and admin.UUID.fullmatch(entry["uuid"])]
    with db(root) as connection:
        sessions = connection.execute(
            "SELECT player,entered,exited FROM sessions ORDER BY id DESC LIMIT 500").fetchall()
    return {"ops": entries("ops.json"), "whitelist": entries("whitelist.json"),
            "banned": entries("banned-players.json"), "sessions": sessions}


def settings_form(root):
    props, config = properties(root / "server.properties"), settings(root)
    args = config["jvm"]
    panel = {key: str(config[key]).lower() if isinstance(config[key], bool) else str(config[key])
             for key in admin.PANEL if key not in {"minimum", "maximum", "jvm"}}
    for key, prefix, default in (("minimum", "-Xms", "2G"), ("maximum", "-Xmx", "4G")):
        panel[key] = next((arg[4:] for arg in args if arg.startswith(prefix)), default)
    panel["jvm"] = shlex.join([arg for arg in args if not arg.startswith(("-Xms", "-Xmx"))])
    fields = {key: {"label": heading, "value": props.get(key, default)}
              for key, (heading, default) in admin.FIELDS.items()}
    try:
        with (root / "server-icon.png").open("rb") as stream:
            icon = image_uri(stream.read(2_000_001))
    except FileNotFoundError:
        icon = None
    return {"playit_local": str(profile(root) / "playit" / "playit.toml"),
            "playit_shared": str(core.STATE.parent / "playit" / "playit.toml") if WINDOWS else None, "fields": fields, "labels": admin.PANEL, "panel": panel, "icon": icon,
            "modes": admin.MODES, "difficulties": admin.DIFFICULTIES}


def save_form(root, data):
    icon = None
    if encoded := data.get("icon"):
        if len(encoded) > 1_000_000:
            raise ValueError("Ícone excede o limite.")
        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtGui import QImage
        image = QImage.fromData(base64.b64decode(encoded, validate=True), "PNG")
        if (image.width(), image.height()) != (64, 64):
            raise ValueError("Selecione um PNG de 64 × 64 pixels.")
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buffer, "PNG"):
            raise ValueError("Falha ao codificar o ícone.")
        icon = bytes(buffer.data())
    values = {key: data["values"][key] for key in admin.FIELDS}
    config = {key: data["config"][key] for key in admin.PANEL
              if key in data["config"] or key not in {"log_mib", "log_segments", "playit_scope"}}
    edited = {key: values[key] for key in admin.FIELDS if data["baseline"].get(key) != values[key]}
    admin.save_settings(root, values, config, bool(edited), icon, edited)


def reset_settings(root, data):
    if data.get("confirmed") is not True:
        raise ValueError("Confirme a restauração dos parâmetros do painel.")
    with lock(root, "schedules.lock"), lock(root, "settings.lock"):
        atomic(profile(root) / "settings.json", json.dumps(SETTINGS_DEFAULTS).encode())


def chunky_configure(root, data):
    commands = integrations.chunky_commands(data["dimension"], int(data["x"]), int(data["z"]),
                                             int(data["radius"]), data["shape"])
    if data.get("start"):
        arguments = [command.split(" ", 2)[2] for command in commands]
        commands.append("chunky start " + " ".join(arguments))
    return supervisor.request(root, "chunky", commands=commands)


def archive(root, name):
    if Path(name).name != name or not name.endswith(".zip"):
        raise ValueError("Nome de backup inválido.")
    return child(storage.archive_folder(root), name)


def inspect_player(root, name):
    if not isinstance(name, str) or not admin.NAME.fullmatch(name):
        raise ValueError("Nome de jogador inválido.")
    deadline = time.monotonic() + 5
    since, stream = 0, None
    # Advance past existing replies before sending the read-only query.
    while True:
        snapshot = supervisor.request(root, "snapshot", since=since, stream=stream)
        stream = snapshot.get("stream")
        lines = snapshot["lines"]
        if lines:
            since = lines[-1][0]
        if len(lines) < 300:
            break
        if time.monotonic() >= deadline:
            raise TimeoutError("Não foi possível acompanhar o console para consultar o jogador.")
    if snapshot.get("managed") is not True or snapshot["state"] != "online" or name not in (snapshot.get("players") or []):
        raise ValueError("Selecione um jogador conectado ao servidor gerenciado.")

    supervisor.request(root, "inspect_player", name=name)
    expected = {"dimension": supervisor.DIMENSION}
    if any((root / "mods").glob("spark-*.jar")):
        expected["ping"] = supervisor.PING
    result = {}
    while time.monotonic() < deadline:
        current = supervisor.request(root, "snapshot", since=since, stream=stream)
        if (current.get("stream") != stream or current.get("pid") != snapshot.get("pid")
                or current["state"] != "online" or name not in (current.get("players") or [])):
            raise RuntimeError("A conexão do jogador ou do servidor mudou durante a consulta.")
        for seq, line in current["lines"]:
            since = seq
            message = supervisor.console_message(line)
            for key, pattern in expected.items():
                if (match := pattern.fullmatch(message)) and match[1] == name:
                    result[key] = match[2]
        if result.keys() == expected.keys():
            break
        time.sleep(.2)
    return result


def action(root, name, d, inventory=mods.inventory):
    def rpc(operation, /, **kwargs):
        return supervisor.request(root, operation, **kwargs)

    def player_action():
        try:
            return rpc("player_action", operation=d["action"], name=d["name"],
                       argument=d.get("argument", ""), confirmed=d.get("confirmed") is True)
        except RuntimeError as error:
            if str(error) == "'player_action'":
                raise RuntimeError("O supervisor ativo não oferece a operação administrativa segura para jogadores.") from error
            raise

    def install():
        version = rpc("snapshot").get("version")
        if not version or version != d["version"]:
            raise ValueError("A versão escolhida deve corresponder à versão detectada do servidor.")
        candidate = mods.api("/version/" + quote(d["id"], safe=""))
        replaces = d.get("file")
        if replaces:
            update = mods.update_for(root, replaces, version)
            if not update or update["id"] != candidate["id"]:
                raise ValueError("A atualização não corresponde ao mod instalado.")
        return mods.install(root, candidate, version, replaces)

    if name in {"start", "stop", "restart", "start_agent", "stop_agent"}:
        return rpc(name, confirmed=d.get("confirmed") is True) if name == "restart" else rpc(name)
    handlers = {
        "command": lambda: rpc("command", command=d["command"]),
        "inspect_player": lambda: inspect_player(root, d["name"]),
        "players": lambda: players(root),
        "player_action": player_action,
        "inventory": lambda: inventory(root, d.get("version") if isinstance(d.get("version"), str) and len(d["version"]) <= 128 else None),
        "mod_count": lambda: sum(path.is_file() and not path.is_symlink() for path in (root / "mods").glob("*.jar")),
        "mod_artwork": lambda: artwork(root, d["file"]),
        "mod_toggle": lambda: mods.mutate(root, d["file"], "toggle"),
        "mod_remove": lambda: mods.mutate(root, d["file"], "remove"),
        "mod_search": lambda: mods.search(d["term"], d["version"]),
        "mod_versions": lambda: mods.compatible(d["project"], d["version"]),
        "mod_update": lambda: mods.update_for(root, d["file"], d["version"]),
        "mod_install": install,
        "worlds": lambda: {"active": storage.active(root), "worlds": [
            {"name": name, "size": storage.bytes_used(folder),
             "dimensions": [p.relative_to(folder / "dimensions").as_posix() for p in (folder / "dimensions").glob("*/*") if p.is_dir()]
             + [path for path in ("DIM-1", "DIM1") if (folder / path).is_dir()]}
            for name in storage.worlds(root) if (folder := storage.world(root, name)).is_dir()]},
        "world_select": lambda: storage.select(root, d["name"], create=bool(d.get("create"))),
        "world_import": lambda: storage.restore(root, d["name"], Path(d["source"])),
        "world_reset": lambda: storage.reset_dimension(root, d["name"], d["dimension"]),
        "datapacks": lambda: sorted(p.name for p in (storage.world(root, d["name"]) / "datapacks").iterdir() if p.is_dir() or p.suffix == ".zip")
            if (storage.world(root, d["name"]) / "datapacks").is_dir() else [],
        "datapack_add": lambda: storage.datapack(root, d["name"], Path(d["source"])),
        "datapack_remove": lambda: storage.datapack(root, d["name"], Path(d["pack"]), remove=True),
        "backups": lambda: {"size": storage.bytes_used(storage.world(root, storage.active(root))), "files": [
            {"name": p.name, "size": p.stat().st_size, "time": p.stat().st_mtime}
            for p in sorted(storage.archive_folder(root).glob("*.zip"), reverse=True) if p.is_file()]},
        "backup": lambda: rpc("backup", world=d.get("world"), allow_stop=d.get("allow_stop") is True),
        "backup_verify": lambda: storage.verify(archive(root, d["file"])),
        "backup_restore": lambda: storage.restore(root, d["name"], archive(root, d["file"]), replace=True),
        "integrations": lambda: integrations.details(root, rpc("snapshot").get("pid")),
        "chunky_configure": lambda: chunky_configure(root, d),
        "chunky_action": lambda: rpc("chunky", commands=[{"pause": "chunky pause", "continue": "chunky continue",
             "cancel": "chunky cancel", "confirm": "chunky confirm"}[d["command"]]]),
        "voxy_save": lambda: integrations.save_voxy(root, d["raw"]),
        "voxy_clear": lambda: integrations.clear_voxy(root),
        "preferences": lambda: operations.preferences(root),
        "preferences_save": lambda: operations.save_preferences(root, d["values"]),
        "preferences_reset": lambda: operations.save_preferences(root, operations.DEFAULTS)
            if d.get("confirmed") is True else None,
        "schedules": lambda: operations.schedule_status(root),
        "schedule_edit": lambda: operations.edit_schedule(root, d),
        "activity": lambda: [{"time": when, "severity": operations.EVENTS[code][0],
                              "message": operations.EVENTS[code][1], "source": source, "detail": detail}
                             for _, when, code, source, detail in operations.activity(root)],
        "profiles": lambda: profiles.list_profiles(root),
        "profile_rename": lambda: profiles.rename(root, d["name"]),
        "profile_resolve": lambda: profiles.resolve(root, d["id"]),
        "profile_register": lambda: profiles.register(root, d["root"], d["mode"], d.get("raw")),
        "profile_export_data": lambda: profiles.portable(root),
        "profile_preview": lambda: profiles.decode(d["raw"]),
        "settings": lambda: settings_form(root),
        "settings_save": lambda: save_form(root, d),
        "settings_reset": lambda: reset_settings(root, d),
    }
    if name not in handlers:
        raise ValueError("Operação desconhecida.")
    return handlers[name]()


def respond(fn, wire=None, logger=None):
    try:
        value = fn()
        response = {"result": str(value) if isinstance(value, Path) else value}
        print(json.dumps(response, ensure_ascii=False, allow_nan=False), file=wire, flush=True)
    except BrokenPipeError:
        raise
    except Exception as exc:
        if logger and not isinstance(exc, (ValueError, RuntimeError, OSError)):
            from .bridge_boot import log_failure
            log_failure(logger, "request", exc)
        message = str(exc) if isinstance(exc, (ValueError, RuntimeError, OSError)) else "Falha interna na ponte Python."
        print(json.dumps({"error": message or type(exc).__name__}, ensure_ascii=False), file=wire, flush=True)


def main(wire=None, ready=None, logger=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--poller", action="store_true")
    mode.add_argument("--actions", action="store_true")
    args = parser.parse_args()
    if not WINDOWS and os.geteuid() == 0:
        raise PermissionError("Execute como usuário comum.")
    root = args.root.resolve(strict=True)
    poller = Poller(root) if args.poller else None
    cache = InventoryCache() if args.actions else None

    def run(line):
        request = json.loads(line)
        if poller is not None:
            return poller.poll(request)
        return action(root, request["action"], request["data"], cache.inventory if cache else mods.inventory)

    if ready is not None:
        print(json.dumps({"ready": ready}), file=wire, flush=True)
    while line := sys.stdin.buffer.readline(4_000_001):
        if len(line) > 4_000_000 or not line.endswith(b"\n"):
            if logger:
                logger.warning("phase=frame invalid_size_or_terminator")
            break
        respond(lambda: run(line), wire, logger)
        if not (args.poller or args.actions):
            break


if __name__ == "__main__":
    main()
