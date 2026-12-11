"""Configuração, persistência local e identificação de processos."""
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import time
from contextlib import contextmanager
from itertools import chain
from pathlib import Path

import psutil

from .platform_io import PORTABLE, WINDOWS, linked, lock_file, private

STATE = PORTABLE / "data" if WINDOWS else Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "ct-server-manager"
DEFAULT = (PORTABLE if WINDOWS else Path.home()) / "minecraft-server"
LOG_DEFAULTS = {"log_mib": 8, "log_segments": 3}
DEFAULT_ARGS = ["--enable-native-access=ALL-UNNAMED", "-Xms2G", "-Xmx4G"]
LOG = logging.getLogger(__name__)


def private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not private(path):
        raise PermissionError(f"Diretório de estado precisa ser privado: {path}")
    return path


def stored_path(path):
    resolved = path.resolve()
    if WINDOWS and resolved.is_relative_to(PORTABLE):
        return str(resolved.relative_to(PORTABLE))
    return str(resolved)


def profile_key(root):
    return hashlib.sha256(os.fsencode(os.path.normcase(stored_path(root)))).hexdigest()[:24]


def profile(root: Path) -> Path:
    name = profile_key(root)
    return private_dir(private_dir(STATE) / name)


def atomic(path: Path, data: bytes) -> None:
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            if not WINDOWS:
                os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        if not WINDOWS:
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        Path(name).unlink(missing_ok=True)


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


SETTINGS_DEFAULTS = {
    "java": "java", "jvm": DEFAULT_ARGS, "restart": False, "interval": 2,
    "backup_hours": 0, **LOG_DEFAULTS, "retention": 7, "snapshot_retention": 0,
    "playit": "playit" if WINDOWS else "~/playit/playit", "playit_auto": not WINDOWS,
    "playit_scope": "isolated" if WINDOWS else "shared", "address": "",
}


def settings(root: Path) -> dict:
    return {**SETTINGS_DEFAULTS, **read_json(profile(root) / "settings.json", {})}


@contextmanager
def db(root: Path):
    conn = sqlite3.connect(profile(root) / "history.sqlite", timeout=.5)
    try:
        with conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS sessions
                         (id INTEGER PRIMARY KEY, player TEXT, entered REAL, exited REAL)""")
            yield conn
    finally:
        conn.close()


def processes() -> tuple:
    return tuple(psutil.process_iter(["pid", "name", "cmdline", "cwd"]))


def external(root: Path, exclude: int = 0) -> int | None:
    for proc in processes():
        info = proc.info
        args = info["cmdline"] or []
        cwd = info["cwd"]
        if proc.pid == exclude or not cwd or "-jar" not in args:
            continue
        index = args.index("-jar") + 1
        if index < len(args) and (Path(cwd) / args[index]).resolve() == (root / "server.jar").resolve():
            if info["name"] and (info["name"].lower().startswith("java") or Path(args[0]).name.lower().startswith("java")):
                return proc.pid
    return None


@contextmanager
def lock(root: Path, name: str):
    with (profile(root) / name).open("a+b") as stream:
        try:
            lock_file(stream)
        except BlockingIOError as exc:
            raise RuntimeError("Outra operação está em andamento.") from exc
        yield stream


@contextmanager
def offline(root: Path):
    with lock(root, "operation.lock"):
        with lock(root, "java.lock"):
            if external(root):
                raise RuntimeError("Desligue o servidor antes de alterar os arquivos.")
            yield


def child(root: Path, name: str) -> Path:
    path = Path(name)
    if path.anchor or not path.parts or ".." in path.parts or (WINDOWS and any(os.path.isreserved(part) for part in path.parts)):
        raise ValueError("Caminho inválido.")
    current = root
    for part in path.parts:
        current = current / part
        if linked(current):
            raise ValueError("Links simbólicos não são aceitos nesta operação.")
    if current.resolve() == root or not current.resolve().is_relative_to(root):
        raise ValueError("Caminho fora do diretório permitido.")
    return current


def require_space(destination: Path, sizes, overhead=0):
    if WINDOWS:
        from .platform_io import allocation_unit
        block = allocation_unit(destination)
    else:
        block = os.statvfs(destination).f_frsize
    required = overhead + sum(max(block, (size + block - 1) // block * block) for size in sizes)
    if required > shutil.disk_usage(destination).free:
        raise OSError("Espaço insuficiente no destino da operação.")


def tree_sizes(path: Path):
    for member in chain((path,), path.rglob("*")):
        if linked(member):
            raise ValueError("A origem contém links ou junções.")
        mode = member.lstat().st_mode
        if stat.S_ISREG(mode):
            yield member.stat().st_size
        elif stat.S_ISDIR(mode):
            yield 0
        else:
            raise ValueError("A origem contém links simbólicos ou arquivos especiais.")


def copy_backup(root: Path, path: Path) -> Path:
    directory = private_dir(profile(root) / "alteracoes")
    with lock(root, "snapshots.lock"):
        retention = settings(root)["snapshot_retention"]
        if type(retention) is not int or not 0 <= retention <= 365:
            raise ValueError("Retenção de snapshots inválida.")
        if retention:
            directory = private_dir(directory / "gerenciados")
        require_space(directory, tree_sizes(path), overhead=1024 * 1024)
        with tempfile.TemporaryDirectory(prefix=".snapshot-", dir=directory) as temporary:
            stage = Path(temporary) / "snapshot"
            stage.mkdir(mode=0o700)
            destination = stage / path.name
            if path.is_dir():
                shutil.copytree(path, destination)
            else:
                shutil.copy2(path, destination)
            final = directory / f"{time.time_ns():020d}"
            stage.rename(final)
        if retention:
            cutoff = int(final.name) - retention * 86_400 * 10**9
            for item in directory.iterdir():
                if (not re.fullmatch(r"[0-9]{20}", item.name) or int(item.name) >= cutoff
                        or not item.is_dir() or item.is_symlink()):
                    continue
                try:
                    shutil.rmtree(item)
                except OSError:
                    LOG.warning("Falha ao limpar snapshot %s.", item, exc_info=True)
        return final / path.name


_PROPERTY = re.compile(r"^([ \t\f]*)((?:\\.|[^\\\s#!:=])+)([ \t\f]*[:=][ \t\f]*|[ \t\f]+|$)(.*)$")
_ESCAPE = re.compile(r"\\(?:u([0-9a-fA-F]{4})|(.)|$)")


def _unescape(value: str) -> str:
    escapes = {"t": "\t", "n": "\n", "r": "\r", "f": "\f", None: ""}
    def replace(match):
        if match[1]:
            return chr(int(match[1], 16))
        return escapes.get(match[2], match[2])
    decoded = _ESCAPE.sub(replace, value)
    return decoded.encode("utf-16", errors="surrogatepass").decode("utf-16", errors="replace")


def _property_records(lines: list[str]):
    index = 0
    while index < len(lines):
        begin = index
        raw = lines[index].rstrip("\r\n")
        if not raw.lstrip().startswith(("#", "!")):
            while (len(raw) - len(raw.rstrip("\\"))) % 2:
                raw = raw[:-1]
                index += 1
                if index == len(lines):
                    break
                raw += lines[index].rstrip("\r\n").lstrip(" \t\f")
            if match := _PROPERTY.fullmatch(raw):
                yield begin, min(index + 1, len(lines)), match
        index += 1


def properties(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8", errors="replace", newline="") as stream:
        return {_unescape(match[2]): _unescape(match[4]) for _, _, match in _property_records(stream.readlines())}


def edit_properties(path: Path, updates: dict[str, str]) -> None:
    original = path.read_bytes() if path.exists() else b""
    lines = original.decode("utf-8", errors="surrogateescape").splitlines(keepends=True)
    ending = "\r\n" if b"\r\n" in original else "\n"
    pending = {}
    for key, value in updates.items():
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+", key) or "\x00" in value:
            raise ValueError("Propriedade inválida.")
        escaped = value.replace("\\", "\\\\").replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")
        pending[key] = "\\" + escaped if escaped.startswith(" ") else escaped
    for begin, end, match in reversed(list(_property_records(lines))):
        key = _unescape(match[2])
        if key in pending:
            separator = match[3] or "="
            lines[begin:end] = [f"{match[1]}{match[2]}{separator}{pending.pop(key)}{ending}"]
    if pending and lines and not lines[-1].endswith(("\r", "\n")):
        lines[-1] += ending
    lines.extend(f"{key}={value}{ending}" for key, value in pending.items())
    atomic(path, "".join(lines).encode("utf-8", errors="surrogateescape"))


def tail(path: Path, count: int = 300) -> list[str]:
    try:
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 512_000))
            return stream.read(512_000).decode(errors="replace").splitlines()[-count:]
    except FileNotFoundError:
        return []
