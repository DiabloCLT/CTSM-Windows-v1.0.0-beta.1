"""Teste por duração com perfil descartável, IPC via stdio e relatório incremental."""
import argparse
import json
import os
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from selectors import DefaultSelector, EVENT_READ
from unittest.mock import patch

import psutil

from . import core, desktop_bridge, supervisor

DURATIONS = {"15m": 900, "1h": 3600, "4h": 14400, "8h": 28800}
MEASURES = ("rss_mib", "cpu_core_pct", "threads", "fds", "children")


class Child:
    """Owns exactly one test process and its pipes."""
    def __init__(self, args, log):
        self.process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                                        start_new_session=True)
        self.metrics = psutil.Process(self.process.pid)
        self.last_cpu = None

    def exchange(self, request, stop):
        self.process.stdin.write(json.dumps(request).encode() + b"\n")
        self.process.stdin.flush()
        until = time.monotonic() + 4
        raw = bytearray()
        with DefaultSelector() as selector:
            selector.register(self.process.stdout, EVENT_READ)
            while not stop.is_set() and time.monotonic() < until:
                if selector.select(.1):
                    block = os.read(self.process.stdout.fileno(), 65536)
                    if not block:
                        raise ConnectionResetError("Resposta incompleta do processo de teste.")
                    raw.extend(block)
                    if len(raw) > 4_000_000:
                        raise ValueError("Resposta de teste excede o limite.")
                    if raw.endswith(b"\n"):
                        return json.loads(raw)
        if stop.is_set():
            raise InterruptedError("Teste interrompido.")
        raise TimeoutError("Processo de teste excedeu o prazo.")

    def close(self):
        if self.process.stdin.closed:
            return self.process.returncode
        self.process.stdin.close()
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        finally:
            self.process.stdout.close()
        return self.process.returncode


def measures(process, previous, now):
    with process.oneshot():
        cpu = sum(process.cpu_times()[:2])
        values = {"rss_mib": process.memory_info().rss / 1024**2,
                  "cpu_core_pct": (cpu - previous[1]) * 100 / (now - previous[0]) if previous and now > previous[0] else None,
                  "threads": process.num_threads(), "fds": process.num_fds(),
                  "children": len(process.children())}
    return values, (now, cpu)


def summarize(rows):
    result = {}
    for key in MEASURES:
        values = [row[key] for row in rows if row[key] is not None]
        if values:
            result[key] = {"initial": round(values[0], 3), "final": round(values[-1], 3), "max": round(max(values), 3)}
    rss = [row["rss_mib"] for row in rows]
    width = len(rss) // 3
    if width >= 3:
        medians = [statistics.median(rss[i * width:(i + 1) * width]) for i in range(3)]
        result["rss_window_medians_mib"] = [round(value, 3) for value in medians]
        result["sustained_rss_growth_signal"] = medians[0] < medians[1] < medians[2] and medians[2] - medians[0] >= 2
    return result


