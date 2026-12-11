"""Console e resultado do Java com vida útil independente do supervisor."""
import json
import os
import select
import subprocess
import sys
import time
import threading
from queue import Empty, Queue
from pathlib import Path

import psutil

from .core import LOG_DEFAULTS, atomic, external, lock, read_json
from .platform_io import BACKGROUND, WINDOWS, worker as worker_args
from .logfiles import capture, rotate

if WINDOWS:
    from .windows_pipe import address, exchange, serve


class JavaProcess:
    def __init__(self, folder, pid, created, worker=None):
        self.folder = folder
        self.pid = pid
        self.created = created
        self.worker = worker
        self.dead_since = None
        self.log = folder / ("java-live.log" if read_json(folder / "java.log-mode", None) == [pid, created] else "java.log")

    @classmethod
    def recover(cls, folder):
        identity = read_json(folder / "java.json", None)
        if identity:
            process = cls(folder, *identity)
            if process.live_process():
                return process
        return None

    @classmethod
    def launch(cls, root, folder, args, lock_fd, operation_fd):
        if WINDOWS:
            worker = subprocess.Popen(worker_args("ctsm.java_process", root, folder, *args),
                                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, **BACKGROUND)
            reply = Queue(maxsize=1)

            def read():
                with worker.stdout as output:
                    reply.put(output.readline(4096))

            threading.Thread(target=read, daemon=True).start()
            try:
                identity = reply.get(timeout=8)
            except Empty as exc:
                threading.Thread(target=worker.wait, daemon=True).start()
                raise RuntimeError("O Java ainda está iniciando. Aguarde a detecção do processo.") from exc
            if not identity:
                worker.wait(timeout=2)
                raise RuntimeError("Falha ao iniciar o Java. Consulte runner-errors-live.log.")
            return cls(folder, *json.loads(identity), worker=worker)
        worker = subprocess.Popen(
            [sys.executable, "-m", "ctsm.java_process", str(root), str(folder),
             str(lock_fd), str(operation_fd), "--managed-log", *args],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            start_new_session=True, pass_fds=(lock_fd, operation_fd))
        with worker.stdout as response:
            if not select.select([response], [], [], 2)[0]:
                threading.Thread(target=worker.wait, daemon=True).start()
                raise RuntimeError("O Java ainda está iniciando. Aguarde a detecção do processo.")
            identity = os.read(response.fileno(), 4096)
        if not identity:
            worker.wait(timeout=1)
            raise RuntimeError("Falha ao iniciar o Java. Consulte runner-errors-live.log.")
        return cls(folder, *json.loads(identity), worker=worker)

    def live_process(self):
        try:
            process = psutil.Process(self.pid)
            if process.create_time() == self.created and process.status() != psutil.STATUS_ZOMBIE:
                return process
        except psutil.NoSuchProcess:
            pass
        return None

    def poll(self):
        if self.live_process():
            return None
        result = read_json(self.folder / "java.exit", None)
        if result is not None:
            if self.worker:
                self.worker.poll()
            return result
        now = time.monotonic()
        if self.dead_since is None:
            self.dead_since = now
        if now - self.dead_since < 5:
            runner = read_json(self.folder / "java.runner", None)
            if runner and JavaProcess(self.folder, *runner).live_process():
                return None
        return 1

    def wait(self, timeout=None):
        deadline = None if timeout is None else time.monotonic() + timeout
        while (code := self.poll()) is None:
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired("Java", timeout)
            time.sleep(.05)
        return code

    def kill(self):
        if process := self.live_process():
            process.kill()

    def command(self, command):
        if WINDOWS:
            result = exchange(address(self.folder, "java"), {"command": command})
            if result is not True:
                raise OSError("O Java já encerrou ou recusou o comando.")
            return
        fd = os.open(self.folder / "java.stdin", os.O_WRONLY | os.O_NONBLOCK)
        try:
            os.write(fd, (command + "\n").encode())
        finally:
            os.close(fd)


def run(root, folder, lock_fd, operation_fd, args):
    fifo = folder / "java.stdin"
    fifo.unlink(missing_ok=True)
    os.mkfifo(fifo, 0o600)
    (folder / "java.json").unlink(missing_ok=True)
    (folder / "java.exit").unlink(missing_ok=True)
    runner = psutil.Process()
    atomic(folder / "java.runner", json.dumps([runner.pid, runner.create_time()]).encode())
    # Java mantém a FIFO aberta para leitura e escrita, inclusive sem um supervisor conectado.
    managed = args[0] == "--managed-log"
    if managed:
        args = args[1:]
    config = {**LOG_DEFAULTS, **read_json(folder / "settings.json", {})}
    log = folder / "java-live.log"
    if managed:
        rotate(log, config["log_segments"])
        log.touch(mode=0o600, exist_ok=False)
    fd = os.open(fifo, os.O_RDWR)
    legacy = None
    if not managed:
        legacy_path = folder / "java.log"
        if legacy_path.exists():
            legacy_path.rename(folder / f"java-historico-{time.time_ns()}.log")
        legacy = legacy_path.open("xb")
    try:
        env = {key: value for key, value in os.environ.items() if key not in {
            "JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS", "CLASSPATH",
        }}
        process = subprocess.Popen(args, cwd=root, stdin=fd, stdout=subprocess.PIPE if managed else legacy, env=env,
                                   stderr=subprocess.STDOUT, pass_fds=(lock_fd,),
                                   start_new_session=True)
    finally:
        os.close(fd)
        if legacy:
            legacy.close()
    identity = json.dumps([process.pid, psutil.Process(process.pid).create_time()]).encode()
    if managed:
        atomic(folder / "java.log-mode", identity)
    atomic(folder / "java.json", identity)
    os.close(operation_fd)
    try:
        os.write(sys.stdout.fileno(), identity + b"\n")
    except BrokenPipeError:
        pass
    finally:
        sys.stdout.close()
    if managed:
        capture(process, log, config, prepared=True)
    code = process.wait()
    atomic(folder / "java.exit", json.dumps(code).encode())
    return code if code >= 0 else 128 - code


def run_windows(root, folder, args):
    with lock(root, "java.lock"):
        if external(root):
            raise RuntimeError("Já existe um processo Java externo para este servidor.")
        (folder / "java.json").unlink(missing_ok=True)
        (folder / "java.exit").unlink(missing_ok=True)
        runner = psutil.Process()
        atomic(folder / "java.runner", json.dumps([runner.pid, runner.create_time()]).encode())
        config = {**LOG_DEFAULTS, **read_json(folder / "settings.json", {})}
        log = folder / "java-live.log"
        rotate(log, config["log_segments"])
        log.touch(exist_ok=False)
        process = None
        capture_thread = None
        commands = threading.Lock()

        def ready():
            nonlocal process, capture_thread
            env = {key: value for key, value in os.environ.items() if key.upper() not in {
                "JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS", "CLASSPATH",
            }}
            process = subprocess.Popen(args, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, env=env, **BACKGROUND)
            capture_thread = threading.Thread(target=capture, args=(process, log, config),
                                              kwargs={"prepared": True}, daemon=True)
            capture_thread.start()
            identity = json.dumps([process.pid, psutil.Process(process.pid).create_time()]).encode()
            atomic(folder / "java.log-mode", identity)
            atomic(folder / "java.json", identity)
            try:
                os.write(sys.stdout.fileno(), identity + b"\n")
            except BrokenPipeError:
                pass

        def route(data):
            command = data.get("command") if isinstance(data, dict) else None
            if not isinstance(command, str) or not command or any(char in command for char in "\r\n\0"):
                return False
            with commands:
                try:
                    process.stdin.write((command + "\n").encode("utf-8"))
                    process.stdin.flush()
                    return True
                except OSError:
                    return False

        try:
            serve(address(folder, "java"), route, lambda: process.poll() is not None, ready=ready)
        finally:
            if process is not None:
                if process.poll() is None:
                    route({"command": "stop"})
                code = process.wait()
                capture_thread.join(timeout=3)
                atomic(folder / "java.exit", json.dumps(code).encode())
        return code


if __name__ == "__main__":
    folder = Path(sys.argv[2])
    try:
        if WINDOWS:
            sys.exit(run_windows(Path(sys.argv[1]), folder, sys.argv[3:]))
        sys.exit(run(Path(sys.argv[1]), folder, int(sys.argv[3]), int(sys.argv[4]), sys.argv[5:]))
    except Exception:
        import logging
        from logging.handlers import RotatingFileHandler
        logging.basicConfig(handlers=[RotatingFileHandler(folder / "runner-errors-live.log",
                            maxBytes=512_000, backupCount=2)])
        logging.exception("Falha no executor Java")
        raise
