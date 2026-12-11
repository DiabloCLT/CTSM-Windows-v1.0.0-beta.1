"""Smoke tests that run where the desktop and local socket are available."""
import importlib.util
import json
import select
import time
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class Runtime(unittest.TestCase):
    def test_unix_listener(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            with tempfile.TemporaryDirectory() as directory:
                address = str(Path(directory) / "socket")
                try:
                    listener.bind(address)
                except PermissionError as exc:
                    self.skipTest(f"Sandbox bloqueia bind Unix: {exc}")
                listener.listen(1)
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.connect(address)
                    server, _ = listener.accept()
                    with server:
                        client.sendall(b"ok")
                        self.assertEqual(server.recv(2), b"ok")

    def test_supervisor_recovers_process_and_console(self):
        from ctsm import core, supervisor

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / "state"
            env = {**os.environ, "HOME": directory, "XDG_STATE_HOME": str(state),
                   "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
            executable = root / "java"
            executable.write_text("""#!/usr/bin/env python3
from pathlib import Path
import sys
import time

print('[00:00:01] [Server thread/INFO]: Done (1.0s)!', flush=True)
print('[00:00:02] [Server thread/INFO]: Testador joined the game', flush=True)
for line in sys.stdin:
    if line.strip() == 'stop':
        print('[00:00:03] [Server thread/INFO]: Stopping server', flush=True)
        time.sleep(1)
        Path('level.dat').write_text('mundo salvo')
        break
    print(line.strip(), flush=True)
""")
            executable.chmod(0o700)
            (root / "server.jar").touch()
            isolated_state = patch.object(core, "STATE", state / "ct-server-manager")
            isolated_state.start()
            self.addCleanup(isolated_state.stop)
            profile = core.profile(root)
            (profile / "settings.json").write_text(json.dumps(
                {"java": str(executable), "jvm": [], "playit_auto": False}))

            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                try:
                    listener.bind(supervisor.endpoint(root) + "-test")
                    sockets = os.geteuid() != 0
                except PermissionError:
                    sockets = False

            def boot():
                args = (["-m", "ctsm.supervisor"] if sockets else
                        [str(Path(__file__).with_name("supervisor_transport.py").resolve())])
                process = subprocess.Popen([sys.executable, *args, str(root)], env=env,
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE)
                self.addCleanup(process.stdout.close)
                self.addCleanup(process.stdin.close)
                self.addCleanup(process.wait)
                self.addCleanup(lambda: process.kill() if process.poll() is None else None)
                until(lambda: call(process, "ping"))
                return process

            def call(process, action, **data):
                if sockets:
                    return supervisor.request(root, action, **data)
                process.stdin.write(json.dumps({"action": action, **data}).encode() + b"\n")
                process.stdin.flush()
                self.assertTrue(select.select([process.stdout], [], [], 3)[0])
                response = json.loads(process.stdout.readline())
                if "error" in response:
                    raise RuntimeError(response["error"])
                return response["result"]

            def until(check):
                deadline = time.monotonic() + 6
                while time.monotonic() < deadline:
                    try:
                        if result := check():
                            return result
                    except (ConnectionRefusedError, ConnectionResetError):
                        pass
                    time.sleep(.03)
                self.fail("Tempo limite aguardando supervisor ou Java")

            def online(process):
                snapshot = call(process, "snapshot")
                if snapshot["state"] == "online" and snapshot["players"] == ["Testador"]:
                    return snapshot

            process = boot()
            pid = call(process, "start")
            try:
                first = until(lambda: online(process))
                process.kill()
                process.wait(timeout=3)
                os.kill(pid, 0)
                process = boot()
                recovered = until(lambda: online(process))
                self.assertEqual(recovered["pid"], pid)
                self.assertTrue(recovered["managed"])
                self.assertNotEqual(recovered["stream"], first["stream"])
                reset = call(process, "snapshot", since=9000, stream=first["stream"])
                self.assertTrue(any("Done" in line for _, line in reset["lines"]))
                with self.assertRaisesRegex(RuntimeError, "já está em execução"):
                    call(process, "start")
                call(process, "command", command="console recuperado")
                until(lambda: any(line == "console recuperado"
                                  for _, line in call(process, "snapshot")["lines"]))

                process.terminate()
                process.wait(timeout=3)
                process = boot()
                self.assertEqual(until(lambda: online(process))["pid"], pid)
                call(process, "stop")
                self.assertEqual(call(process, "snapshot")["state"], "desligando")
                # A gravação precisa terminar mesmo com o supervisor fora do ar.
                process.kill()
                process.wait(timeout=3)
                process = boot()
                until(lambda: call(process, "snapshot")["state"] == "offline")
                self.assertEqual((root / "level.dat").read_text(), "mundo salvo")
            finally:
                from ctsm.java_process import JavaProcess

                if java := JavaProcess.recover(profile):
                    java.command("stop")
                    java.wait(timeout=5)

    @unittest.skipUnless(importlib.util.find_spec("PySide6") and importlib.util.find_spec("pyqtgraph"),
                         "PySide6 e PyQtGraph indisponíveis")
    def test_qt_pages_offscreen(self):
        with tempfile.TemporaryDirectory() as directory:
            code = """
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from ctsm.ui import Window
from ctsm.widgets import apply_theme
app = QApplication([])
apply_theme(app)
with patch.object(Window, 'poll', lambda self: None):
    window = Window(Path.cwd())
    window.show()
    app.processEvents()
    assert window.card_columns == 6 and not window.compact
    window.resize(760, 520)
    app.processEvents()
    assert window.card_columns == 3 and window.compact
    assert all(not control.icon().isNull() for control in window.nav.values())
    window.samples.extend([
        {"time": 100, "cpu": 30, "ram": 40, "tps": 19},
        {"time": 101, "cpu": 32, "ram": 42, "tps": None},
    ])
    window.render_telemetry()
    cpu_times, cpu_values = window.dashboard_plots["cpu"][0].getData()
    assert cpu_times.tolist() == [-1, 0]
    assert cpu_values.tolist() == [30, 32]
    tps_curve, tps_label = window.dashboard_plots["tps"]
    assert tps_curve.getData()[1][0] == 19
    assert tps_curve.getData()[1][1] != tps_curve.getData()[1][1]
    assert tps_label.text() == "Indisponível"
    window.samples.popleft()
    window.render_telemetry()
    assert tps_curve.getData()[1] is None
    window.samples.clear()
    for route in window.routes:
        window.navigate(route)
    QTimer.singleShot(300, app.quit)
    app.exec()
    window.pool.waitForDone(4000)
assert len(window.pages) == 9
"""
            run = subprocess.run([sys.executable, "-c", code], cwd=directory, timeout=15,
                                 env={**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                                      "XDG_STATE_HOME": str(Path(directory) / "state"),
                                      "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)


if __name__ == "__main__":
    unittest.main()
