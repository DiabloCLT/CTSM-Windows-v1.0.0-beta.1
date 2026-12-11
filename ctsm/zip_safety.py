"""Leitura ZIP com orçamento compartilhado de descompactação."""
from copy import copy
import zipfile

CHUNK = 64 * 1024


class ZipBudget:
    def __init__(self, total):
        self.remaining = total

    def chunks(self, archive, entry, per_file):
        limit = min(per_file, self.remaining)
        if entry.file_size > limit:
            raise ValueError("ZIP excede o limite de descompactação.")
        if entry.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
            raise ValueError("Método de compressão ZIP não suportado.")
        # ZipExtFile corta a saída no tamanho declarado. Leia até o limite real
        # mais um byte para detectar também tamanhos declarados incorretamente.
        member = copy(entry)
        member.file_size = limit + 1
        size = 0
        with archive.open(member) as source:
            while True:
                requested = min(CHUNK, limit - size + 1)
                try:
                    chunk = source.read1(requested)
                except (zipfile.BadZipFile, EOFError):
                    self.remaining = max(0, self.remaining - CHUNK)
                    raise
                if not chunk:
                    break
                size += len(chunk)
                self.remaining = max(0, self.remaining - len(chunk))
                if size > limit or size > entry.file_size:
                    raise ValueError("ZIP excede o limite ou declara tamanho incorreto.")
                yield chunk
        if size != entry.file_size:
            raise ValueError("Tamanho descompactado do ZIP não confere.")

    def read(self, archive, entry, per_file):
        return b"".join(self.chunks(archive, entry, per_file))
