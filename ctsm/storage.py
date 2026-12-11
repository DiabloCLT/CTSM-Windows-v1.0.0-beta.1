"""Arquivos de mundos e cópias verificadas, fora da árvore do servidor."""
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
import zipfile
from itertools import chain
from pathlib import Path

from .core import child, copy_backup, edit_properties, lock, offline, private_dir, profile, properties, require_space, tree_sizes
from .zip_safety import ZipBudget
from .platform_io import WINDOWS, commit_new, linked, private, share_read


ZIP_FILE_LIMIT = 16 * 1024**3
ZIP_TOTAL_LIMIT = 128 * 1024**3
ZIP_ENTRY_LIMIT = 1_000_000
RESERVE = 1024**2


def worlds(root: Path) -> list[str]:
    return sorted(p.name for p in root.iterdir()
                  if p.is_dir() and not linked(p) and (p / "level.dat").is_file())


def bytes_used(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if not linked(p) and p.is_file())


def world(root: Path, name: str) -> Path:
    if not name or any(c in name for c in "\n\r\\") or Path(name).name != name or name.startswith(".") or name in {"config", "mods", "logs", "libraries", "versions", "ct-server-manager"}:
        raise ValueError("Nome de mundo inválido.")
    return child(root, name)


def active(root: Path) -> str:
    return properties(root / "server.properties").get("level-name", "world")


def select(root: Path, name: str, create=False):
    target = world(root, name)
    with offline(root):
        if create and target.exists():
            raise FileExistsError("Já existe um arquivo ou diretório com esse nome.")
        if not create and not (target / "level.dat").is_file():
            raise ValueError("Mundo sem level.dat.")
        config = child(root, "server.properties")
        if config.exists():
            copy_backup(root, config)
        edit_properties(config, {"level-name": name})


def archive_folder(root):
    return private_dir(profile(root) / "backups")


def check_backup_space(folder: Path, source: Path):
    def estimated_sizes():
        total = 0
        for size in tree_sizes(source):
            total += size
            if size > ZIP_FILE_LIMIT or total > ZIP_TOTAL_LIMIT:
                raise ValueError("O mundo excede o limite de tamanho dos backups ZIP.")
            yield size + size // 100 + 256

    require_space(folder, estimated_sizes(), overhead=RESERVE)


def create(root: Path, name: str | None = None) -> Path:
    with offline(root):
        return archive_world(root, world(root, name or active(root)))


def archive_world(root: Path, source: Path) -> Path:
    if not (source / "level.dat").is_file():
        raise ValueError("Mundo sem level.dat.")
    folder = archive_folder(root)
    check_backup_space(folder, source)
    with tempfile.TemporaryDirectory(dir=folder, prefix=".ctsm-backup-") as temporary:
        path = Path(temporary) / "backup.zip"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
            for member in source.rglob("*"):
                if linked(member):
                    raise ValueError("O mundo contém links simbólicos.")
                if member.is_file() and member.relative_to(source).as_posix() != "session.lock":
                    archive.write(member, member.relative_to(source).as_posix())
        verify(path)
        final = folder / (time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 1000000000:09d}.zip")
        path.rename(final)
        return final


def bundled_vanilla(root: Path) -> bool:
    try:
        with zipfile.ZipFile(root / "server.jar") as jar:
            manifest = ZipBudget(65536).read(jar, jar.getinfo("META-INF/MANIFEST.MF"), 65536)
            jar.getinfo("META-INF/versions.list")
            return b"Main-Class: net.minecraft.bundler.Main" in manifest.splitlines()
    except (OSError, KeyError, zipfile.BadZipFile, ValueError):
        return False


