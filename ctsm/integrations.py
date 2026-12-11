"""Informações específicas verificáveis no sistema local."""
import json
import re
import shutil
from pathlib import Path

import psutil

from .core import child, copy_backup, offline, properties, atomic
from .storage import bytes_used, active, world

TUNNEL = re.compile(r"\b([a-zA-Z0-9][a-zA-Z0-9.-]*\.(?:ply\.gg|joinmc\.link|playit\.gg)(?::\d{1,5})?)\b")


def tunnels(logs: list[str]) -> list[str]:
    return sorted({m[1] for line in logs if "=>" in line for m in TUNNEL.finditer(line)})


def details(root: Path, pid: int | None) -> dict:
    path = root / "config/voxyserver.json"
    voxy = json.loads(path.read_text()) if path.is_file() else {}
    voice = properties(root / "config/voicechat/voicechat-server.properties")
    keys = ["port", "bind_address", "voice_host", "max_voice_distance", "force_voice_chat", "codec"]
    selected = {key: voice[key] for key in keys if key in voice}
    listening = None
    if pid and selected:
        try:
            port = int(voice.get("port", 24454))
            if port == -1:
                port = int(properties(root / "server.properties").get("server-port", 25565))
            listening = any(entry.laddr.port == port for entry in psutil.Process(pid).net_connections(kind="udp")
                            if entry.laddr)
        except (psutil.Error, ValueError):
            pass
    base = world(root, active(root))
    caches = []
    if base.exists():
        for p in (base / "voxyserver", base / "voxy"):
            if p.is_dir() and not p.is_symlink():
                caches.append((p.relative_to(base).as_posix(), bytes_used(p)))
    return {"voxy": voxy, "voice": selected, "udp": listening, "caches": caches,
            "chunky": any((root / "mods").glob("Chunky-*.jar")),
            "voxy_installed": any((root / "mods").glob("VoxyServer-*.jar")),
            "voice_installed": any((root / "mods").glob("voicechat-*.jar"))}


def save_voxy(root: Path, raw: str):
    update = json.loads(raw)
    with offline(root):
        path = child(root, "config/voxyserver.json")
        previous = json.loads(path.read_text())
        if not isinstance(update, dict) or set(update) != set(previous) or any(
                type(value) is not type(previous[key]) for key, value in update.items()):
            raise ValueError("Preserve as chaves e os tipos da configuração existente.")
        copy_backup(root, path)
        atomic(path, (json.dumps(update, indent=2) + "\n").encode())


def chunky_commands(dimension: str, x: int, z: int, radius: int, shape: str):
    if not re.fullmatch(r"[a-z0-9_.-]+:[a-z0-9_./-]+", dimension):
        raise ValueError("Use um identificador de dimensão como minecraft:overworld.")
    if not (1 <= radius <= 30_000_000) or shape not in {"square", "circle"}:
        raise ValueError("Raio ou formato inválido.")
    return [f"chunky world {dimension}", f"chunky shape {shape}",
            f"chunky center {x} {z}", f"chunky radius {radius}"]


def clear_voxy(root: Path):
    import tempfile
    with offline(root):
        folder = child(world(root, active(root)), "voxyserver")
        if not folder.is_dir():
            raise ValueError("Cache VoxyServer não encontrado.")
        copy_backup(root, folder)
        with tempfile.TemporaryDirectory(dir=root, prefix=".ctsm-") as stage:
            folder.rename(Path(stage) / "voxyserver")
