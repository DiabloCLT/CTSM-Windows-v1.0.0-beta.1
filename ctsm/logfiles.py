"""Segmentos recentes, separados de arquivos históricos de versões anteriores."""
import logging
import os
import re
import select
import signal
import subprocess
import sys
import time
from pathlib import Path

from .platform_io import BACKGROUND, WINDOWS, readable_pipe, share_read


def rotate(path, count):
    for index in range(count, 0, -1):
        previous = path if index == 1 else path.with_name(f"{path.name}.{index - 1}")
        try:
            previous.replace(path.with_name(f"{path.name}.{index}"))
        except FileNotFoundError:
            pass


def agent_log_chunks(raw, pending, discard):
    """Persist complete agent lines only so credentials split across reads stay filtered."""
    marker = re.compile(rb"claim|secret|token|password|authorization|bearer|api[_-]?key", re.I)
    buffer = pending + raw
    lines = buffer.split(b"\n")
    pending = lines.pop()
    safe = []
    for line in lines:
        if discard or len(line) > 8192 or marker.search(line):
            safe.append(b"[linha de autenticacao do Playit omitida]\n")
        else:
            safe.append(line + b"\n")
        discard = False
    if len(pending) > 8192:
        pending = b""
        discard = True
    return b"".join(safe), pending, discard


def capture(process, path, config, prepared=False, agent=False):
    limit = config["log_mib"] * 1024**2
    count = config["log_segments"]
    output = None
    size = 0
    retry_at = 0
    next_check = 0
    drain_until = None
    pending = b""
    discard = False
    try:
        with process.stdout as pipe:
            while True:
                now = time.monotonic()
                if now >= next_check:
                    next_check = now + .25
                    if drain_until is None and process.poll() is not None:
                        drain_until = now + .5
                if drain_until is not None and now >= drain_until:
                    break
                amount = 65536
                if WINDOWS:
                    available = readable_pipe(pipe)
                    if available < 0:
                        break
                    if not available:
                        time.sleep(.025)
                        continue
                    amount = min(amount, available)
                elif not select.select([pipe], [], [], .25)[0]:
                    if process.poll() is not None:
                        break
                    continue
                raw = os.read(pipe.fileno(), amount)
                if not raw:
                    break
                if agent:
                    raw, pending, discard = agent_log_chunks(raw, pending, discard)
                    if not raw:
                        continue
                if time.monotonic() < retry_at:
                    continue
                try:
                    if not prepared or size + len(raw) > limit:
                        if output is not None:
                            output.close()
                            output = None
                        rotate(path, count)
                        size = 0
                        prepared = True
                    if output is None:
                        output = path.open("ab", buffering=0)
                    size += output.write(raw)
                except OSError:
                    # Drenar o pipe mantém o servidor responsivo quando o log falha.
                    if output is not None:
                        output.close()
                        output = None
                    retry_at = time.monotonic() + 5
    finally:
        if output is not None:
            output.close()


def follow(path, process, recovered=False):
    """Segue rotações por inode e limita o replay após reconexão."""
    stream = None
    replay_until = 0
    position = 0
    inode = None
    unavailable = False
    try:
        while True:
            try:
                if stream is None:
                    stream = share_read(path)
                    fileinfo = os.fstat(stream.fileno())
                    current_inode = fileinfo.st_dev, fileinfo.st_ino
                    if inode == current_inode and fileinfo.st_size >= position:
                        stream.seek(position)
                    elif inode is not None:
                        position = replay_until = 0
                    inode = current_inode
                    if recovered:
                        replay_until = os.fstat(stream.fileno()).st_size
                        offset = max(0, replay_until - 512_000)
                        stream.seek(offset)
                        if offset:
                            stream.readline(65536)
                        recovered = False
                offset = stream.tell()
                raw = stream.readline(65536)
                stat = os.fstat(stream.fileno())
                try:
                    current = path.stat()
                except FileNotFoundError:
                    current = stat
                rotated = (stat.st_dev, stat.st_ino) != (current.st_dev, current.st_ino) or current.st_size < offset
                exited = not raw and process.poll() is not None
                if raw and (raw.endswith(b"\n") or len(raw) == 65536 or rotated or process.poll() is not None):
                    position = stream.tell()
                    unavailable = False
                    yield raw, offset < replay_until
                    continue
                if rotated:
                    stream.close()
                    stream = None
                    position = replay_until = 0
                    inode = None
                    continue
                if exited:
                    return
                stream.seek(offset)
            except OSError as error:
                if stream is not None:
                    stream.close()
                    stream = None
                if process.poll() is not None:
                    return
                if not unavailable and not isinstance(error, FileNotFoundError):
                    logging.getLogger(__name__).warning("Console temporariamente indisponível: %s", error)
                    unavailable = True
                time.sleep(.5)
                continue
            time.sleep(.1)
    finally:
        if stream is not None:
            stream.close()


def run_agent(path, config, cwd, args):
    process = None
    pending = None

    def forward(signum, _):
        nonlocal pending
        if process is None:
            pending = signum
        elif process.poll() is None:
            process.send_signal(signum)

    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, forward)
    process = subprocess.Popen(args, cwd=cwd, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               **(BACKGROUND if WINDOWS else {}))
    if pending is not None:
        forward(pending, None)
    capture(process, path, config, agent=True)
    code = process.wait()
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    path, size, count, cwd, *args = sys.argv[1:]
    sys.exit(run_agent(Path(path), {"log_mib": int(size), "log_segments": int(count)}, cwd, args))
