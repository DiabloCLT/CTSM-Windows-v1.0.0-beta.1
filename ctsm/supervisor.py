"""Supervisor Linux independente da interface, com IPC privado por usuário."""
import collections
import errno
import json
import logging
import math
import os
import re
import signal
import socket
import socketserver
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time

import psutil
from pathlib import Path
from contextlib import contextmanager

from . import admin, operations, profiles
from .launch_validation import executable, jvm_arguments
from .core import LOG, atomic, child, db, external, lock, profile, read_json, settings, tail, private_dir
from .diagnostics import Diagnostics
from .java_process import JavaProcess
from .logfiles import follow
from .platform_io import BACKGROUND, PORTABLE, WINDOWS, lock_file, worker as worker_args

if WINDOWS:
    from .windows_pipe import address, exchange, playit_connection, serve

READY = re.compile(r'^Done \([\d.]+s\)!')
PLAYER = re.compile(r'^([A-Za-z0-9_]{1,16}) (joined|left) the game$')
LIST = re.compile(r'^(?:System chat:\s*)?There are (\d+) of a max of \d+ players online:\s*(.*)$')
TPS = re.compile(r'^\s*(\*?\d+(?:\.\d+)?),\s*\*?\d+(?:\.\d+)?,')
MSPT = re.compile(r'(?:^|\s)([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+)\s*;', re.I)
PING = re.compile(r"^Player ([A-Za-z0-9_]{1,16}) has ([\d.]+) ms ping\.$")
DIMENSION = re.compile(r'^([A-Za-z0-9_]{1,16}) has the following entity data: "([a-z0-9_.-]+:[a-z0-9_./-]+)"$')
SAVE_OFF = "Automatic saving is now disabled"
SAVE_ON = "Automatic saving is now enabled"
ALREADY_OFF = "Saving is already turned off"
ALREADY_ON = "Saving is already turned on"
FLUSHED = "Saved the game"
SAVE_REPLIES = {SAVE_OFF, SAVE_ON, ALREADY_OFF, ALREADY_ON, FLUSHED}

CHUNKY = re.compile(r'\[Chunky\].*?(?:Task running|Task finished).*', re.I)


def endpoint(root: Path) -> str:
    if WINDOWS:
        return address(profile(root), "supervisor")
    # Linux abstract namespace avoids the Unix path length limit. The server validates peer UID.
    return "\0ctsm-" + str(os.getuid()) + "-" + profile(root).name


class Frames:
    def __init__(self, stream, socket, limit):
        self.stream = stream
        self.socket = socket
        self.limit = limit
        self.pending = bytearray()

    def read(self, deadline):
        while b"\n" not in self.pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Tempo limite aguardando resposta IPC.")
            self.socket.settimeout(remaining)
            size = min(65536, self.limit - len(self.pending))
            if not size:
                raise ValueError("Mensagem IPC excede o limite.")
            raw = self.stream.read1(size)
            if not raw:
                raise ConnectionResetError("Conexão IPC interrompida.")
            self.pending.extend(raw)
        frame, _, remainder = self.pending.partition(b"\n")
        self.pending = remainder
        return json.loads(frame)


def console_message(line):
    return re.sub(r"\x1b\[[0-9;]*m|§.", "", line.split("]: ", 1)[-1]).removeprefix("[⚡] ")


def request(root: Path, action: str, **data):
    if WINDOWS:
        response = exchange(endpoint(root), {"action": action, **data},
                            timeout=10 if action in {"start", "restart"} else 3)
    else:
        deadline = time.monotonic() + 3
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(3)
            client.connect(endpoint(root))
            _, uid, _ = struct.unpack("3i", client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != os.getuid():
                raise PermissionError("Usuário do supervisor inválido.")
            client.sendall(json.dumps({"action": action, **data}).encode() + b"\n")
            with client.makefile("rb") as stream:
                response = Frames(stream, client, 4_000_000).read(deadline)
    if "error" in response:
        raise RuntimeError(response["error"])
    return response["result"]


def ensure(root: Path) -> None:
    try:
        request(root, "ping")
        return
    except (ConnectionRefusedError, FileNotFoundError):
        pass
    with lock(root, "ensure.lock"):
        try:
            request(root, "ping")
            return
        except (ConnectionRefusedError, FileNotFoundError):
            pass
        worker = subprocess.Popen(worker_args("ctsm.supervisor", root), **BACKGROUND, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        threading.Thread(target=worker.wait, daemon=True).start()
        for _ in range(50 if WINDOWS else 30):
            time.sleep(.06)
            try:
                request(root, "ping")
                return
            except (ConnectionRefusedError, FileNotFoundError):
                continue
        raise RuntimeError("O supervisor não respondeu. Consulte events-live.log.")


@contextmanager
def available(gate):
    if not gate.acquire(blocking=False):
        raise RuntimeError("Outra operação está em andamento.")
    try:
        yield
    finally:
        gate.release()


class Manager:
    def __init__(self, root: Path):
        self.root = root
        self.folder = profile(root)
        self.mutex = threading.RLock()
        self.transition = threading.RLock()
        self.agent_gate = threading.Lock()
        self.save_reply = threading.Condition(self.mutex)
        self.save_messages = collections.deque(maxlen=32)
        self.stop_marker = self.folder / "stop-requested.json"
        self.save_marker = self.folder / "save-on-pending.json"
        self.backup_retry_at = 0
        self.save_retry_at = 0
        self.java = None
        self.agent = None
        self.playit_isolated = settings(root)["playit_scope"] == "isolated"
        self.state = "offline"
        self.lines = collections.deque(maxlen=3000)
        self.events = collections.deque(maxlen=20)
        self.sequence = 0
        self.players = set()
        self.player_metrics = {}
        self.started = None
        self.ready = False
        self.spark_section = None
        self.tps = self.mspt = self.chunky = None
        self.tps_at = self.mspt_at = 0
        self.restart = False
        self.halt = False
        self.retry_at = 0.0
        self.retries = 0
        self.last_poll = 0.0
        self.last_backup = time.time()
        self.scheduled_warning = None
        self.list_reply = None
        self.player_arrivals = 0
        self.critical = Diagnostics()
        self.next_critical_audit = 0
        self.backup_pending = False
        self.backup_issue = None
        self.playit_lines = collections.deque(maxlen=300)
        self.external_pid = self.external_started = None
        self.external_file = None
        self.external_offset = 0
        self.stream = f"ctsm-{time.time_ns()}"
        self.agent_attach_retry_at = 0
        self.external_check = 0
        self.agent_status = "Parado"
        self.agent_error = ""
        self.agent_addresses = []
        self.agent_stopping = False
        self.agent_started = 0.0
        self.agent_log_signature = None
        self.agent_logs = self.folder / "playit-live.log"
        self.agent_attach = None
        self.version = self.loader = None
        self.schedule_reconciliation = True
        self.reconcile_schedules()
        self.identify()
        self.read_external()

        if not self.recover():
            with db(root) as conn:
                conn.execute("UPDATE sessions SET exited=entered WHERE exited IS NULL")

    def log(self, message: str):
        with self.mutex:
            self.sequence += 1
            self.lines.append((self.sequence, message[:4000]))

    def event(self, message: str):
        with self.mutex:
            self.events.appendleft(time.strftime("%H:%M:%S") + "  " + message[:4000])
        LOG.info("evento=%r", message)

    def identify(self):
        cached = sorted((self.root / ".fabric/server").glob("fabric-loader-server-*-minecraft-*.jar"))
        if len(cached) == 1:
            self.loader = "Fabric"
            self.version = cached[0].stem.split("-minecraft-", 1)[1]
        for line in reversed(tail(self.root / "logs/latest.log")):
            match = re.search(r"Starting minecraft server version (\S+)", line)
            if match:
                self.version = self.version or match[1]
                break

    def read_external(self):
        path = self.root / "logs/latest.log"
        try:
            stat = path.stat()
            ident = stat.st_dev, stat.st_ino
            with path.open("rb") as output:
                if ident != self.external_file or stat.st_size < self.external_offset:
                    self.external_file = ident
                    self.external_offset = max(0, stat.st_size - 36_000)
                    output.seek(self.external_offset)
                    if self.external_offset:
                        output.readline()
                        self.external_offset = output.tell()
                output.seek(self.external_offset)
                for _ in range(300):
                    line = output.readline(65536)
                    if not line or not line.endswith(b"\n") and len(line) < 65536:
                        break
                    self.external_offset = output.tell()
                    self.log(line.decode(errors="replace").rstrip())
        except FileNotFoundError:
            pass

    def snapshot(self, since: int, stream=None):
        if stream is not None and stream != self.stream:
            since = 0
        process = self.java
        alive = process is not None and process.live_process() is not None
        with self.mutex:
            ending = process is not None and self.java is process and not alive
            return self.snapshot_state(since, ending)

    def snapshot_state(self, since, ending):
        now = time.monotonic()
        ext = self.external_pid if self.java is None else None
        started = self.started if self.java and not ending else self.external_started if ext else None
        uptime = max(0, int(time.time() - started)) if started is not None else None
        rows = [(seq, line) for seq, line in self.lines if seq > since][:300]
        return {
            "state": "externo" if ext else "desligando" if ending else self.state,
            "pid": self.java.pid if self.java and not ending else ext,
            "process_started": started,
            "managed": self.java is not None, "player_admin": True, "lines": rows, "events": list(self.events),
            "player_metrics": {name: {key: val for key, (val, stamp) in metrics.items() if now - stamp < 60}
                               for name, metrics in self.player_metrics.items() if name in self.players},
            "players": sorted(self.players) if self.ready and self.java and not ending else None,
            "uptime": uptime, "stream": self.stream, "version": self.version, "loader": self.loader,
            "tps": self.tps if self.ready and not ending and now - self.tps_at <= 75 else None,
            "mspt": self.mspt if self.ready and not ending and now - self.mspt_at <= 75 else None,
            "chunky": self.chunky, "backup": self.backup_pending,
            "backup_issue": self.backup_issue,
            "agent": self.agent_status, "playit_error": self.agent_error,
            "playit_addresses": self.agent_addresses,
            "playit_logs": list(self.playit_lines)[-80:],
        }

    def start(self, automatic=False):
        if self.java or self.recover():
            raise RuntimeError("O servidor já está em execução.")
        if self.backup_pending:
            raise RuntimeError("Aguarde o backup em execução.")
        if not automatic:
            self.retries = 0
        config = settings(self.root)
        java = executable(config["java"], "java")
        args = jvm_arguments(config["jvm"])
        jar = child(self.root, "server.jar")
        if not jar.is_file():
            raise RuntimeError("Executável Java ou server.jar não encontrado.")
        with profiles.registry_lock(), lock(self.root, "operation.lock") as operation:
            port = profiles.port(self.root)
            profiles.reserve_port(self.root, port)
            if external(self.root):
                raise RuntimeError("Já existe um processo Java externo para este servidor.")
            command = [java, *args, "-jar", jar.name, "nogui"]
            if WINDOWS:
                process = JavaProcess.launch(self.root, self.folder, command, None, None)
            else:
                with lock(self.root, "java.lock") as handle:
                    process = JavaProcess.launch(self.root, self.folder, command,
                                                 handle.fileno(), operation.fileno())
        with self.mutex:
            self.attach_java(process)
        if config["playit_auto"]:
            threading.Thread(target=self.start_agent_with_java, daemon=True).start()
        return process.pid

    def start_agent_with_java(self):
        if not self.agent_gate.acquire(timeout=2):
            self.event("O Playit estava ocupado durante a inicialização do Java.")
            return
        try:
            self.start_agent()
        except (OSError, RuntimeError):
            pass  # O erro do Playit aparece no snapshot sem interromper o Java.
        finally:
            self.agent_gate.release()

    def recover(self):
        process = JavaProcess.recover(self.folder)
        if process:
            with self.mutex:
                if self.java is None:
                    self.attach_java(process, recovered=True)
        return process is not None

    def attach_java(self, process, recovered=False):
        self.java = process
        self.external_pid = None
        self.retry_at = 0
        self.halt = read_json(self.stop_marker, None) == [process.pid, process.created]
        self.ready = False
        self.save_messages.clear()
        self.critical.problems.clear()
        self.players.clear()
        self.player_metrics.clear()
        self.tps = self.mspt = self.chunky = None
        self.tps_at = self.mspt_at = 0
        self.last_poll = 0
        self.spark_section = None
        self.started = process.created
        self.state = "desligando" if self.halt else "iniciando"
        action = "recuperado" if recovered else "iniciado"
        self.event(f"Java {action} (PID {process.pid}).")
        threading.Thread(target=self.read_java, args=(process, recovered), daemon=True).start()

    def command(self, command: str, internal=False):
        if self.backup_pending and not internal:
            raise RuntimeError("Backup em andamento.")
        if not self.java or self.java.poll() is not None:
            raise RuntimeError("O console requer um servidor iniciado pelo painel.")
        if not command.strip() or any(c in command for c in "\n\r\0") or len(command.encode()) > 2048:
            raise ValueError("Comando inválido.")
        stopping = command.strip().lower() == "stop"
        if stopping:
            atomic(self.stop_marker, json.dumps([self.java.pid, self.java.created]).encode())
        try:
            self.java.command(command)
        except OSError as exc:
            if stopping:
                self.stop_marker.unlink(missing_ok=True)
            if isinstance(exc, BlockingIOError):
                raise RuntimeError("O console do Java está ocupado. Tente novamente.") from exc
            raise
        if stopping:
            self.halt = True
            self.state = "desligando"

    def stop(self, restart=False, for_backup=False):
        if self.backup_pending and not for_backup:
            raise RuntimeError("Aguarde o backup em execução.")
        if not self.java and not self.recover():
            self.retry_at = 0
            if restart:
                return self.start()
            if external(self.root):
                raise RuntimeError("Use o console original para desligar o servidor externo.")
            return
        with self.mutex:
            self.command("stop", internal=for_backup)
            self.halt = True
            self.restart = restart
            self.state = "desligando"

    def read_java(self, process, recovered):
        try:
            for raw, replay in follow(process.log, process, recovered):
                line = raw.decode(errors="replace").rstrip()
                with self.mutex:
                    self.log(line)
                    record = self.parse(line, replay=replay, defer_history=True)
                if not replay and ("/ERROR]:" in line or "/WARN]:" in line):
                    previous = set(self.critical.problems)
                    self.critical.observe(line)
                    if self.critical.problems.keys() - previous and time.monotonic() >= self.next_critical_audit:
                        self.next_critical_audit = time.monotonic() + 120
                        operations.audit(self.root, "critical", cooldown=120)
                if record:
                    self.record_session(*record)
        except Exception:
            LOG.exception("evento=falha_leitura_java")
            with self.mutex:
                self.event("Falha ao acompanhar o console Java.")
        code = process.wait()
        if process.worker:
            try:
                process.worker.wait(timeout=1)
            except subprocess.TimeoutExpired:
                threading.Thread(target=process.worker.wait, daemon=True).start()
        try:
            restart_on_failure = settings(self.root)["restart"] is True
        except (OSError, ValueError):
            restart_on_failure = False
        exited = time.time()
        with self.mutex:
            if self.java is not process:
                return
            requested = self.halt
            self.java = None
            self.external_check = 0
            self.ready = False
            self.players.clear()
            self.player_metrics.clear()
            self.tps = self.mspt = self.chunky = None
            self.save_reply.notify_all()
            self.state = "offline" if requested and code == 0 else "erro"
            operations.audit(self.root, "offline" if requested and code == 0 else "crash")
            self.event(f"Java {'desligado' if requested and code == 0 else 'encerrou inesperadamente'} (código {code}).")
            if self.restart and requested and code == 0:
                self.retry_at = time.monotonic() + 1
            elif not requested and restart_on_failure and self.retries < 3 and not self.backup_pending:
                self.retries += 1
                self.retry_at = time.monotonic() + 10 * self.retries
            self.restart = False
        try:
            with db(self.root) as conn:
                conn.execute("UPDATE sessions SET exited=? WHERE exited IS NULL AND entered<=?", (exited, exited))
        except sqlite3.Error:
            LOG.exception("evento=falha_historico")

    def record_session(self, name, action):
        try:
            with db(self.root) as conn:
                if action == "joined":
                    conn.execute("INSERT INTO sessions(player,entered) VALUES (?,?)", (name, time.time()))
                else:
                    conn.execute("UPDATE sessions SET exited=? WHERE player=? AND exited IS NULL",
                                 (time.time(), name))
        except sqlite3.Error:
            LOG.exception("evento=falha_historico")

    def parse(self, line: str, replay=False, defer_history=False):
        record = None
        if match := re.search(r"Starting minecraft server version (\S+)", line):
            self.version = match[1]
        if "with Fabric Loader" in line:
            self.loader = "Fabric"
        message = console_message(line)
        if READY.match(message) and self.state == "iniciando":
            self.ready = True
            self.state = "online"
            self.event("Servidor aceitando conexões.")
            if not replay:
                operations.audit(self.root, "online")
        if message == "Stopping server" and not replay:
            self.halt = True
            self.state = "desligando"
        if not replay and message in SAVE_REPLIES and "[Server thread/INFO]" in line:
            with self.save_reply:
                self.save_messages.append((self.sequence, message))
                self.save_reply.notify_all()
        player = PLAYER.match(message)
        if player:
            name, action = player.groups()
            if not replay and (action == "left" or name not in self.players):
                record = name, action
            if action == "joined":
                self.players.add(name)
                if not replay:
                    with self.save_reply:
                        self.player_arrivals += 1
                        self.save_reply.notify_all()
            else:
                self.players.discard(name)
                self.player_metrics.pop(name, None)
            if not replay:
                self.event(f"{name} {'entrou' if action == 'joined' else 'saiu'}.")
        if match := LIST.match(message):
            if not replay and "[Server thread/INFO]:" in line:
                with self.save_reply:
                    self.list_reply = (self.sequence, int(match[1]))
                    self.save_reply.notify_all()
            if self.state == "iniciando" and not replay:
                self.ready = True
                self.state = "online"
                operations.audit(self.root, "online")
            self.players = {p.strip() for p in match[2].split(",") if p.strip()}
        if (match := PING.match(message)) and match[1] in self.players:
            self.player_metrics.setdefault(match[1], {})["ping"] = (match[2], time.monotonic())
        if (match := DIMENSION.match(message)) and match[1] in self.players:
            self.player_metrics.setdefault(match[1], {})["dimension"] = (match[2], time.monotonic())
        if replay:
            self.spark_section = None
        elif message.startswith("TPS from last "):
            self.spark_section = "tps"
        elif message.startswith("Tick durations ("):
            self.spark_section = "mspt"
        elif self.spark_section:
            if self.spark_section == "tps" and (match := TPS.match(message)):
                value = float(match[1].lstrip("*"))
                if math.isfinite(value):
                    self.tps = value
                    self.tps_at = time.monotonic()
            if self.spark_section == "mspt" and (match := MSPT.search(message)):
                value = float(match[2])
                if math.isfinite(value):
                    self.mspt = value
                    self.mspt_at = time.monotonic()
            self.spark_section = None
        if match := CHUNKY.search(line):
            self.chunky = match[0]
        elif "[Chunky]" in line and any(f"Task {word}" in line for word in ("paused", "continuing", "cancelled")):
            self.chunky = line.split("[Chunky]", 1)[1].strip()

        if record and not defer_history:
            self.record_session(*record)
        return record

    def inspect_player(self, name):
        from .admin import NAME
        if not NAME.fullmatch(name) or name not in self.players or not self.ready:
            raise ValueError("Selecione um jogador conectado ao servidor gerenciado.")
        self.command(f"data get entity {name} Dimension")
        if any((self.root / "mods").glob("spark-*.jar")):
            self.command(f"spark ping --player {name}")

    @property
    def playit_config(self):
        return self.folder / "playit" if self.playit_isolated else (
            PORTABLE / "playit" if WINDOWS else Path.home() / ".config/playit_gg")

    @property
    def playit_endpoint(self):
        return address(self.playit_config, "playit") if WINDOWS else str(self.playit_config / "playit.sock")

    @contextmanager
    def agent_connection(self, probe=False):
        if WINDOWS:
            with playit_connection(self.playit_endpoint) as channels:
                yield channels
        else:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(.35)
                client.connect(self.playit_endpoint)
                if probe:
                    yield client, None
                else:
                    with client.makefile("rb") as stream:
                        yield client, stream

    @contextmanager
    def playit_control(self):
        if self.playit_isolated:
            private_dir(self.playit_config)
            yield
            return
        if WINDOWS:
            private_dir(self.playit_config)
        with (self.folder.parent / "playit.lock").open("a+b") as handle:
            lock_file(handle)
            owner_file = self.folder.parent / "playit-owner.json"
            owner = read_json(owner_file, None)
            if owner and owner != self.folder.name:
                raise RuntimeError("O agente Playit compartilhado está vinculado a outro perfil. Use uma sessão isolada.")
            if not owner:
                atomic(owner_file, json.dumps(self.folder.name).encode())
            try:
                yield
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
                if not owner:
                    owner_file.unlink(missing_ok=True)
                raise

    def playit_command(self, action):
        deadline = time.monotonic() + .7
        with self.agent_connection() as (client, stream):
            frames = Frames(stream, client, 1_000_000)
            hello = frames.read(deadline)
            version = hello["data"]["protocol"]["ipc_version"]
            if hello["message_kind"] != "hello" or version not in {1, 2, 3}:
                raise ValueError("Protocolo incompatível")
            client.sendall(json.dumps({"ipc_version": version, "request_id": 1,
                                       "request": {"type": action}}).encode() + b"\n")
            frame = frames.read(deadline)
            data = frame["data"]
            response = data["response"]
            expected = "state" if action == "get_state" else action
            if (frame["message_kind"] != "response" or data["ipc_version"] != version
                    or data["request_id"] != 1 or response["type"] != expected):
                raise ValueError("Resposta inesperada do Playit")
            return response["data"]

    def playit_executable(self):
        return executable(settings(self.root)["playit"], "playit")

    def available_playit(self):
        try:
            return self.playit_executable()
        except (OSError, ValueError):
            return None

    def find_agent(self, executable):
        socket_path = self.playit_endpoint
        for proc in psutil.process_iter(["name", "exe", "cmdline"]):
            args = proc.info["cmdline"] or []
            if not args:
                continue
            if not self.playit_isolated and executable and proc.info["exe"] == os.path.realpath(executable):
                return True
            if proc.info["name"] and Path(proc.info["name"]).stem.lower() in {"playit", "playitd"} and (
                "--socket-path=" + socket_path in args or
                any(flag == "--socket-path" and value == socket_path for flag, value in zip(args, args[1:]))
            ):
                return True
        return False

    def poll_agent(self):
        was_connected = self.agent_status == "Conectado" and not self.agent_stopping
        if self.agent and self.agent.poll() is not None:
            code = self.agent.returncode
            if not self.agent_stopping:
                self.agent_error = f"O agente Playit encerrou (código {code}). Consulte os logs."
                self.event(self.agent_error)
            self.agent = None
            self.agent_stopping = False
        self.agent_addresses = []
        try:
            state = self.playit_command("get_state")
            lifecycle = state["state"]
            self.agent_status = {
                "running": "Conectado", "starting": "Conectando", "stopping": "Desligando",
                "waiting_for_secret": "Aguardando credencial", "has_invalid_secret": "Credencial inválida",
                "disabled_over_limit": "Desativado por limite da conta", "error": "Erro de conexão",
            }.get(lifecycle, "Status indisponível")
            if lifecycle == "running":
                self.agent_addresses = [entry["display_address"] for entry in state["data"]["tunnels"]
                                        if not entry["is_disabled"]]
            self.agent_error = self.agent_status if lifecycle in {
                "waiting_for_secret", "has_invalid_secret", "disabled_over_limit", "error"
            } else ""
            if (not self.agent and time.monotonic() >= self.agent_attach_retry_at
                    and (not self.agent_attach or self.agent_attach.poll() is not None)):
                self.agent_attach_retry_at = time.monotonic() + 30
                try:
                    self.attach_agent_logs()
                except (OSError, ValueError):
                    LOG.warning("Falha ao acompanhar os logs do Playit externo.", exc_info=True)
        except (FileNotFoundError, ConnectionRefusedError, ConnectionResetError):
            if self.agent_attach and self.agent_attach.poll() is None:
                self.agent_attach.kill()
            self.agent_attach = None
            if WINDOWS and not self.agent:
                self.agent_stopping = False
            if self.agent_stopping:
                self.agent_status = "Desligando"
            elif self.agent and time.monotonic() - self.agent_started < 10:
                self.agent_status = "Iniciando"
            elif self.agent or self.find_agent(self.available_playit()):
                self.agent_status = "Sem resposta do agente"
                if self.agent:
                    self.agent_error = "O Playit não abriu o socket local. Consulte os logs."
            else:
                self.agent_status = "Falha ao iniciar" if self.agent_error else "Parado"
        except (ValueError, OSError, KeyError, TypeError):
            self.agent_status = "Status indisponível"
        if was_connected and self.agent_status != "Conectado":
            operations.audit(self.root, "agent_down", cooldown=120)
        if self.agent or not self.agent_attach:
            path = self.agent_logs if self.agent_logs.exists() else self.folder / "playit.log"
            try:
                info = path.stat()
                signature = path, info.st_ino, info.st_size, info.st_mtime_ns
            except OSError:
                return
            if signature == self.agent_log_signature:
                return
            recent = [line[:4000] for line in tail(path, 160)
                      if not re.search(r"claim|secret|token|password", line, re.I)]
            with self.mutex:
                self.playit_lines.clear()
                self.playit_lines.extend(recent)
                self.agent_log_signature = signature

    def attach_agent_logs(self):
        cli = PORTABLE / "playit/playit-cli.exe" if WINDOWS else Path.home() / "playit/playit-cli"
        if not cli.exists():
            return
        validated = executable(str(cli), "playit-cli")
        process = subprocess.Popen([validated, "--socket-path", self.playit_endpoint,
                                    "attach", "--stdout"], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   **(BACKGROUND if WINDOWS else {}))
        self.agent_attach = process
        with self.mutex:
            self.playit_lines.clear()
            self.agent_log_signature = None

        def collect():
            try:
                with process.stdout as output:
                    for raw in iter(lambda: output.readline(4096), b""):
                        line = raw.decode(errors="replace").rstrip()
                        if not re.search(r"claim|secret|token|password", line, re.I):
                            with self.mutex:
                                if self.agent_attach is process:
                                    self.playit_lines.append(line)
                code = process.wait(timeout=2)
                if code and self.agent_attach is process:
                    LOG.warning("evento=playit_cli_encerrou codigo=%s", code)
            except (OSError, subprocess.TimeoutExpired):
                if process.poll() is None:
                    process.kill()
                process.wait()

        threading.Thread(target=collect, daemon=True).start()

    def start_agent(self):
        try:
            with self.playit_control():
                if self.agent and self.agent.poll() is None:
                    return
                try:
                    with self.agent_connection(probe=True):
                        pass
                    return
                except (FileNotFoundError, ConnectionRefusedError):
                    pass
                executable = self.playit_executable()
                if self.find_agent(executable):
                    return
                secret = self.playit_config / "playit.toml"
                if (not WINDOWS or secret.exists()) and (not secret.is_file() or not os.access(secret, os.R_OK)):
                    raise RuntimeError("Credencial Playit ausente ou ilegível no diretório da sessão selecionada.")
                config = settings(self.root)
                self.agent = subprocess.Popen(
                    worker_args("ctsm.logfiles", self.agent_logs, config["log_mib"], config["log_segments"],
                                self.playit_config if WINDOWS or self.playit_isolated else Path.home() / "playit",
                                executable, "--socket-path", self.playit_endpoint, "--secret-path", secret),
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **BACKGROUND)
                self.agent_started = time.monotonic()
                self.agent_error = ""
                self.agent_stopping = False
        except (OSError, RuntimeError, ValueError) as exc:
            self.agent_error = f"Falha ao iniciar o Playit. {exc}"
            self.event(self.agent_error)
            raise RuntimeError(self.agent_error) from exc

    def stop_agent(self):
        with self.playit_control():
            self.stop_agent_owned()

    def stop_agent_owned(self):
        if not WINDOWS and self.agent and self.agent.poll() is None:
            self.agent.send_signal(signal.SIGINT)
            self.agent_stopping = True
        else:
            try:
                if not self.playit_command("stop")["accepted"]:
                    raise RuntimeError("O agente recusou o desligamento.")
                self.agent_stopping = True
            except (OSError, ValueError, TypeError, KeyError) as exc:
                raise RuntimeError("Não foi possível desligar o Playit pelo socket local.") from exc
        self.agent_error = ""

    def observe_agent(self):
        while True:
            try:
                if self.agent_gate.acquire(blocking=False):
                    try:
                        self.poll_agent()
                    finally:
                        self.agent_gate.release()
            except Exception:
                LOG.exception("evento=erro_playit")
            time.sleep(3)

    def tick(self):
        while True:
            time.sleep(1)
            try:
                self.tick_once()
            except Exception:
                LOG.exception("evento=erro_supervisor")
                operations.audit(self.root, "operation_error", detail="supervisor", cooldown=120)

    def reconcile_schedules(self):
        try:
            operations.finish_schedule(self.root)
            operations.clear_legacy_pending(self.root, recovering=True)
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
            LOG.warning("Falha ao reconciliar a agenda (%s).", type(exc).__name__)
            return
        self.schedule_reconciliation = False

    def tick_once(self):
        now = time.monotonic()
        if not self.java and now >= self.external_check:
            self.external_check = now + 3
            if self.transition.acquire(blocking=False):
                try:
                    if not self.java:
                        self.recover()
                        self.external_pid = None if self.java else external(self.root)
                        self.external_started = None
                        if self.external_pid:
                            try:
                                self.external_started = psutil.Process(self.external_pid).create_time()
                            except psutil.Error:
                                self.external_pid = None
                finally:
                    self.transition.release()
            if self.external_pid and not self.java:
                self.read_external()
        if not self.transition.acquire(blocking=False):
            return
        try:
            config = settings(self.root)
            if self.retry_at and now >= self.retry_at and not self.backup_pending:
                self.retry_at = 0
                self.start(automatic=True)
            if self.java and not self.backup_pending and now >= self.save_retry_at and self.save_marker.exists():
                self.save_retry_at = now + 30
                threading.Thread(target=self.retry_save_on, args=(self.java,), daemon=True).start()
            if self.java and self.state in {"online", "iniciando"} and now - self.last_poll >= 30:
                if not self.backup_pending:
                    with self.mutex:
                        self.last_poll = now
                        self.command("list")
                        if any((self.root / "mods").glob("spark-*.jar")):
                            self.command("spark tps")
            if self.backup_pending or self.retry_at:
                return
            if self.schedule_reconciliation:
                self.reconcile_schedules()
                if self.schedule_reconciliation:
                    return
            if claim := operations.claim_schedule(self.root, time.time()):
                self.run_schedule(*claim)
                return
            hours = config["backup_hours"]
            if (hours > 0 and not operations.preferences(self.root)["pause_schedules"]
                    and not any(row["kind"] == "backup" for row in operations.schedules(self.root))):
                self.run_legacy_backup(hours, now)
        finally:
            self.transition.release()

    def run_legacy_backup(self, hours, now):
        due = operations.legacy_due(self.root, hours)
        if due is None:
            due = self.last_backup + hours * 3600
            operations.set_legacy_due(self.root, hours, due)
        if time.time() < due or now < self.backup_retry_at:
            return
        self.backup_retry_at = now + 300
        operations.set_legacy_due(self.root, hours, time.time() + hours * 3600, pending=due)
        try:
            self.backup(automatic=True, legacy=hours)
        except (OSError, RuntimeError, ValueError) as exc:
            operations.set_legacy_due(self.root, hours, time.time() + 300)
            self.backup_issue = f"Backup automático adiado: {exc}"
            self.event(self.backup_issue)
            operations.audit(self.root, "backup_deferred", cooldown=300)

    def run_schedule(self, phase, row):
        from . import storage
        kind = row["kind"]
        occurrence = (row["id"], row["next"]) if phase == "run" else None
        handed_off = False
        try:
            if phase == "warn":
                if kind == "restart":
                    with self.mutex:
                        if not self.java or self.state != "online":
                            return
                        self.command(f"say Reinicialização programada em até {row['warning']} min se não houver jogadores.")
                        self.scheduled_warning = self.java, row["id"], row["next"], time.monotonic()
                operations.audit(self.root, "schedule_warning" if kind == "restart" else "schedule_reminder",
                                 detail=kind)
                return
            if kind == "backup":
                self.backup(automatic=True, occurrence=occurrence)
                handed_off = True
            elif kind == "restart":
                if not self.scheduled_restart(row):
                    operations.audit(self.root, "schedule_skip", detail=kind)
                    return
            elif kind == "maintenance":
                jvm_arguments(settings(self.root)["jvm"])
                profiles.check_port(self.root, profiles.port(self.root))
                if not (self.root / "server.jar").is_file():
                    raise RuntimeError("server.jar indisponível.")
                storage.world(self.root, storage.active(self.root))
            elif kind == "cleanup":
                storage.clean_staging(self.root)
            operations.audit(self.root, "schedule_run", detail=kind)
        except (OSError, RuntimeError, ValueError, sqlite3.Error):
            operations.audit(self.root, "backup_deferred" if kind == "backup" else "schedule_error",
                             detail=kind, cooldown=60)
        finally:
            if occurrence and not handed_off:
                self.finish_scheduled_backup(occurrence, 0)

    def finish_scheduled_backup(self, occurrence, legacy):
        try:
            if occurrence:
                operations.finish_schedule(self.root, occurrence)
            if legacy:
                operations.clear_legacy_pending(self.root)
        except (OSError, RuntimeError, ValueError):
            self.schedule_reconciliation = True

    def scheduled_restart(self, row):
        with self.save_reply:
            process = self.java
            warning = self.scheduled_warning
            self.scheduled_warning = None
            if (not process or self.state != "online" or not warning or warning[:3] !=
                    (process, row["id"], row["next"]) or time.monotonic() - warning[3] < row["warning"] * 60 - 5
                    or time.time() > row["next"] + 10):
                return False
            arrivals = self.player_arrivals
            for check in range(2):
                self.list_reply = None
                cursor = self.sequence
                self.command("list")
                self.save_reply.wait_for(
                    lambda: self.java is not process or self.player_arrivals != arrivals
                    or (self.list_reply and self.list_reply[0] > cursor), 2)
                if (self.java is not process or self.state != "online" or self.player_arrivals != arrivals
                        or not self.list_reply or self.list_reply[1] or self.players):
                    return False
                if check == 0:
                    self.save_reply.wait_for(
                        lambda: self.java is not process or self.player_arrivals != arrivals, .25)
                    if self.java is not process or self.state != "online" or self.player_arrivals != arrivals:
                        return False
            self.stop(restart=True)
            return True

    def player_action(self, data):
        action = data["operation"]
        name = data["name"]
        command = admin.player_command(action, name, data.get("argument", ""))
        if action in admin.CONFIRM_ACTIONS and data.get("confirmed") is not True:
            raise ValueError("Confirme a alteração de acesso ou permissões.")
        if not self.ready:
            raise RuntimeError("A administração requer o Minecraft gerenciado e disponível.")
        detail = f"{action} · {name}"
        try:
            operations.record(self.root, "admin_attempt", "manual", detail)
        except (sqlite3.Error, OSError, ValueError) as exc:
            raise RuntimeError("Histórico administrativo indisponível. O comando não foi enviado.") from exc
        try:
            self.command(command)
        except (OSError, RuntimeError, ValueError):
            operations.audit(self.root, "admin_error", "manual", detail)
            raise
        operations.audit(self.root, "admin", "manual", detail)

    def save_command(self, process, command, expected, timeout):
        with self.save_reply:
            if self.java is not process:
                raise RuntimeError("O Java mudou durante o backup.")
            since = self.sequence
            self.command(command, internal=True)

            def reply():
                if self.java is not process:
                    raise RuntimeError("O Java encerrou durante o backup.")
                return next((message for seq, message in self.save_messages
                             if seq > since and message in expected), None)

            if not (ack := self.save_reply.wait_for(reply, timeout)):
                raise TimeoutError(f"O Java não confirmou {command}.")
            return ack

    def restore_saving(self, process):
        marker = read_json(self.save_marker, None)
        if marker is None:
            return
        if marker != [process.pid, process.created]:
            self.save_marker.unlink(missing_ok=True)
            return
        self.save_command(process, "save-on", {SAVE_ON, ALREADY_ON}, 5)
        self.save_marker.unlink(missing_ok=True)

    def retry_save_on(self, process):
        try:
            if not self.backup_pending:
                self.restore_saving(process)
        except (OSError, RuntimeError) as exc:
            self.event(f"Gravação do mundo ainda sem confirmação de save-on: {exc}")

    def online_backup(self, storage, source, process):
        with lock(self.root, "operation.lock"):
            if (self.loader or not self.version or source.name != storage.active(self.root)
                    or not storage.bundled_vanilla(self.root)
                    or any((self.root / "mods").glob("*.jar"))
                    or any((self.root / "plugins").glob("*.jar"))):
                raise ValueError("backup on-line requer Minecraft Java vanilla e o mundo ativo")
            if self.save_marker.exists():
                marker = read_json(self.save_marker, None)
                if marker == [process.pid, process.created]:
                    raise ValueError("aguardando confirmação de save-on anterior")
                self.save_marker.unlink()
            storage.check_backup_space(storage.archive_folder(self.root), source)
            btrfs = storage.btrfs_snapshot_command(source)
            directory = Path(tempfile.mkdtemp(prefix=".ctsm-online-", dir=source.parent))
            frozen = directory / "snapshot"
            try:
                atomic(self.save_marker, json.dumps([process.pid, process.created]).encode())
                try:
                    reply = self.save_command(process, "save-off", {SAVE_OFF, ALREADY_OFF}, 5)
                    if reply == ALREADY_OFF:
                        self.save_marker.unlink(missing_ok=True)
                        raise ValueError("a gravação automática já estava desativada")
                    self.save_command(process, "save-all flush", {FLUSHED}, 60)
                    btrfs("snapshot", "-r", source, frozen)
                finally:
                    self.restore_saving(process)
                return storage.archive_world(self.root, frozen)
            finally:
                if frozen.exists():
                    try:
                        btrfs("delete", frozen)
                    except (OSError, subprocess.SubprocessError) as exc:
                        self.event(f"Snapshot temporário preservado em {frozen}: {exc}")
                if not frozen.exists():
                    directory.rmdir()

    def backup(self, name=None, allow_stop=False, automatic=False, legacy=0, occurrence=None):
        from . import storage
        if self.backup_pending:
            raise RuntimeError("Já há um backup em andamento.")
        if not self.java:
            self.recover()
        process = self.java
        if process and self.state != "online":
            raise RuntimeError("Aguarde o servidor gerenciado ficar disponível.")
        if not process and external(self.root):
            raise RuntimeError("servidor externo sem controle de flush")
        target = storage.world(self.root, name or storage.active(self.root))
        if not (target / "level.dat").is_file():
            raise RuntimeError("O mundo selecionado não contém level.dat.")
        online = bool(automatic and process)
        if process and not online and not allow_stop:
            raise RuntimeError("Para copiar com o servidor on-line, confirme a parada temporária.")
        retention = settings(self.root)["retention"] if automatic else None
        with self.mutex:
            if process is not self.java:
                raise RuntimeError("O estado do Java mudou. Tente novamente.")
            self.backup_pending = True
        try:
            threading.Thread(target=self.backup_worker, args=(storage, target, process, retention, online, legacy, occurrence),
                             daemon=True).start()
        except RuntimeError:
            self.backup_pending = False
            raise

    def backup_worker(self, storage, source, process, retention, online, legacy=0, occurrence=None):
        restart = False
        try:
            if online:
                path = self.online_backup(storage, source, process)
            else:
                if process:
                    storage.check_backup_space(storage.archive_folder(self.root), source)
                    with self.transition:
                        if self.java is not process:
                            raise RuntimeError("O Java mudou antes do backup.")
                        self.stop(for_backup=True)
                    code = process.wait(timeout=300)
                    deadline = time.monotonic() + 10
                    while self.java is process and time.monotonic() < deadline:
                        time.sleep(.1)
                    restart = self.java is None and code == 0
                    if not restart:
                        raise RuntimeError("O desligamento não terminou normalmente.")
                path = storage.create(self.root, source.name)
            if retention is not None:
                storage.prune_automatic(self.root, path, retention)
                self.last_backup = time.time()
                self.backup_issue = None
            operations.audit(self.root, "backup_done", "automatic" if retention is not None else "manual")
            self.event(f"Backup concluído: {path.name}.")
        except Exception as exc:
            message = f"Falha no backup: {exc}"
            if retention is not None:
                message = self.backup_issue = f"Backup automático adiado: {exc}"
            self.event(message)
            operations.audit(self.root, "backup_deferred" if retention is not None else "backup_error",
                             "automatic" if retention is not None else "manual", cooldown=120)
            if legacy:
                operations.set_legacy_due(self.root, legacy, time.time() + 300)
        finally:
            with self.transition:
                with self.mutex:
                    self.backup_pending = False
                self.finish_scheduled_backup(occurrence, legacy)
                if restart:
                    try:
                        self.start()
                    except (OSError, RuntimeError, ValueError) as exc:
                        self.event(f"Falha ao reiniciar depois do backup: {exc}")

    def chunky_commands(self, commands):
        if not self.ready or not any((self.root / "mods").glob("Chunky-*.jar")):
            raise RuntimeError("O Chunky requer um servidor gerenciado com o mod ativo.")
        allowed = re.compile(r"chunky (?:pause|continue|cancel|confirm|start|shape (?:square|circle)|"
                             r"(?:world |start )[a-z0-9_.-]+:[a-z0-9_./-]+"
                             r"(?: (?:square|circle) -?\d+ -?\d+ \d+)?|center -?\d+ -?\d+|radius \d+)")
        if not isinstance(commands, list) or not 1 <= len(commands) <= 5 or not all(
                isinstance(cmd, str) and allowed.fullmatch(cmd) for cmd in commands):
            raise ValueError("Sequência Chunky inválida.")
        for command in commands:
            self.command(command)


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(4)
        _, uid, _ = struct.unpack("3i", self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != os.getuid():
            return
        try:
            data = Frames(self.rfile, self.request, 8192).read(time.monotonic() + 3)
        except (OSError, ValueError):
            return
        result = dispatch(self.server.manager, data)
        try:
            self.wfile.write(json.dumps(result, ensure_ascii=False).encode() + b"\n")
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass


def dispatch(manager, data):
    try:
        if not isinstance(data, dict):
            raise ValueError("Solicitação inválida.")
        action = data["action"]
        handlers = {"ping": lambda: True, "snapshot": lambda: manager.snapshot(
                        int(data.get("since", 0)), data.get("stream")),
                    "start": manager.start, "stop": manager.stop, "restart": lambda: manager.stop(True),
                    "command": lambda: manager.command(data["command"]),
                    "start_agent": manager.start_agent, "stop_agent": manager.stop_agent,
                    "inspect_player": lambda: manager.inspect_player(data["name"]),
                    "chunky": lambda: manager.chunky_commands(data["commands"]),
                    "backup": lambda: manager.backup(data.get("world"), data.get("allow_stop") is True)}
        handlers["player_action"] = lambda: manager.player_action(data)
        if action == "restart" and data.get("confirmed") is not True:
            raise ValueError("Confirme a reinicialização administrativa.")
        handler = handlers[action]
        requested = {"start": "start_request", "stop": "stop_request",
                     "restart": "restart_request", "backup": "backup_request"}
        if action in {"start", "stop", "restart", "backup"}:
            with available(manager.transition):
                operations.audit(manager.root, requested[action], "manual")
                value = handler()
        elif action in {"start_agent", "stop_agent"}:
            with available(manager.agent_gate):
                value = handler()
        elif action == "player_action":
            with available(manager.transition), manager.mutex:
                value = handler()
        elif action in {"command", "inspect_player", "chunky"}:
            with manager.mutex:
                value = handler()
        else:
            value = handler()
        result = {"result": value}
    except (KeyError, TypeError, ValueError, OSError, RuntimeError) as exc:
        if isinstance(locals().get("action"), str) and action in {
            "start", "stop", "restart", "backup", "start_agent", "stop_agent"
        }:
            operations.audit(manager.root, "operation_error", "manual", action, cooldown=30)
        result = {"error": str(exc)}
    return result


class SupervisorServer(getattr(socketserver, "ThreadingUnixStreamServer", socketserver.ThreadingTCPServer)):
    address_family = getattr(socket, "AF_UNIX", None)
    daemon_threads = True
    slots = threading.BoundedSemaphore(16)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()


def main():
    if not WINDOWS and os.geteuid() == 0:
        raise SystemExit("Execute como usuário comum.")
    from logging.handlers import QueueHandler, QueueListener, RotatingFileHandler
    from queue import Queue
    root = Path(sys.argv[1]).resolve(strict=True)
    config = settings(root)
    handler = RotatingFileHandler(profile(root) / "events-live.log", maxBytes=config["log_mib"] * 1024**2,
                                  backupCount=config["log_segments"])
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    queue = Queue(maxsize=512)
    logging.raiseExceptions = False
    logging.basicConfig(level=logging.INFO, handlers=[QueueHandler(queue)])
    listener = QueueListener(queue, handler)
    listener.start()
    if WINDOWS:
        manager = Manager(root)
        last_request = time.monotonic()

        def route(data):
            nonlocal last_request
            last_request = time.monotonic()
            return dispatch(manager, data)

        def idle():
            return (time.monotonic() - last_request > 20 and manager.java is None
                    and not manager.backup_pending and not manager.agent
                    and manager.agent_status not in {"Conectado", "Conectando", "Desligando"}
                    and not manager.agent_gate.locked() and not manager.retry_at)

        def ready():
            threading.Thread(target=manager.tick, daemon=True).start()
            threading.Thread(target=manager.observe_agent, daemon=True).start()

        try:
            serve(endpoint(root), route, idle, ready=ready)
        finally:
            listener.stop()
            handler.close()
        return
    try:
        with SupervisorServer(endpoint(root), Handler) as server:
            server.manager = Manager(root)
            threading.Thread(target=server.manager.tick, daemon=True).start()
            threading.Thread(target=server.manager.observe_agent, daemon=True).start()
            server.serve_forever()
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE:
            LOG.exception("evento=falha_supervisor")
            raise


if __name__ == "__main__":
    main()
