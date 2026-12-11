"""Executa o handler de produção via stdio quando o sandbox bloqueia sockets."""
import io
import os
import struct
import sys
from pathlib import Path
from types import SimpleNamespace

from ctsm.supervisor import Handler, Manager


manager = Manager(Path(sys.argv[1]))
for raw in sys.stdin.buffer:
    handler = Handler.__new__(Handler)
    handler.request = SimpleNamespace(settimeout=lambda _: None,
                                      getsockopt=lambda *_: struct.pack("3i", 1, os.getuid(), 1))
    handler.server = SimpleNamespace(manager=manager)
    handler.rfile = io.BytesIO(raw)
    handler.wfile = sys.stdout.buffer
    handler.handle()
    sys.stdout.buffer.flush()
