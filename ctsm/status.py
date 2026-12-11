"""Consulta opcional do status Minecraft em loopback para processos externos."""
import json
import socket
import struct
from pathlib import Path

from .core import properties


def varint(value: int) -> bytes:
    value &= 0xFFFFFFFF
    result = bytearray()
    while value >= 128:
        result.append((value & 127) | 128)
        value >>= 7
    result.append(value)
    return bytes(result)


def read_varint(stream) -> int:
    result = 0
    for shift in range(0, 35, 7):
        raw = stream.read(1)
        if not raw:
            raise EOFError("Resposta de status incompleta.")
        result |= (raw[0] & 127) << shift
        if raw[0] < 128:
            return result
    raise ValueError("VarInt inválido.")


def packet(data: bytes) -> bytes:
    return varint(len(data)) + data


def read_response(stream) -> dict:
    length = read_varint(stream)
    if not 2 <= length <= 65536:
        raise ValueError("Tamanho do pacote inválido.")
    if read_varint(stream) != 0:
        raise ValueError("Pacote de status inesperado.")
    size = read_varint(stream)
    if size > length or size > 65000:
        raise ValueError("Payload de status inválido.")
    raw = stream.read(size)
    if len(raw) != size:
        raise EOFError("JSON de status incompleto.")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("JSON de status inválido.")
    return data


def probe(root: Path) -> dict:
    config = properties(root / "server.properties")
    host = config.get("server-ip", "").strip() or "127.0.0.1"
    if host not in {"127.0.0.1", "::1", "localhost", "0.0.0.0", "::"}:
        return {}
    host = ("::1" if host in {"::1", "::"} else "127.0.0.1")
    port = int(config.get("server-port", 25565))
    if not 1 <= port <= 65535 or config.get("enable-status", "true") == "false":
        return {}
    address = host.encode()
    handshake = b"\x00" + varint(-1) + packet(address) + struct.pack(">H", port) + b"\x01"
    with socket.create_connection((host, port), timeout=.5) as connection:
        connection.sendall(packet(handshake) + b"\x01\x00")
        with connection.makefile("rb") as stream:
            data = read_response(stream)
    players = data.get("players") or {}
    if not isinstance(players, dict):
        return {}
    online = players.get("online")
    if type(online) is not int or online < 0:
        return {}
    records = players.get("sample") or []
    names = [] if not isinstance(records, list) else sorted({
        item["name"] for item in records if isinstance(item, dict) and isinstance(item.get("name"), str)
        and 0 < len(item["name"]) <= 16})
    return {"count": online, "sample": names}
