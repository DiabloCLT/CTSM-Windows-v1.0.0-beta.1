"""Initialize the desktop protocol before importing application dependencies."""
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import stat
import sys
import traceback

from . import BRIDGE_PROTOCOL, __version__
from .platform_io import PORTABLE, WINDOWS, ordinary_file, private


class PrivateLog(RotatingFileHandler):
    def _open(self):
        if WINDOWS:
            path = Path(self.baseFilename)
            if (path.exists() or path.is_symlink()) and not ordinary_file(path):
                raise PermissionError("Arquivo de log inválido.")
            return super()._open()

        def private_open(path, flags):
            fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            attributes = os.fstat(fd)
            if not stat.S_ISREG(attributes.st_mode) or attributes.st_nlink != 1 or attributes.st_uid != os.getuid():
                os.close(fd)
                raise PermissionError()
            os.fchmod(fd, 0o600)
            return fd
        return open(self.baseFilename, self.mode, encoding=self.encoding, opener=private_open)


def main():
    with os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1) as wire:
        with open(os.devnull, "wb") as sink:
            os.dup2(sink.fileno(), 1)
            os.dup2(sink.fileno(), 2)
        logger = logging.getLogger("ctsm.bridge_boot")
        logger.propagate = False
        phase = "log"
        try:
            state = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
            directory = PORTABLE / "data" if WINDOWS else state / "ct-server-manager"
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not private(directory):
                raise PermissionError()
            log = directory / f"bridge-{sys.argv[-1].removeprefix('--')}.log"
            if sys.argv[-1] not in {"--actions", "--poller"}:
                raise ValueError()
            handler = PrivateLog(log, maxBytes=128_000, backupCount=2, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            logger.addHandler(handler)
            phase = "import"
            from . import desktop_bridge
            phase = "startup"
            desktop_bridge.main(wire=wire, ready={"protocol": BRIDGE_PROTOCOL, "version": __version__}, logger=logger)
        except Exception as exc:
            log_failure(logger, phase, exc)
            try:
                print(json.dumps({"boot_error": phase}), file=wire, flush=True)
            except BrokenPipeError:
                pass
            return 1
    return 0


def log_failure(logger, phase, exc):
    frames = " > ".join(f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}"
                        for frame in traceback.extract_tb(exc.__traceback__)[-8:])
    logger.error("phase=%s type=%s errno=%s frames=%s", phase, type(exc).__name__,
                 getattr(exc, "errno", None), frames)


if __name__ == "__main__":
    sys.exit(main())
