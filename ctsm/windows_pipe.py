"""Local Windows named pipes. CTSM messages use bounded message-mode frames."""
import _winapi
import hashlib
import json
import os
import time
from contextlib import contextmanager
from multiprocessing.connection import Client, PipeConnection
from threading import BoundedSemaphore, Thread

from .platform_io import msvcrt, pipe_available, pipe_peer


def address(folder, service):
    identity = hashlib.sha256(os.fsencode(os.path.normcase(str(folder.resolve())))).hexdigest()[:32]
    return rf"\\.\pipe\ctsm-{service}-{identity}"


def exchange(name, data, limit=4_000_000, timeout=3):
    with Client(name, family="AF_PIPE") as connection:
        pipe_peer(connection.fileno(), server=True)
        connection.send_bytes(json.dumps(data, ensure_ascii=False).encode())
        if not connection.poll(timeout):
            raise TimeoutError("Tempo limite aguardando resposta IPC.")
        return json.loads(connection.recv_bytes(limit))


def serve(name, route, idle=lambda: False, limit=8192, ready=lambda: None):
    slots = BoundedSemaphore(16)

    def create(first):
        return _winapi.CreateNamedPipe(
            name, _winapi.PIPE_ACCESS_DUPLEX | _winapi.FILE_FLAG_OVERLAPPED | (_winapi.FILE_FLAG_FIRST_PIPE_INSTANCE if first else 0),
            _winapi.PIPE_TYPE_MESSAGE | _winapi.PIPE_READMODE_MESSAGE | 8,  # PIPE_REJECT_REMOTE_CLIENTS
            17, 65536, 65536, 500, _winapi.NULL)

    def process(handle):
        try:
            with PipeConnection(handle) as connection:
                pipe_peer(handle, server=False)
                if connection.poll(3):
                    request = json.loads(connection.recv_bytes(limit))
                    response = route(request)
                    connection.send_bytes(json.dumps(response, ensure_ascii=False).encode())
        except (OSError, EOFError, ValueError):
            pass
        finally:
            slots.release()

    handle = create(True)
    try:
        ready()
        while not idle():
            try:
                overlapped = _winapi.ConnectNamedPipe(handle, overlapped=True)
            except OSError as exc:
                if exc.winerror != _winapi.ERROR_NO_DATA:
                    raise
                overlapped = None
            if overlapped is not None:
                try:
                    while _winapi.WaitForSingleObject(overlapped.event, 250) == _winapi.WAIT_TIMEOUT:
                        if idle():
                            return
                    _, error = overlapped.GetOverlappedResult(True)
                    if error:
                        raise OSError(0, "Falha na conexão do canal.", None, error)
                finally:
                    overlapped.cancel()
                    overlapped.GetOverlappedResult(True)
            connected, handle = handle, create(False)
            if slots.acquire(blocking=False):
                Thread(target=process, args=(connected,), daemon=True).start()
            else:
                _winapi.CloseHandle(connected)
    finally:
        _winapi.CloseHandle(handle)


class PlayitStream:
    """Byte-mode Playit protocol with the same frame reader used on Unix."""

    def __init__(self, stream):
        self.stream = stream
        self.handle = msvcrt.get_osfhandle(stream.fileno())
        self.timeout = .35

    def settimeout(self, timeout):
        self.timeout = timeout

    def sendall(self, data):
        self.stream.write(data)

    def read1(self, size):
        until = time.monotonic() + self.timeout
        while time.monotonic() < until:
            available = pipe_available(self.handle)
            if available < 0:
                return b""
            if available:
                return self.stream.read(min(available, size))
            time.sleep(.01)
        raise TimeoutError("O Playit não respondeu pelo canal local.")


@contextmanager
def playit_connection(name):
    with open(name, "r+b", buffering=0) as stream:
        pipe = PlayitStream(stream)
        pipe_peer(pipe.handle, server=True)
        yield pipe, pipe
