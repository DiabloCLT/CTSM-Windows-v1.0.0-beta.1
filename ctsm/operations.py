"""Preferências, histórico e agenda do supervisor."""
import json
import logging
import sqlite3
import time
import uuid

from .core import atomic, db, lock, profile, read_json, settings

LOG = logging.getLogger(__name__)
EVENTS = {
    "start_request": ("info", "Inicialização solicitada."),
    "stop_request": ("info", "Parada solicitada."),
    "restart_request": ("info", "Reinicialização solicitada."),
    "online": ("info", "Minecraft aceitando conexões."),
    "offline": ("info", "Minecraft encerrado."),
    "crash": ("error", "Minecraft encerrou inesperadamente."),
    "reconnect": ("info", "Conexão com o supervisor restabelecida."),
    "agent_down": ("warning", "Playit desconectado."),
    "backup_request": ("info", "Backup solicitado."),
    "backup_done": ("info", "Backup concluído."),
    "backup_deferred": ("warning", "Backup automático adiado."),
    "backup_error": ("error", "Falha no backup."),
    "resources": ("warning", "Consumo elevado de CPU ou memória."),
    "critical": ("error", "Problema crítico detectado no console. Consulte o diagnóstico."),
    "admin_attempt": ("info", "Ação administrativa solicitada."),
    "admin": ("info", "Comando administrativo enviado."),
    "admin_error": ("error", "Comando administrativo recusado."),
    "schedule_interrupted": ("error", "Tarefa interrompida com resultado desconhecido. Confira antes de repetir."),
    "schedule_run": ("info", "Tarefa agendada despachada."),
    "schedule_skip": ("warning", "Tarefa agendada adiada para o próximo horário."),
    "schedule_error": ("error", "Falha na tarefa agendada."),
    "schedule_reminder": ("info", "Uma tarefa agendada se aproxima."),
    "schedule_warning": ("warning", "Reinicialização programada se o servidor estiver vazio."),
    "schedule_edit": ("info", "Agendamento alterado."),
    "operation_error": ("error", "Falha em operação do supervisor."),
}
NOTICES = ("online", "offline", "crash", "reconnect", "agent_down", "backup_done",
           "backup_deferred", "backup_error", "resources", "critical", "schedule_warning", "schedule_reminder")
DEFAULTS = {"notifications": list(NOTICES), "delivery": "native", "history_limit": 500,
            "pause_schedules": False, "reduce_motion": False, "minimize_on_launch": False}
TASKS = ("backup", "restart", "maintenance", "cleanup")


def preferences(root):
    return {**DEFAULTS, **read_json(profile(root) / "preferences.json", {})}


def save_preferences(root, values):
    if not isinstance(values, dict) or values.keys() != DEFAULTS.keys():
        raise ValueError("Preferências inválidas.")
    notices = values["notifications"]
    if (not isinstance(notices, list) or len(notices) > len(NOTICES)
            or any(key not in NOTICES for key in notices)
            or len(set(notices)) != len(notices)):
        raise ValueError("Notificações inválidas.")
    if values["delivery"] not in ("native", "interface"):
        raise ValueError("Destino de notificações inválido.")
    if type(values["history_limit"]) is not int or not 25 <= values["history_limit"] <= 5000:
        raise ValueError("Use entre 25 e 5.000 registros.")
    if any(type(values[key]) is not bool for key in ("pause_schedules", "reduce_motion", "minimize_on_launch")):
        raise ValueError("Preferência booleana inválida.")
    with lock(root, "preferences.lock"):
        atomic(profile(root) / "preferences.json", json.dumps(values).encode())
        with db(root) as conn:
            activity_table(conn)
            trim(conn, values["history_limit"])


