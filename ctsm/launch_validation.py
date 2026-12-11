"""Opções de inicialização e resolução de executáveis locais."""
import os
import re
import shutil
import stat
from pathlib import Path

from .platform_io import PORTABLE, WINDOWS, linked

MEMORY = re.compile(r"[1-9][0-9]{0,6}[MmGg]")
JVM_OPTION = re.compile(
    r"--enable-native-access=ALL-UNNAMED|-server|-ea|-da|"
    r"-XX:[+-](?:UseG1GC|UseZGC|ZGenerational|UseShenandoahGC|UseParallelGC|"
    r"UseSerialGC|ParallelRefProcEnabled|DisableExplicitGC|AlwaysPreTouch|"
    r"UseStringDeduplication|UnlockExperimentalVMOptions|PerfDisableSharedMem)|"
    r"-XX:(?:MaxGCPauseMillis|G1NewSizePercent|G1MaxNewSizePercent|G1HeapRegionSize|"
    r"G1ReservePercent|G1HeapWastePercent|G1MixedGCCountTarget|InitiatingHeapOccupancyPercent|"
    r"G1MixedGCLiveThresholdPercent|G1RSetUpdatingPauseTimePercent|SurvivorRatio|"
    r"MaxTenuringThreshold|ParallelGCThreads|ConcGCThreads)=[1-9][0-9]{0,6}[kKmMgG]?|"
    r"-Dusing\.aikars\.flags=https://mcflags\.emc\.gs|-Daikars\.new\.flags=true"
)
EXECUTABLE_NAMES = {"java": {"java"}, "playit": {"playit", "playitd"}, "playit-cli": {"playit-cli"}}


def memory(raw):
    if not MEMORY.fullmatch(raw):
        raise ValueError("Use valores de RAM como 512M ou 4G.")
    return int(raw[:-1]) * (1024 if raw[-1].lower() == "g" else 1)


def jvm_arguments(args, *, allow_memory=True):
    if not isinstance(args, list) or len(args) > 128:
        raise ValueError("Lista de argumentos JVM inválida.")
    heap = {}
    for arg in args:
        if isinstance(arg, str):
            if JVM_OPTION.fullmatch(arg):
                continue
            if allow_memory and arg.startswith(("-Xms", "-Xmx")) and arg[:4] not in heap:
                heap[arg[:4]] = memory(arg[4:])
                continue
        raise ValueError(f"Argumento JVM fora da lista permitida: {arg!r}")
    if heap.get("-Xms", 0) > heap.get("-Xmx", float("inf")):
        raise ValueError("RAM mínima maior que a máxima.")
    return args


def executable(value, kind):
    if (not isinstance(value, str) or not value or len(value) > 4096
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ValueError(f"Executável {kind} inválido.")
    if WINDOWS:
        return windows_executable(value, kind)
    requested = Path(value).expanduser()
    if requested.is_absolute():
        found = requested
    elif value in EXECUTABLE_NAMES[kind]:
        local = Path.home() / "playit/playit"
        candidate = str(local) if value == "playit" and local.exists() else shutil.which(value)
        found = Path(candidate) if candidate else None
    else:
        found = None
    if found is None or not found.is_absolute() or found.name not in EXECUTABLE_NAMES[kind]:
        raise ValueError(f"Selecione o executável {kind} pelo nome ou pelo caminho absoluto.")
    target = found.resolve(strict=True)
    gentoo_java = kind == "java" and found == Path("/usr/bin/java") and target == Path(
        "/usr/libexec/eselect-java/run-java-tool.bash")
    if target.name not in EXECUTABLE_NAMES[kind] and not gentoo_java:
        raise ValueError(f"O link deve apontar para o executável {kind}.")
    owners = {os.stat("/").st_uid, os.getuid()}
    metadata = target.stat()
    if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid not in owners
            or metadata.st_mode & 0o6022 or not os.access(target, os.X_OK)):
        raise ValueError(f"Arquivo executável {kind} inválido ou com permissões inseguras.")
    selected_parent = found.parent.resolve()
    for parent in {*target.parents, selected_parent, *selected_parent.parents}:
        metadata = parent.stat()
        writable = metadata.st_mode & 0o022
        if metadata.st_uid not in owners or (writable and not metadata.st_mode & stat.S_ISVTX):
            raise ValueError(f"Diretório do executável {kind} com permissões inseguras.")
    with target.open("rb") as stream:
        header = stream.read(4)
    if header != b"\x7fELF" and not header.startswith(b"#!"):
        raise ValueError(f"Formato do executável {kind} inválido.")
    # O wrapper Java do Gentoo usa argv[0] para selecionar a ferramenta.
    return str(found if gentoo_java else target)



def windows_executable(value, kind):
    import winreg

    allowed = {"java": {"java"}, "playit": {"playitd"}, "playit-cli": {"playit-cli"}}
    requested = Path(value)
    if requested.is_absolute():
        candidates = [requested]
    elif value.lower() in {*EXECUTABLE_NAMES[kind], *(name + ".exe" for name in EXECUTABLE_NAMES[kind])}:
        if kind == "java":
            candidates = [PORTABLE / "runtime/java/bin/java.exe"]
            if home := os.environ.get("JAVA_HOME"):
                candidates.append(Path(home) / "bin/java.exe")
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                for location in (r"SOFTWARE\JavaSoft\JDK", r"SOFTWARE\JavaSoft\Java Runtime Environment"):
                    try:
                        with winreg.OpenKey(hive, location) as key:
                            version = winreg.QueryValueEx(key, "CurrentVersion")[0]
                        with winreg.OpenKey(hive, location + "\\" + version) as key:
                            candidates.append(Path(winreg.QueryValueEx(key, "JavaHome")[0]) / "bin/java.exe")
                    except OSError:
                        pass
            if installed := shutil.which("java.exe"):
                candidates.append(Path(installed))
        else:
            candidates = [PORTABLE / "playit" / (next(iter(allowed[kind])) + ".exe")]
    elif requested.parts and not requested.anchor and ".." not in requested.parts:
        local = (PORTABLE / requested).resolve()
        candidates = [local] if local.is_relative_to(PORTABLE) else []
    else:
        candidates = []
    for path in candidates:
        if (not path.is_absolute() or path.suffix.lower() != ".exe" or path.stem.lower() not in allowed[kind]
                or not path.is_file() or (linked(path) and kind != "java")):
            continue
        resolved = path.resolve(strict=True)
        if resolved.name.lower() != path.name.lower():
            continue
        with resolved.open("rb") as stream:
            if stream.read(2) == b"MZ":
                return str(resolved)
    names = ", ".join(sorted(name + ".exe" for name in allowed[kind]))
    raise ValueError(f"Selecione um executável Windows válido para {kind} ({names}).")