def run(seconds, interval, cycle_seconds, destination, stop, desktop_binary=None):
    supervisor_process = None
    started = time.monotonic()
    ipc_ms = None
    disconnections = 0
    queries = 0
    collected = 0
    status = "completed"
    session = {"since": 0, "stream": None}
    root_process = psutil.Process()
    previous_cpu = None
    report = {"duration_requested_s": seconds, "interval_s": interval, "transport": "stdio",
              "frontend": "Node, lógica de histórico, gráficos e listeners", "native_webview": "unmeasured",
              "disconnections": 0}
    with ExitStack() as stack:
        temp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="ctsm-soak-")))
        root = temp / "server"
        root.mkdir()
        stack.enter_context(patch.object(core, "STATE", temp / "state"))
        data = stack.enter_context((destination / "samples.jsonl").open("x", buffering=1))
        events = stack.enter_context((destination / "events.jsonl").open("x", buffering=1))
        log = stack.enter_context((destination / "fixtures.log").open("xb"))
        node = shutil.which("node")
        frontend = None
        if node:
            script = Path(__file__).resolve().parents[1] / "desktop/tests/soak-monitoring.mjs"
            frontend = Child([node, str(script)], log)
            stack.callback(frontend.close)
        else:
            report["frontend"] = "unmeasured: Node indisponível"
        desktop = None
        if desktop_binary:
            from .soak_desktop import Desktop
            try:
                desktop = Desktop(desktop_binary, temp, root, log)
            except OSError as error:
                report["native_webview"] = f"unavailable: {error}"
            else:
                stack.callback(desktop.close)
                report["native_webview"] = "Tauri/WebKit com ponte descartável"
        webview_cpu = {}
        poller = desktop_bridge.Poller(root)
        poller.monitor.gpu_executable = None
        next_cycle = 0
        schedule = started

        def close_supervisor():
            nonlocal supervisor_process
            if supervisor_process:
                supervisor_process.close()
                supervisor_process = None

        stack.callback(close_supervisor)

        def exchange(_, action, **payload):
            nonlocal ipc_ms
            before = time.perf_counter()
            response = supervisor_process.exchange({"action": action, **payload}, stop)
            ipc_ms = (time.perf_counter() - before) * 1000
            return response["result"]

        stack.enter_context(patch.object(supervisor, "request", new=exchange))
        try:
            while not stop.is_set() and (elapsed := time.monotonic() - started) < seconds:
                cycle = elapsed >= next_cycle
                if cycle:
                    if supervisor_process:
                        close_supervisor()
                        disconnections += 1
                        events.write(json.dumps({"elapsed_s": elapsed, "event": "fixture disconnected"}) + "\n")
                        try:
                            with patch.object(supervisor, "request", side_effect=ConnectionResetError("fixture")):
                                poller.poll(session)
                        except ConnectionResetError:
                            pass
                    supervisor_process = Child([sys.executable, "-m", "ctsm.benchmark", "--fixture", str(root)], log)
                    playit = "Sem resposta do agente" if disconnections % 2 else "Conectado"
                    supervisor_process.exchange({"action": "__fixture", "playit": playit,
                                                 "lines": ["[00:00:01] [main/WARN]: Address already in use"]}, stop)
                    events.write(json.dumps({"elapsed_s": elapsed, "event": "fixture connected",
                                             "pid": supervisor_process.process.pid}) + "\n")
                    next_cycle = elapsed + cycle_seconds
                hidden = int(elapsed // max(4 * interval, 1)) % 3 == 2
                result = poller.poll({**session, "hidden": hidden})
                shot = result["snapshot"]
                changed = session["stream"] != shot["stream"]
                session = {"stream": shot["stream"],
                           "since": shot["lines"][-1][0] if shot["lines"] else 0 if changed else session["since"]}
                queries += 1
                sample = result["sample"]
                if sample:
                    collected += 1
                    sample.update(identity=result["identity"], tps=shot["tps"], mspt=shot["mspt"], gap=cycle)
                row = {"elapsed_s": round(elapsed, 3), "hidden": hidden, "ipc_ms": ipc_ms,
                       "queries": queries, "samples": collected, "pid": shot["pid"], "playit": shot["agent"],
                       "logs_bytes": {name: (destination / name).stat().st_size
                                      for name in ("events.jsonl", "fixtures.log")}}
                now = time.monotonic()
                row["python_bridge"], previous_cpu = measures(root_process, previous_cpu, now)
                row["supervisor"], supervisor_process.last_cpu = measures(
                    supervisor_process.metrics, supervisor_process.last_cpu, now)
                if frontend:
                    row["frontend"] = frontend.exchange({"sample": sample, "cycle": cycle, "hidden": hidden}, stop)
                    row["node"], frontend.last_cpu = measures(frontend.metrics, frontend.last_cpu, now)
                if desktop and desktop.child.poll() is None:
                    row["tauri"], desktop.previous = measures(desktop.process, desktop.previous, now)
                    measured = []
                    current_cpu = {}
                    for process in desktop.webview_processes():
                        try:
                            stats, current_cpu[process] = measures(process, webview_cpu.get(process), now)
                        except psutil.NoSuchProcess:
                            continue
                        measured.append(stats)
                    if measured:
                        row["webview"] = {key: sum(item[key] or 0 for item in measured)
                                          if any(item[key] is not None for item in measured) else None for key in MEASURES}
                        row["webview"]["children"] = len(measured)
                    webview_cpu = current_cpu
                elif desktop:
                    report["native_webview"] = f"Tauri encerrou com código {desktop.child.returncode}"
                data.write(json.dumps(row, allow_nan=False) + "\n")
                schedule = max(schedule + interval, time.monotonic())
                stop.wait(max(0, schedule - time.monotonic()))
            if stop.is_set():
                status = "cancelled"
        except (InterruptedError, KeyboardInterrupt):
            status = "cancelled"
        except Exception as exc:
            status = "failed"
            report["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            if frontend:
                code = frontend.close()
                if code != 0 and status == "completed":
                    status = "failed"
                    report["error"] = f"Fixture frontend encerrou com código {code}."
    with (destination / "samples.jsonl").open() as samples_file:
        rows = [json.loads(line) for line in samples_file]
    ipc = [row["ipc_ms"] for row in rows]
    report.update(status=status, elapsed_s=round(time.monotonic() - started, 2), queries=queries,
                  samples=collected, disconnections=disconnections,
                  ipc_median_ms=round(statistics.median(ipc), 3) if ipc else None,
                  resources={role: summarize([row[role] for row in rows if role in row])
                             for role in ("python_bridge", "supervisor", "node", "tauri", "webview")})
    if rows:
        report["logs_bytes"] = {name: {"initial": size, "final": rows[-1]["logs_bytes"][name],
                                        "max": max(row["logs_bytes"][name] for row in rows)}
                                for name, size in rows[0]["logs_bytes"].items()}
    if rows and "frontend" in rows[-1]:
        report["frontend_last"] = rows[-1]["frontend"]
    (destination / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    duration = parser.add_mutually_exclusive_group(required=True)
    duration.add_argument("--duration", choices=DURATIONS)
    duration.add_argument("--smoke-seconds", type=int)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--desktop-binary", type=Path)
    parser.add_argument("--interval", type=float, default=2)
    parser.add_argument("--cycle-seconds", type=float, default=300)
    args = parser.parse_args()
    if args.smoke_seconds is not None and not 1 <= args.smoke_seconds <= 60:
        parser.error("O teste curto aceita de 1 a 60 segundos.")
    if not .5 <= args.interval <= 60 or not 1 <= args.cycle_seconds <= 3600:
        parser.error("Intervalo entre 0,5 e 60 s e ciclo entre 1 e 3.600 s.")
    args.output.mkdir(parents=True, exist_ok=True)
    destination = Path(tempfile.mkdtemp(prefix="ctsm-soak-results-", dir=args.output))
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    print(f"Resultados em {destination}", flush=True)
    report = run(args.smoke_seconds or DURATIONS[args.duration], args.interval, args.cycle_seconds, destination, stop, args.desktop_binary)
    print(json.dumps(report, ensure_ascii=False))
    return int(report["status"] == "failed")


if __name__ == "__main__":
    sys.exit(main())
