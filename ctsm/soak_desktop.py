"""Modo opt-in para medir um Tauri/WebKit real com uma ponte descartável."""
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import psutil


def check_display():
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
    wayland = os.environ.get("WAYLAND_DISPLAY")
    display = os.environ.get("DISPLAY", "")
    paths = [runtime / wayland] if wayland else []
    if display.startswith(":"):
        paths.append(Path("/tmp/.X11-unix") / ("X" + display[1:].split(".")[0]))
    for path in paths:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(.5)
                client.connect(str(path))
            return
        except OSError:
            continue
    raise OSError("Nenhum socket gráfico Wayland/X11 acessível.")


def bridge(root):
    """Simula somente leituras para medir o WebView nativo."""
    from . import BRIDGE_PROTOCOL, __version__
    print(json.dumps({"ready": {"protocol": BRIDGE_PROTOCOL, "version": __version__}}), flush=True)
    started = time.monotonic()
    for line in sys.stdin:
        request = json.loads(line)
        action = request.get("action")
        if action == "mod_count":
            response = {"result": 0}
        elif action is None:
            uptime = int(time.monotonic() - started)
            snapshot = {"state": "online", "pid": 123, "stream": "native-fixture", "managed": True,
                        "backup": False, "lines": [], "events": [], "players": [], "uptime": uptime,
                        "version": "fixture", "loader": "Fabric", "tps": 19.5, "mspt": 30,
                        "agent": "Parado", "playit_addresses": [], "playit_logs": [], "player_metrics": {}}
            sample = None if request.get("hidden") else {
                "time": time.time(), "cpu": 10, "ram": 25, "used": 1024**3, "available": 3 * 1024**3,
                "cores": [10], "temperatures": {}, "mhz": None, "swap": 0, "swap_total": 0, "disk": 1024**3,
                "server": {"cpu": uptime % 25, "ram": 512 * 1024**2, "identity": "native-java-fixture"},
            }
            response = {"result": {"root": root, "name": "Perfil descartável", "snapshot": snapshot,
                                   "sample": sample, "address": "", "identity": "native-java-fixture"}}
        else:
            response = {"error": "A sessão de benchmark usa dados descartáveis e aceita apenas telemetria."}
        print(json.dumps(response), flush=True)


class Desktop:
    def __init__(self, binary, temp, root, log):
        check_display()
        repo = temp / "tauri-fixture"
        shim = repo / ".venv/bin/python"
        shim.parent.mkdir(parents=True)
        source = Path(__file__).resolve().parents[1]
        shim.write_text(f"#!{sys.executable}\n"
                        f"import sys\nsys.path.insert(0, {str(source)!r})\n"
                        f"from ctsm.soak_desktop import bridge\nbridge({str(root)!r})\n")
        shim.chmod(0o700)
        env = {**os.environ, "CTSM_REPO": str(repo),
               **{f"XDG_{kind}_HOME": str(temp / kind.lower()) for kind in ("STATE", "DATA", "CONFIG", "CACHE")}}
        self.child = subprocess.Popen([str(binary.resolve(strict=True)), str(root)], env=env,
                                      stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        self.process = psutil.Process(self.child.pid)
        self.seen = set()
        self.previous = None

    def webview_processes(self):
        children = self.process.children(recursive=True)
        self.seen.update(children)
        self.seen = {child for child in self.seen if child.is_running()}
        webview = []
        for child in children:
            try:
                if "webkit" in child.name().lower():
                    webview.append(child)
            except psutil.NoSuchProcess:
                continue
        return webview

    def close(self):
        try:
            self.seen.update(self.process.children(recursive=True))
        except psutil.NoSuchProcess:
            pass
        if self.child.poll() is None:
            self.child.terminate()
            try:
                self.child.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait()
        for child in self.seen:
            try:
                child.terminate()
            except psutil.NoSuchProcess:
                pass
        _, remaining = psutil.wait_procs(self.seen, timeout=2)
        for child in remaining:
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass
