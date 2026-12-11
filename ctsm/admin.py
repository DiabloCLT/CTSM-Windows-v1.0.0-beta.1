"""Comandos validados e parâmetros de perfil."""
import re
import shlex
from pathlib import Path

from .core import stored_path, atomic, child, copy_backup, edit_properties, lock, offline, profile, settings
from .platform_io import WINDOWS
from .launch_validation import executable, jvm_arguments, memory

FIELDS = {
    "motd": ("Nome e descrição (MOTD)", "Servidor Minecraft"),
    "max-players": ("Máximo de jogadores", "20"),
    "difficulty": ("Dificuldade", "normal"),
    "gamemode": ("Modo de jogo", "survival"),
    "hardcore": ("Hardcore", "false"),
    "pvp": ("PvP", "true"),
    "online-mode": ("Autenticação on-line", "true"),
    "white-list": ("Lista de permissões", "false"),
    "view-distance": ("Distância de visão", "10"),
    "simulation-distance": ("Distância de simulação", "10"),
    "server-port": ("Porta do servidor", "25565"),
    "level-seed": ("Seed", ""),
    "level-name": ("Nome do mundo", "world"),
}
PANEL = {
    "java": "Executável Java", "minimum": "RAM mínima JVM", "maximum": "RAM máxima JVM",
    "jvm": "Argumentos adicionais JVM", "restart": "Reiniciar após falha",
    "interval": "Intervalo de métricas (s)", "backup_hours": "Backup automático (h, 0 desativa)",
    "log_mib": "Tamanho por segmento de log (MiB)", "log_segments": "Segmentos anteriores por log",
    "retention": "Quantidade de backups automáticos",
    "snapshot_retention": "Retenção de novos snapshots (dias, 0 preserva todos)",
    "playit": "Executável Playit",
    "playit_auto": "Iniciar Playit junto com o Minecraft",
    "playit_scope": "Sessão do Playit",
    "address": "Endereço público Playit (opcional)",
}
MODES = ("survival", "creative", "adventure", "spectator")
DIFFICULTIES = ("peaceful", "easy", "normal", "hard")
CONFIRM_ACTIONS = {"kick", "ban", "pardon", "op", "deop", "whitelist add", "whitelist remove"}
UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
NAME = re.compile(r"[A-Za-z0-9_]{1,16}")


def player_command(action: str, player: str, argument: str = "") -> str:
    if (not isinstance(action, str) or not isinstance(player, str) or not NAME.fullmatch(player)
            or not isinstance(argument, str) or len(argument) > 500
            or any(ord(c) < 32 or 127 <= ord(c) < 160 for c in argument)):
        raise ValueError("Nome de jogador ou argumento inválido.")
    if action in CONFIRM_ACTIONS and not argument:
        return f"{action} {player}"
    if action == "tp" and (NAME.fullmatch(argument) or re.fullmatch(r"-?\d+(?:\.\d+)? -?\d+(?:\.\d+)? -?\d+(?:\.\d+)?", argument)):
        return f"tp {player} {argument}"
    if action == "gamemode" and argument in MODES:
        return f"gamemode {argument} {player}"
    if action == "tell" and argument.strip():
        return f"tell {player} {argument}"
    raise ValueError("Preencha o argumento da ação selecionada.")


def save_settings(root: Path, values: dict, config: dict, server_changes: bool, icon: bytes | None, edited: dict | None = None):
    import json
    from .storage import world
    from .profiles import check_port, registry_lock
    from .operations import schedules
    def bounded(key, low, high, source):
        raw = source[key]
        if type(raw) is not int and (not isinstance(raw, str) or not re.fullmatch(r"[0-9]{1,6}", raw)):
            raise ValueError(f"Use um número inteiro para {key}.")
        value = int(raw)
        if not low <= value <= high:
            raise ValueError(f"Valor fora do intervalo {low}–{high}: {key}")
        return value

    minimum, maximum = config.pop("minimum"), config.pop("maximum")
    if memory(minimum) > memory(maximum):
        raise ValueError("RAM mínima maior que a máxima.")
    extra = jvm_arguments(shlex.split(config["jvm"]), allow_memory=False)
    config["jvm"] = jvm_arguments([*extra, "-Xms" + minimum, "-Xmx" + maximum])
    previous = settings(root)
    for key in ("java", "playit"):
        if key in config and config[key] != previous[key]:
            resolved = executable(config[key], key)
            if WINDOWS and Path(config[key]).is_absolute():
                config[key] = stored_path(Path(resolved))
    for key in ("restart", "playit_auto"):
        if key in config and config[key] not in ("true", "false"):
            raise ValueError("Selecione Sim ou Não para " + key)
    config["restart"] = config["restart"] == "true"
    if "playit_auto" in config:
        config["playit_auto"] = config["playit_auto"] == "true"
    config.setdefault("playit_scope", previous["playit_scope"])
    if config["playit_scope"] not in ("shared", "isolated"):
        raise ValueError("Selecione uma sessão Playit válida.")
    for key in ("snapshot_retention", "log_mib", "log_segments"):
        config.setdefault(key, previous[key])
    for key, low, high in (("interval", 1, 60), ("backup_hours", 0, 720), ("retention", 1, 365), ("snapshot_retention", 0, 365), ("log_mib", 1, 128), ("log_segments", 1, 12)):
        config[key] = bounded(key, low, high, config)
    with lock(root, "schedules.lock"), lock(root, "settings.lock"):
        if config["backup_hours"] and any(row["kind"] == "backup" for row in schedules(root)):
            raise ValueError("Cancele a tarefa de backup antes de habilitar o intervalo legado.")
        if server_changes or icon:
            bounded("server-port", 1, 65535, values)
            bounded("max-players", 1, 100000, values)
            bounded("view-distance", 2, 32, values)
            bounded("simulation-distance", 2, 32, values)
            world(root, values["level-name"])
            for key in ("hardcore", "pvp", "online-mode", "white-list"):
                if (edited is None or key in edited) and key in values and values[key] not in ("true", "false"):
                    raise ValueError(f"Selecione Sim ou Não para {key}.")
            if values["gamemode"] not in MODES or values["difficulty"] not in DIFFICULTIES:
                raise ValueError("Modo de jogo ou dificuldade inválidos.")
            with registry_lock(), offline(root):
                if server_changes and (edited is None or "server-port" in edited):
                    check_port(root, int(values["server-port"]))
                for name in ("server.properties", "server-icon.png"):
                    path = child(root, name)
                    if path.exists() and (name == "server.properties" and server_changes or name == "server-icon.png" and icon):
                        copy_backup(root, path)
                if server_changes:
                    edit_properties(child(root, "server.properties"), edited if edited is not None else values)
                if icon:
                    atomic(child(root, "server-icon.png"), icon)
        atomic(profile(root) / "settings.json", (json.dumps(config, indent=2) + "\n").encode())
