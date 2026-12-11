"""Amostras sob demanda, sem bloquear o loop gráfico."""
import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import psutil

from .platform_io import BACKGROUND, WINDOWS
from .core import processes


class Monitor:
    def __init__(self):
        self.last = None
        self.gpu = {}
        self.next_gpu = 0
        self.clients = []
        self.next_clients = 0
        self.tracked = {}
        self.server_key = None
        self.next_heap = 0
        self.heap = {"heap_initial": None, "heap_max": None, "heap_committed": None}
        self.jstat = shutil.which("jstat")
        self.heap_option = "-gccapacity"
        self.next_sensors = 0
        self.sensors = None, {}
        psutil.cpu_percent(percpu=True)
        self.gpu_executable = shutil.which("nvidia-smi")

    def sample(self, root: Path, server_pid: int | None) -> dict:
        now = time.monotonic()
        per_cpu = psutil.cpu_percent(percpu=True)
        cpu = sum(per_cpu) / max(len(per_cpu), 1)
        mem = psutil.virtual_memory()
        swap = psutil.swap_memory()
        disk = psutil.disk_usage(root)
        disk_io = psutil.disk_io_counters()
        net = psutil.net_io_counters()
        counters = (disk_io.read_bytes if disk_io else None, disk_io.write_bytes if disk_io else None,
                    net.bytes_recv if net else None, net.bytes_sent if net else None)
        speeds = [None] * 4
        if self.last and now > self.last[0]:
            timestamp, previous = self.last
            speeds = [(b - a) / (now - timestamp) if a is not None and b is not None and b >= a else None
                      for a, b in zip(previous, counters)]
        self.last = now, counters
        if now >= self.next_sensors:
            self.next_sensors = now + 10
            try:
                frequency = psutil.cpu_freq()
            except OSError:
                frequency = None
            try:
                temperatures = {f"{key}/{item.label or i}": item.current
                                for key, readings in psutil.sensors_temperatures().items()
                                for i, item in enumerate(readings) if finite(item.current) is not None}
            except OSError:
                temperatures = {}
            self.sensors = finite(frequency.current) if frequency else None, temperatures
        frequency, temperatures = self.sensors
        if now >= self.next_clients:
            self.next_clients = now + 15
            self.clients = [p.pid for p in processes() if any(
                arg in {"net.minecraft.client.main.Main", "net.fabricmc.loader.impl.launch.knot.KnotClient",
                        "net.minecraft.launchwrapper.Launch"} for arg in (p.info["cmdline"] or []))
                and any(arg == "--gameDir" for arg in (p.info["cmdline"] or []))]
        if now >= self.next_gpu:
            self.gpu = self.read_gpu()
            self.next_gpu = now + (10 if self.gpu else 60)
        watched = set(self.clients)
        if server_pid is not None:
            watched.add(server_pid)
        self.tracked = {pid: proc for pid, proc in self.tracked.items() if pid in watched}
        server = self.usage([server_pid] if server_pid is not None else [])
        java = self.tracked.get(server_pid)
        if server is not None and java is not None:
            server.update(self.heap_usage(java, now))
            server["identity"] = f"{java.pid}:{java.create_time()}"
        else:
            self.server_key = None
        clients = self.usage(self.clients)
        return {"time": time.time(), "cpu": round(cpu, 1), "cores": per_cpu,
                "mhz": frequency, "temperatures": temperatures,
                "ram": mem.percent, "used": mem.total - mem.available, "available": mem.available,
                "swap": swap.used, "swap_total": swap.total, "disk": disk.free,
                "read": speeds[0], "write": speeds[1], "rx": speeds[2], "tx": speeds[3],
                "server": server, "client": clients, **self.gpu}

    def usage(self, pids: list[int]):
        cpu = ram = 0
        found = False
        has_cpu = True
        for pid in pids:
            try:
                proc = self.tracked.get(pid)
                primed = proc is not None and proc.is_running()
                if not primed:
                    proc = self.tracked[pid] = psutil.Process(pid)
                with proc.oneshot():
                    if proc.status() == psutil.STATUS_ZOMBIE:
                        self.tracked.pop(pid, None)
                        continue
                    cpu += proc.cpu_percent() / (psutil.cpu_count() or 1)
                    ram += proc.memory_info().rss
                has_cpu = has_cpu and primed
                found = True
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                self.tracked.pop(pid, None)
        return {"cpu": round(cpu, 1) if has_cpu else None, "ram": ram} if found else None

    def heap_usage(self, process, now):
        key = process.pid, process.create_time()
        if key != self.server_key:
            self.server_key = key
            self.next_heap = 0
            self.heap_option = "-gccapacity"
            self.heap = {"heap_initial": None, "heap_max": None, "heap_committed": None}
        if now >= self.next_heap:
            self.next_heap = now + 120
            self.heap["heap_committed"] = None
            try:
                args = process.cmdline()
                if "-jar" not in args or Path(args[0]).stem.lower() != "java":
                    return self.heap
                flags = args[1:args.index("-jar")]
                for name, prefix, alternate in (("heap_initial", "-Xms", "-XX:InitialHeapSize="),
                                                ("heap_max", "-Xmx", "-XX:MaxHeapSize=")):
                    self.heap[name] = heap_flag(flags, prefix, alternate)
                unsupported = {"-XX:+UseZGC", "-XX:+UseShenandoahGC", "-XX:+UseEpsilonGC",
                               "-XX:-UsePerfData", "-XX:+PerfDisableSharedMem"}
                if not (unsupported & set(flags)):
                    tool = self.jvm_tool(process)
                    if tool:
                        output = subprocess.check_output([tool, self.heap_option, str(process.pid)],
                                                         stderr=subprocess.DEVNULL, timeout=.75, text=True,
                                                         encoding="utf-8", errors="replace",
                                                         env={**os.environ, "LC_ALL": "C"},
                                                         **(BACKGROUND if WINDOWS else {}))
                        if process.is_running():
                            self.heap["heap_committed"] = committed_heap(output)
                            if self.heap["heap_committed"] is not None:
                                self.next_heap = now + 30
                            elif self.heap_option == "-gccapacity":
                                self.heap_option = "-gc"
            except (psutil.Error, OSError, subprocess.SubprocessError):
                pass
        return self.heap

    def jvm_tool(self, process):
        try:
            sibling = Path(process.exe()).with_name("jstat.exe" if WINDOWS else "jstat").resolve(strict=True)
            if WINDOWS:
                return str(sibling) if sibling.is_file() else None
            system_owner = Path("/").stat().st_uid
            if sibling.is_file() and os.access(sibling, os.X_OK) and all(
                path.stat().st_uid == system_owner and not path.stat().st_mode & 0o022
                for path in (sibling, *sibling.parents)
            ):
                return str(sibling)
        except (psutil.Error, OSError):
            pass
        return self.jstat

    def read_gpu(self):
        if not self.gpu_executable:
            return {}
        try:
            raw = subprocess.check_output(
                [self.gpu_executable, "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
                 "--format=csv,noheader,nounits"], stderr=subprocess.DEVNULL, timeout=2, text=True, **(BACKGROUND if WINDOWS else {}))
            def number(value):
                try:
                    return finite(float(value))
                except ValueError:
                    return None
            return dict(zip(("gpu", "vram", "vram_total", "gpu_temp"), map(number, raw.splitlines()[0].split(","))))
        except (OSError, subprocess.SubprocessError, IndexError):
            return {}


def finite(value):
    return value if type(value) in (float, int) and math.isfinite(value) else None


def heap_flag(flags, *prefixes):
    for flag in reversed(flags):
        if prefix := next((prefix for prefix in prefixes if flag.startswith(prefix)), None):
            match = re.fullmatch(r"([0-9]{1,16})([kKmMgG]?)", flag[len(prefix):])
            if match:
                value, unit = match.groups()
                return int(value) * {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3}[unit.lower()]
            break
    return None


def committed_heap(output):
    headings = None
    for line in output.splitlines():
        columns = line.split()
        if {"NGC", "OGC"} <= set(columns):
            headings = columns, ("NGC", "OGC")
        elif {"S0C", "S1C", "EC", "OC"} <= set(columns):
            headings = columns, ("S0C", "S1C", "EC", "OC")
        elif headings and len(headings[0]) == len(columns):
            row = dict(zip(headings[0], columns))
            try:
                parts = [float(row[key].replace(",", ".")) for key in headings[1]]
            except ValueError:
                continue
            if all(math.isfinite(value) and 0 <= value < 2**44 for value in parts) and sum(parts) > 0:
                return int(sum(parts) * 1024)
    return None