def activity_table(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS activity (
        id INTEGER PRIMARY KEY AUTOINCREMENT, time REAL NOT NULL, code TEXT NOT NULL,
        source TEXT NOT NULL, detail TEXT NOT NULL)""")


def trim(conn, limit):
    conn.execute("DELETE FROM activity WHERE id <= (SELECT id FROM activity ORDER BY id DESC LIMIT 1 OFFSET ?)",
                 (limit,))


def record(root, code, source="automatic", detail="", cooldown=0):
    with db(root) as conn:
        activity_table(conn)
        conn.execute("BEGIN IMMEDIATE")
        now = time.time()
        if cooldown and conn.execute(
            "SELECT 1 FROM activity WHERE code=? AND detail=? AND time BETWEEN ? AND ? LIMIT 1",
            (code, detail, now - cooldown, now + cooldown),
        ).fetchone():
            return False
        conn.execute("INSERT INTO activity(time,code,source,detail) VALUES(?,?,?,?)",
                     (now, code, source, detail))
        trim(conn, preferences(root)["history_limit"])
    return True


def audit(root, code, source="automatic", detail="", cooldown=0):
    try:
        return record(root, code, source, detail, cooldown)
    except (OSError, ValueError, sqlite3.Error):
        LOG.exception("Falha ao gravar histórico administrativo")
        return False


def activity(root, after=None):
    with db(root) as conn:
        activity_table(conn)
        if after is not None:
            return conn.execute("SELECT id,time,code,source,detail FROM activity WHERE id>? ORDER BY id LIMIT 100",
                                (after,)).fetchall()
        return conn.execute("SELECT id,time,code,source,detail FROM activity ORDER BY id DESC LIMIT 200").fetchall()


def schedules(root):
    return read_json(profile(root) / "schedules.json", [])


def legacy_due(root, hours):
    value = read_json(profile(root) / "legacy-backup.json", {})
    return value.get("next") if isinstance(value, dict) and value.get("hours") == hours else None


def set_legacy_due(root, hours, when, pending=None):
    data = {"hours": hours, "next": when}
    if pending is not None:
        data["pending"] = pending
    atomic(profile(root) / "legacy-backup.json", json.dumps(data).encode())


def clear_legacy_pending(root, recovering=False):
    state = read_json(profile(root) / "legacy-backup.json", {})
    if not isinstance(state, dict) or "pending" not in state:
        return
    if recovering:
        record(root, "schedule_interrupted", detail=f"backup legado · UTC {int(state['pending'])}", cooldown=86400)
    set_legacy_due(root, state["hours"], state["next"])


def schedule_status(root):
    hours = settings(root)["backup_hours"]
    return {"tasks": schedules(root), "legacy": {"hours": hours, "next": legacy_due(root, hours)} if hours else None}


def write_schedules(root, rows):
    atomic(profile(root) / "schedules.json", json.dumps(rows).encode())


def edit_schedule(root, data):
    with lock(root, "schedules.lock"):
        rows = schedules(root)
        operation = data["operation"]
        if operation == "create":
            kind, hours, warning = data["kind"], data["hours"], data["warning"]
            first = data["first"]
            now = time.time()
            if (kind not in TASKS or type(hours) is not int or not 1 <= hours <= 720
                    or type(warning) is not int or not 0 <= warning <= 30
                    or type(first) is not int or not now + warning * 60 + 5 <= first <= now + 366 * 86400
                    or len(rows) >= 32):
                raise ValueError("Tarefa, intervalo ou primeira execução inválida.")
            if kind == "cleanup" and data.get("authorized") is not True:
                raise ValueError("Confirme a limpeza de temporários gerenciados.")
            if kind == "restart" and (data.get("authorized") is not True or warning < 1):
                raise ValueError("Autorize a reinicialização e configure um aviso de pelo menos um minuto.")
            if kind == "backup" and settings(root)["backup_hours"]:
                raise ValueError("Desative o intervalo de backup legado antes de criar esta tarefa.")
            if any(row["kind"] == kind for row in rows):
                raise ValueError("Já existe uma tarefa desse tipo neste perfil.")
            rows.append({"id": uuid.uuid4().hex, "kind": kind, "hours": hours, "warning": warning,
                         "next": first, "warned": False, "paused": False})
        else:
            row = next((row for row in rows if row["id"] == data["id"]), None)
            if row is None or operation not in ("pause", "resume", "cancel"):
                raise ValueError("Agendamento inválido.")
            if row.get("pending") is not None:
                raise RuntimeError("A ocorrência já foi despachada. Aguarde a conclusão ou recuperação.")
            if operation == "cancel":
                rows.remove(row)
            else:
                row["paused"] = operation == "pause"
                row["warned"] = False
                if not row["paused"] and row["next"] <= time.time() + row["warning"] * 60:
                    row["next"] = int(time.time()) + row["hours"] * 3600
        write_schedules(root, rows)
    audit(root, "schedule_edit", "manual", operation)
    return rows


def claim_schedule(root, now):
    """Advance the recurring slot durably before dispatch. A claim is never replayed."""
    if not (profile(root) / "schedules.json").is_file():
        return None
    with lock(root, "schedules.lock"):
        if preferences(root)["pause_schedules"]:
            return None
        rows = schedules(root)
        for row in rows:
            if row["paused"] or row.get("pending") is not None:
                continue
            due = row["next"]
            if now >= due:
                period = row["hours"] * 3600
                row["next"] += (int(now - due) // period + 1) * period
                row["pending"] = due
                claim = ("run", {**row, "next": due})
                row["warned"] = False
            elif row["warning"] and not row["warned"] and now >= due - row["warning"] * 60:
                row["warned"] = True
                claim = ("warn", dict(row))
            else:
                continue
            write_schedules(root, rows)
            return claim
    return None


def finish_schedule(root, occurrence=None):
    """Report uncertain outcomes without replaying a claimed occurrence."""
    if not (profile(root) / "schedules.json").is_file():
        return
    with lock(root, "schedules.lock"):
        rows = schedules(root)
        dirty = False
        for row in rows:
            due = row.get("pending")
            if due is None:
                continue
            if occurrence is not None and occurrence != (row["id"], due):
                continue
            if occurrence is None:
                detail = f"{row['kind']} · {row['id']} · UTC {int(due)}"
                record(root, "schedule_interrupted", detail=detail, cooldown=86400)
            row.pop("pending")
            dirty = True
        if dirty:
            write_schedules(root, rows)
