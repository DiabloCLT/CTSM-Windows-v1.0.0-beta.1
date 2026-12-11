"""Smoke do pacote Windows em uma cópia isolada. Executado pelo Python embarcado."""
import contextlib
import json
import subprocess
import sys
import time
import zipfile
from contextlib import ExitStack
from pathlib import Path

from PySide6.QtGui import QImage


def bridge(stack, root, lane):
    child = stack.enter_context(subprocess.Popen(
        [sys.executable, "-I", "-X", "utf8", "-u", "-m", "ctsm.bridge_boot", str(root), lane],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8",
    ))
    stack.callback(child.stdin.close)

    def call(action, **data):
        request = data if lane == "--poller" else {"action": action, "data": data}
        child.stdin.write(json.dumps(request) + "\n")
        child.stdin.flush()
        response = json.loads(child.stdout.readline())
        if "error" in response:
            raise RuntimeError(response["error"])
        return response["result"]

    assert json.loads(child.stdout.readline())["ready"]["protocol"] == 1
    return call


def wait(poll, condition, seconds=25):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        sample = poll("poll")
        if condition(sample):
            return sample
        time.sleep(.35)
    snapshot = sample["snapshot"]
    raise AssertionError(f"Tempo esgotado. Estado: {snapshot['state']}. Logs recentes: {snapshot['lines'][-15:]!r}")


def smoke(root, fabric):
    assert sys.platform == "win32" and QImage(64, 64, QImage.Format.Format_ARGB32).width() == 64
    assert root.name == "minecraft-server" and root.parent.name == "CTSM USB smoke"
    assert "server-port=39565" in (root / "server.properties").read_text(encoding="ascii")
    with ExitStack() as stack:
        act = bridge(stack, root, "--actions")
        poll = bridge(stack, root, "--poller")
        assert Path(poll("poll")["root"]) == root
        settings = act("settings")
        values = {key: item["value"] for key, item in settings["fields"].items()}
        config = {**settings["panel"], "minimum": "512M", "maximum": "1536M", "playit_auto": "false"}
        act("settings_save", values=values, baseline=values, config=config)
        fresh = bridge(stack, root, "--actions")
        assert fresh("settings")["panel"]["maximum"] == "1536M"
        assert Path(fresh("settings")["playit_local"]).is_relative_to(root.parent / "data")
        other = root.parent / "Outro servidor de teste"
        other.mkdir()
        (other / "server.jar").touch()
        (other / "server.properties").write_text("server-port=39566\n", encoding="ascii")
        assert Path(act("profile_register", root=str(other), mode="register")) == other
        entry = next(row for row in act("profiles") if Path(row["root"]) == other)
        assert Path(act("profile_resolve", id=entry["id"])) == other

        if not fabric:
            mods = root / "mods"
            mods.mkdir(exist_ok=True)
            with zipfile.ZipFile(mods / "spark-test.jar", "w") as archive:
                archive.writestr("fabric.mod.json", '{"schemaVersion":1,"id":"ctsmtst","version":"1.0"}')
            assert act("inventory")[0]["enabled"]
            act("mod_toggle", file="spark-test.jar")
            assert not act("inventory")[0]["enabled"]
            act("mod_toggle", file="spark-test.jar")

        game = agent = False
        try:
            game = True
            act("start")
            started = wait(poll, lambda s: s["snapshot"]["state"] == "online", 300 if fabric else 30)
            assert started["snapshot"]["loader"] == "Fabric"
            pid = started["snapshot"]["pid"]
            act("command", command="say CTSM-WINDOWS-SMOKE")
            act("command", command="list")
            wait(poll, lambda s: any("CTSM-WINDOWS-SMOKE" in line for _, line in s["snapshot"]["lines"]))
            def telemetry(result):
                sample = ((result.get("sample") or {}).get("server")) or {}
                return sample.get("ram", 0) > 0 and sample.get("cpu") is not None

            wait(poll, telemetry)
            assert wait(poll, lambda s: s["snapshot"]["players"] == [])["snapshot"]["players"] == []
            if not fabric:
                act("command", command="spark tps")
                assert wait(poll, lambda s: s["snapshot"]["tps"] == 20)["snapshot"]["tps"] == 20

            act("restart", confirmed=True)
            wait(poll, lambda s: s["snapshot"]["state"] == "online" and s["snapshot"]["pid"] != pid,
                 180 if fabric else 30)
            act("stop")
            wait(poll, lambda s: s["snapshot"]["state"] == "offline", 90)
            game = False
            assert (root / "world" / "level.dat").stat().st_size > 0

            act("backup")
            wait(poll, lambda s: any("Backup concluído" in event for event in s["snapshot"]["events"]), 90)
            act("backup_verify", file=act("backups")["files"][0]["name"])

            agent = True
            act("start_agent")
            wait(poll, lambda s: s["snapshot"]["agent"] == "Aguardando credencial", 60)
            act("stop_agent")
            wait(poll, lambda s: s["snapshot"]["agent"] == "Parado", 30)
            agent = False
        finally:
            if agent:
                with contextlib.suppress(RuntimeError):
                    act("stop_agent")
            if game:
                with contextlib.suppress(RuntimeError):
                    act("stop")
    print("Smoke Windows concluído com Fabric oficial." if fabric else "Smoke Windows concluído com servidor simulado em Java.")


if __name__ == "__main__":
    smoke(Path(sys.argv[1]).resolve(strict=True), "--fabric" in sys.argv[2:])