def btrfs_snapshot_command(source: Path):
    if WINDOWS:
        raise ValueError("No Windows, desligue o servidor antes de criar o backup.")
    executable = shutil.which("btrfs")
    if not executable or source.stat().st_ino != 256:
        raise ValueError("o mundo precisa ser um subvolume Btrfs dedicado")
    with Path("/proc/self/mountinfo").open() as mounts:
        for line in mounts:
            fields = line.split(" - ", 1)[0].split()
            mount = Path(re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), fields[4]))
            if source in mount.parents:
                raise ValueError("o mundo contém uma montagem aninhada")
    if any(member.is_dir() and member.stat().st_ino == 256 for member in source.rglob("*")):
        raise ValueError("o mundo contém subvolumes aninhados")
    def run(operation, *paths):
        result = subprocess.run([executable, "subvolume", operation, *paths],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        if result.returncode:
            raise OSError(f"Btrfs recusou a operação {operation}.")
    run("show", source)
    return run


def verify(path: Path) -> None:
    with zipfile.ZipFile(path) as archive:
        if "level.dat" not in archive.namelist() or archive.getinfo("level.dat").is_dir():
            raise ValueError("Backup inválido ou corrompido.")
        read_world_zip(archive)


def read_world_zip(archive: zipfile.ZipFile, target: Path | None = None, *, total_limit=None):
    if total_limit is None:
        total_limit = ZIP_TOTAL_LIMIT
    entries = archive.infolist()
    if (len(entries) > ZIP_ENTRY_LIMIT or sum(item.file_size for item in entries) > total_limit
            or any(item.file_size > ZIP_FILE_LIMIT for item in entries)):
        raise ValueError("ZIP excede o limite de descompactação.")
    paths = {}
    directories = set()
    for item in entries:
        relative = Path(item.filename)
        file_type = stat.S_IFMT(item.external_attr >> 16)
        if (not relative.parts or relative.anchor or ".." in relative.parts
                or (WINDOWS and any(os.path.isreserved(part) for part in relative.parts))
                or relative in paths or file_type not in {0, stat.S_IFDIR if item.is_dir() else stat.S_IFREG}):
            raise ValueError("ZIP contém entradas inválidas, repetidas, links ou arquivos especiais.")
        paths[relative] = item
        directories.update(relative.parents)
        if len(directories) > ZIP_ENTRY_LIMIT:
            raise ValueError("ZIP excede o limite de diretórios.")
    if any(path in paths and not paths[path].is_dir() for path in directories):
        raise ValueError("ZIP contém um arquivo no caminho de um diretório.")
    if target is not None:
        sizes = chain((item.file_size for item in entries), (0 for path in directories if path not in paths))
        require_space(target, sizes, overhead=RESERVE)
    budget = ZipBudget(total_limit)
    for item in entries:
        chunks = budget.chunks(archive, item, 0 if item.is_dir() else ZIP_FILE_LIMIT)
        if target is None or item.is_dir():
            for _ in chunks:
                pass
            if target is not None:
                child(target, item.filename).mkdir(parents=True, exist_ok=True)
        else:
            dest = child(target, item.filename)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as output:
                for chunk in chunks:
                    output.write(chunk)


def restore(root: Path, name: str, source: Path, replace=False):
    target = world(root, name)
    if linked(source):
        raise ValueError("A origem é um link simbólico.")
    source = source.resolve(strict=True)
    if source.is_dir() and root.is_relative_to(source):
        raise ValueError("A pasta de origem contém o destino.")
    with offline(root):
        if target.exists() and (not replace or not (target / "level.dat").is_file()):
            raise FileExistsError("O destino já existe.")
        with tempfile.TemporaryDirectory(dir=root, prefix=".ctsm-") as name:
            scratch = Path(name)
            staged = scratch / "world"
            if source.is_dir():
                require_space(root, tree_sizes(source), overhead=RESERVE)
                shutil.copytree(source, staged)
            else:
                staged.mkdir()
                with zipfile.ZipFile(source) as archive:
                    read_world_zip(archive, staged)
                if not (staged / "level.dat").is_file():
                    entries = list(staged.iterdir())
                    if len(entries) == 1 and entries[0].is_dir():
                        staged = entries[0]
            if not (staged / "level.dat").is_file():
                raise ValueError("A origem não contém um mundo Minecraft.")
            (staged / "session.lock").unlink(missing_ok=True)
            if not target.exists():
                staged.rename(target)
                return
            copy_backup(root, target)
            previous = Path(tempfile.mkdtemp(dir=root, prefix=".ctsm-previous-"))
            original = previous / target.name
            try:
                target.rename(original)
                try:
                    staged.rename(target)
                except OSError:
                    original.rename(target)
                    raise
                shutil.rmtree(original)
            finally:
                if not original.exists():
                    previous.rmdir()


def reset_dimension(root: Path, name: str, dimension: str):
    if dimension not in {"DIM-1", "DIM1"}:
        raise ValueError("Dimensão inválida.")
    with offline(root):
        base = world(root, name)
        modern = "the_nether" if dimension == "DIM-1" else "the_end"
        candidates = [child(base, dimension), child(base, f"dimensions/minecraft/{modern}")]
        paths = [path for path in candidates if path.is_dir()]
        if len(paths) != 1:
            raise ValueError("Esperado exatamente um diretório da dimensão.")
        path = paths[0]
        copy_backup(root, path)
        with tempfile.TemporaryDirectory(dir=root, prefix=".ctsm-") as stage:
            path.rename(Path(stage) / dimension)


def datapack(root: Path, name: str, source: Path, remove=False):
    if source.suffix.lower() != ".zip":
        raise ValueError("Selecione um datapack ZIP.")
    with offline(root):
        folder = child(world(root, name), "datapacks")
        folder.mkdir(exist_ok=True)
        dest = child(folder, source.name)
        if remove:
            copy_backup(root, dest)
            dest.unlink()
        else:
            if linked(source) or not source.is_file() or source.stat().st_size > 128 * 1024**2:
                raise ValueError("Selecione um ZIP regular de até 128 MiB.")
            require_space(folder, tree_sizes(source), overhead=RESERVE)
            with tempfile.TemporaryDirectory(dir=folder) as temp:
                stage = Path(temp) / source.name
                with share_read(source, reject_links=True) as incoming, stage.open("xb") as output:
                    if not stat.S_ISREG(os.fstat(incoming.fileno()).st_mode):
                        raise ValueError("Selecione um ZIP regular.")
                    remaining = 128 * 1024**2
                    while block := incoming.read(65536):
                        remaining -= len(block)
                        if remaining < 0:
                            raise ValueError("O datapack excede 128 MiB.")
                        output.write(block)
                with zipfile.ZipFile(stage) as archive:
                    if "pack.mcmeta" not in archive.namelist() or archive.getinfo("pack.mcmeta").is_dir():
                        raise ValueError("O ZIP não contém pack.mcmeta.")
                    read_world_zip(archive, total_limit=512 * 1024**2)
                commit_new(stage, dest)


def prune_automatic(root: Path, created: Path, retention: int):
    automatic = created.with_name("auto-" + created.name)
    created.rename(automatic)
    for item in sorted(archive_folder(root).glob("auto-*.zip"), reverse=True)[max(1, retention):]:
        item.unlink()


def clean_staging(root: Path):
    """Remove only abandoned, incomplete ZIP staging files created by this application."""
    with lock(root, "operation.lock"):
        for stage in archive_folder(root).glob(".ctsm-backup-*"):
            if (not private(stage) or not stage.is_dir()
                    or time.time() - stage.stat().st_mtime < 86400):
                continue
            entries = list(stage.iterdir())
            if entries and (len(entries) != 1 or entries[0].name != "backup.zip"
                            or linked(entries[0]) or not entries[0].is_file()):
                continue
            if entries:
                entries[0].unlink()
            stage.rmdir()
