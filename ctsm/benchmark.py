"""Mede a coleta com o handler de produção em um perfil temporário via stdio."""
import argparse
import io
import json
import os
import select
import statistics
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psutil

from . import core, desktop_bridge, supervisor


def fixture(root):
    core.STATE = root / "state"
    manager = supervisor.Manager(root)
    process = psutil.Process()
    manager.java = SimpleNamespace(pid=process.pid, live_process=lambda: process)
    manager.started = process.create_time()
    manager.state = "online"
    manager.ready = True
    for raw in sys.stdin.buffer:
        request = json.loads(raw)
        if request.get("action") == "__fixture":
            manager.agent_status = request.get("playit", "Parado")
            for line in request.get("lines", []):
                manager.log(line)
            print('{"result":true}', flush=True)
            continue
        handler = supervisor.Handler.__new__(supervisor.Handler)
        handler.request = SimpleNamespace(settimeout=lambda _: None,
                                          getsockopt=lambda *_: struct.pack("3i", 1, os.getuid(), 1))
        handler.server = SimpleNamespace(manager=manager)
        handler.rfile = io.BytesIO(raw)
        handler.wfile = sys.stdout.buffer
        handler.handle()
        sys.stdout.buffer.flush()


def benchmark(seconds, scenario):
    with tempfile.TemporaryDirectory(prefix="ctsm-bench-") as directory, \
            patch.object(core, "STATE", Path(directory) / "state"):
        root = Path(directory)
        poller = desktop_bridge.Poller(root)
        poller.monitor.gpu_executable = None
        process = psutil.Process()
        latencies = []
        ipc = []
        peaks = []
        samples = 0
        worker = None

        def exchange(_, action, **data):
            before = time.perf_counter()
            worker.stdin.write(json.dumps({"action": action, **data}) + "\n")
            worker.stdin.flush()
            if not select.select([worker.stdout], [], [], 4)[0]:
                raise TimeoutError("O fixture IPC não respondeu.")
            response = json.loads(worker.stdout.readline())["result"]
            ipc.append((time.perf_counter() - before) * 1000)
            return response

        try:
            if scenario == "monitor":
                worker = subprocess.Popen([sys.executable, "-m", "ctsm.benchmark", "--fixture", str(root)],
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
                exchange(root, "ping")
                ipc.clear()
            cpu_start = sum(process.cpu_times()[:2])
            started = time.monotonic()
            with patch.object(supervisor, "request", new=exchange):
                for tick in range(seconds):
                    if worker and tick % 2 == 0:
                        before = time.perf_counter()
                        result = poller.poll({})
                        latencies.append((time.perf_counter() - before) * 1000)
                        samples += result["sample"] is not None
                    peaks.append(process.memory_info().rss)
                    time.sleep(max(0, started + tick + 1 - time.monotonic()))
            return {"modo": scenario, "duracao_s": seconds, "rss_max_mib": round(max(peaks) / 1024**2, 2),
                    "cpu_media_percentual_um_nucleo": round((sum(process.cpu_times()[:2]) - cpu_start)
                                                           / (time.monotonic() - started) * 100, 3),
                    "poll": len(latencies), "amostras": samples,
                    "poll_mediana_ms": round(statistics.median(latencies), 3) if latencies else None,
                    "ipc_mediana_ms": round(statistics.median(ipc), 3) if ipc else None}
        finally:
            if worker:
                worker.stdin.close()
                worker.stdout.close()
                try:
                    worker.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    worker.kill()
                    worker.wait()


def benchmark_inventory():
    with tempfile.TemporaryDirectory(prefix="ctsm-bench-mods-") as directory:
        root = Path(directory)
        mods = root / "mods"
        mods.mkdir()
        for index in range(120):
            with zipfile.ZipFile(mods / f"fixture-{index}.jar", "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("fabric.mod.json", json.dumps({"id": f"fixture{index}", "version": "1.0.0",
                                                               "depends": {"minecraft": ">=1.21 <1.22"}}))
        env = {**os.environ, "XDG_STATE_HOME": str(root / "state")}
        with subprocess.Popen([sys.executable, "-m", "ctsm.desktop_bridge", str(root), "--actions"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env) as worker:
            results = []
            try:
                for _ in range(15):
                    before = time.perf_counter()
                    worker.stdin.write('{"action":"inventory","data":{"version":"1.21"}}\n')
                    worker.stdin.flush()
                    if not select.select([worker.stdout], [], [], 4)[0]:
                        raise TimeoutError("O inventário não respondeu.")
                    assert len(json.loads(worker.stdout.readline())["result"]) == 120
                    results.append((time.perf_counter() - before) * 1000)
            finally:
                worker.stdin.close()
                try:
                    worker.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    worker.kill()
                    worker.wait()
        return {"modo": "mods", "consultas": len(results), "jars": 120,
                "consultas_repetidas_mediana_ms": round(statistics.median(results[1:]), 3)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--mode", choices=("idle", "monitor", "mods"), default="monitor")
    parser.add_argument("--fixture", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.fixture:
        fixture(args.fixture)
    elif args.mode == "mods":
        print(json.dumps(benchmark_inventory()))
    elif args.seconds < 3:
        parser.error("A duração mínima é 3 segundos.")
    else:
        print(json.dumps(benchmark(args.seconds, args.mode)))


if __name__ == "__main__":
    main()
