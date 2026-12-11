"""Cadastro por diretório real e formato portátil sem caminhos ou credenciais."""
import json
import re
import socket

import psutil
from contextlib import contextmanager
from pathlib import Path

from . import core
from .core import atomic, child, offline, private_dir, profile, properties, read_json, settings
from .launch_validation import jvm_arguments
from .platform_io import PORTABLE, WINDOWS, lock_file

LIMITS = {"interval": (1, 60), "retention": (1, 365), "snapshot_retention": (0, 365),
          "log_mib": (1, 128), "log_segments": (1, 12)}
FORMAT = "ctsm-profile"


@contextmanager
def registry_lock():
    with (private_dir(core.STATE) / "profiles.lock").open("a+b") as handle:
        lock_file(handle, blocking=True)
        yield


def registry():
    rows = read_json(private_dir(core.STATE) / "profiles.json", {})
    return {str(PORTABLE / path): name for path, name in rows.items()} if WINDOWS else rows


def save_registry(rows):
    atomic(core.STATE / "profiles.json", json.dumps({core.stored_path(Path(path)): name
                                                      for path, name in rows.items()}).encode())


def list_profiles(root):
    rows = registry()
    rows.setdefault(str(root), root.name)
    return [{"id": core.profile_key(Path(path)), "root": path, "name": name,
             "selected": path == str(root), "available": Path(path).is_dir()}
            for path, name in rows.items()]


def port(root):
    return int(properties(child(root, "server.properties")).get("server-port", "25565"))


def server_ports(root, minecraft_port=None):
    config = properties(child(root, "server.properties"))
    candidates = [("tcp", int(config.get("server-port", "25565")) if minecraft_port is None else minecraft_port)]
    if config.get("enable-rcon") == "true":
        candidates.append(("tcp", int(config.get("rcon.port", "25575"))))
    if config.get("enable-query") == "true":
        candidates.append(("udp", int(config.get("query.port", "25565"))))
    if len(candidates) != len(set(candidates)) or any(not 1 <= value <= 65535 for _, value in candidates):
        raise ValueError("Portas Minecraft, RCON ou Query inválidas ou conflitantes.")
    return set(candidates)


def check_port(root, value, rows=None):
    requested = server_ports(root, value)
    for directory in registry() if rows is None else rows:
        other = Path(directory)
        if other != root and other.is_dir() and requested & server_ports(other):
            raise ValueError("Porta Minecraft, RCON ou Query já reservada por outro perfil cadastrado.")
    return requested


def reserve_port(root, value):
    rows = registry()
    requested = check_port(root, value, rows)
    check_listeners(requested)
    if str(root) not in rows:
        rows[str(root)] = root.name
        save_registry(rows)


def check_listeners(requested):
    try:
        listening = psutil.net_connections(kind="inet")
    except (OSError, psutil.AccessDenied):
        raise RuntimeError("Não foi possível verificar as portas do servidor.") from None
    occupied = {("tcp" if entry.type == socket.SOCK_STREAM else "udp", entry.laddr.port)
                for entry in listening if entry.laddr and
                (entry.status == psutil.CONN_LISTEN or entry.type == socket.SOCK_DGRAM)}
    if requested & occupied:
        raise RuntimeError("Uma porta do servidor já está em uso neste computador.")


def portable(root):
    config = settings(root)
    return validate({"format": FORMAT, "version": 1, "settings": {
        key: config[key] for key in (*LIMITS, "jvm")
    }})


def validate(data):
    if (not isinstance(data, dict) or set(data) != {"format", "version", "settings"}
            or data["format"] != FORMAT or type(data["version"]) is not int or data["version"] != 1):
        raise ValueError("Formato ou versão de perfil incompatível.")
    config = data["settings"]
    if not isinstance(config, dict) or set(config) != {*LIMITS, "jvm"}:
        raise ValueError("Campos de perfil inválidos.")
    for key, (low, high) in LIMITS.items():
        if type(config[key]) is not int or not low <= config[key] <= high:
            raise ValueError(f"Valor inválido para {key}.")
    jvm_arguments(config["jvm"])
    return data


def decode(raw):
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > 65536:
        raise ValueError("Arquivo de perfil excede 64 KiB.")
    def unique_keys(pairs):
        values = dict(pairs)
        if len(values) != len(pairs):
            raise ValueError("Campos duplicados no arquivo de perfil.")
        return values
    try:
        return validate(json.loads(raw, object_pairs_hook=unique_keys))
    except (json.JSONDecodeError, RecursionError, UnicodeError) as exc:
        raise ValueError("Arquivo JSON de perfil inválido.") from exc


def rename(root, name):
    if not isinstance(name, str) or not re.fullmatch(r"[\w .()\-]{1,64}", name.strip()):
        raise ValueError("Use até 64 caracteres no nome do perfil.")
    with registry_lock():
        rows = registry()
        check_port(root, port(root), rows)
        rows[str(root)] = name.strip()
        save_registry(rows)


def register(current, directory, mode, raw=None):
    root = Path(directory).resolve(strict=True)
    if not root.is_dir() or not child(root, "server.jar").is_file():
        raise ValueError("Selecione uma instalação Minecraft com server.jar.")
    if mode not in ("register", "duplicate", "import"):
        raise ValueError("Operação de perfil inválida.")
    with registry_lock():
        rows = registry()
        if current != root and current.is_dir():
            rows.setdefault(str(current), current.name)
        check_port(root, port(root), rows)
        if mode != "register":
            config = (portable(current) if mode == "duplicate" else decode(raw))["settings"]
            if root == current or str(root) in rows:
                raise ValueError("Selecione uma pasta de servidor ainda sem perfil cadastrado.")
            with offline(root):
                target = profile(root) / "settings.json"
                if target.exists():
                    raise ValueError("O servidor de destino já possui configurações.")
                atomic(target, json.dumps({**config, "playit_auto": False, "playit_scope": "isolated"}).encode())
                try:
                    rows[str(root)] = root.name
                    save_registry(rows)
                except OSError:
                    if str(root) not in registry():
                        target.unlink(missing_ok=True)
                    raise
        else:
            rows.setdefault(str(root), root.name)
            save_registry(rows)
    return str(root)


def resolve(root, key):
    selected = next((item for item in list_profiles(root) if item["id"] == key), None)
    if not selected or not selected["available"]:
        raise ValueError("Perfil indisponível.")
    path = Path(selected["root"])
    if path.resolve(strict=True) != path:
        raise ValueError("O caminho cadastrado mudou.")
    return str(path)
