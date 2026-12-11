"""Inventário Fabric e downloads verificados pelo hash oficial do Modrinth."""
import collections
import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path

from .platform_io import WINDOWS, commit_new, linked
from .core import profile, child, copy_backup, offline
from .fabric_versions import matches, minecraft_version
from .zip_safety import ZipBudget

BASE = "https://api.modrinth.com/v2"
HEADERS = {"User-Agent": "DiabloCT/CT-Server-Manager (desktop local)"}
LIMIT = 128 * 1024 * 1024


MOD_ID = re.compile(r"[a-z][a-z0-9_-]{0,63}")


@contextmanager
def bounded_jar(source):
    if isinstance(source, Path):
        with source.open("rb") as stream, bounded_jar(stream) as archive:
            yield archive
        return
    # Check ZIP64 metadata before ZipFile allocates and parses the central directory.
    end = zipfile._EndRecData(source)
    if end is None:
        raise zipfile.BadZipFile("JAR inválido.")
    if end[zipfile._ECD_SIZE] > 8 * 1024**2 or end[zipfile._ECD_ENTRIES_TOTAL] > 50_000:
        raise ValueError("Índice do JAR excede o limite.")
    with zipfile.ZipFile(source) as archive:
        if len(archive.infolist()) > 50_000:
            raise ValueError("Índice do JAR excede o limite.")
        if len(archive.NameToInfo) != len(archive.infolist()):
            raise ValueError("JAR contém entradas duplicadas.")
        yield archive


def metadata(archive: zipfile.ZipFile, budget: ZipBudget) -> dict:
    try:
        info = archive.getinfo("fabric.mod.json")
    except KeyError:
        return {}
    data = json.loads(budget.read(archive, info, 1_000_000))
    if (not isinstance(data, dict) or not isinstance(data.get("id"), str)
            or not MOD_ID.fullmatch(data["id"])
            or ("version" in data and (not isinstance(data["version"], str) or len(data["version"]) > 256))):
        raise ValueError("Metadados Fabric inválidos.")
    for key in ("name", "description", "environment"):
        if key in data and not isinstance(data[key], str):
            raise ValueError(f"Campo Fabric inválido: {key}.")
    for key in ("depends", "breaks", "conflicts"):
        group = data.get(key, {})
        if not isinstance(group, dict) or len(group) > 512 or any(
            not MOD_ID.fullmatch(mod) or not (
                isinstance(pred, str) and len(pred) <= 256
                or isinstance(pred, list) and 0 < len(pred) <= 32
                and all(isinstance(item, str) and len(item) <= 256 for item in pred)
            ) for mod, pred in group.items()
        ):
            raise ValueError(f"Restrições Fabric inválidas: {key}.")
    provides = data.get("provides", [])
    jars = data.get("jars", [])
    if (not isinstance(provides, list) or len(provides) > 512
            or any(not isinstance(item, str) or not MOD_ID.fullmatch(item) for item in provides)
            or not isinstance(jars, list) or len(jars) > 512
            or any(not isinstance(item, dict) or not isinstance(item.get("file"), str) for item in jars)):
        raise ValueError("Entradas internas do Fabric inválidas.")
    return data


def identifiers(data: dict):
    if data.get("environment") == "client":
        return {}
    return {key: data.get("version") for key in [data.get("id"), *data.get("provides", [])] if key}


def read_archive(path: Path):
    budget = ZipBudget(32 * 1024 * 1024)
    with bounded_jar(path) as archive:
        data = metadata(archive, budget)
        found = identifiers(data)
        incomplete = False
        seen = set()
        for entry in data.get("jars", []):
            try:
                info = archive.getinfo(entry["file"])
                if info.filename in seen:
                    continue
                seen.add(info.filename)
                if info.file_size <= min(budget.remaining, 8 * 1024 * 1024):
                    with bounded_jar(io.BytesIO(budget.read(archive, info, 8 * 1024 * 1024))) as nested:
                        found.update(identifiers(metadata(nested, budget)))
                else:
                    incomplete = True
            except (KeyError, TypeError, ValueError, zipfile.BadZipFile, EOFError, RuntimeError, zlib.error):
                incomplete = True
        if incomplete:
            data["incomplete_jars"] = True
        return data, found


def profile_versions(root: Path, minecraft: str | None = None):
    loader = None
    versions = list((root / ".fabric/server").glob("fabric-loader-server-*-minecraft-*.jar"))
    if len(versions) == 1:
        loader, cached = versions[0].stem.removeprefix("fabric-loader-server-").split("-minecraft-", 1)
        minecraft = minecraft or cached
    return {"minecraft": [minecraft_version(minecraft)], "fabricloader": [loader], "java": [None]}


def dependency_diagnostics(row: dict, provided: dict) -> tuple:
    depends = row.get("depends", {})
    missing = sorted(set(depends) - provided.keys())
    incompatible = sorted(key for key, pred in depends.items() if key in provided and
                          all(matches(v, pred) is False for v in provided[key]))
    conflicts = sorted({key for group in ("breaks", "conflicts") for key, pred in row.get(group, {}).items()
                        if any(matches(v, pred) is True for v in provided.get(key, []))})
    return missing, incompatible, conflicts


def inventory(root: Path, minecraft: str | None = None) -> list[dict]:
    rows = []
    provided = profile_versions(root, minecraft if isinstance(minecraft, str) and len(minecraft) <= 128 else None)
    used = collections.Counter()
    for path in sorted((root / "mods").glob("*.jar*")):
        if linked(path) or not path.is_file() or not path.name.endswith((".jar", ".jar.disabled")):
            continue
        enabled = path.name.endswith(".jar")
        try:
            data, bundled = read_archive(path)
            if enabled and data.get("id") and data.get("environment") != "client":
                used[data["id"]] += 1
                for key, value in bundled.items():
                    provided.setdefault(key, []).append(value)
        except (OSError, KeyError, TypeError, ValueError, zipfile.BadZipFile, EOFError, RuntimeError, zlib.error) as exc:
            data, bundled = {"error": str(exc)}, {}
        try:
            size = path.stat().st_size
        except FileNotFoundError:
            continue
        fields = {key: data[key] for key in
                  ("id", "name", "description", "version", "authors", "environment", "depends", "breaks",
                   "conflicts", "error", "incomplete_jars")
                  if key in data}
        rows.append({**fields, "file": path.name, "enabled": enabled, "size": size, "bundled": bundled,
                     "fabric": bool(data.get("id"))})
    for row in rows:
        row["hard_conflicts"], row["soft_conflicts"] = (
            sorted(key for key, predicate in row.get(group, {}).items()
                   if any(matches(version, predicate) is True for version in provided.get(key, [])))
            for group in ("breaks", "conflicts")
        )
        row["missing"], row["incompatible"], row["conflicts"] = dependency_diagnostics(row, provided)
        row["duplicate"] = used[row.get("id")] > 1
        row["warnings"] = [
            f"Compatibilidade com {key} indeterminada"
            for key, pred in row.get("depends", {}).items() if key in provided
            and not any(matches(value, pred) is True for value in provided[key])
            and any(matches(value, pred) is None for value in provided[key])
        ]
        if row.pop("incomplete_jars", False):
            row["warnings"].append("Parte dos JARs internos ficou fora da análise.")
        if row["fabric"] and not row.get("version"):
            row["warnings"].append("Versão do mod Fabric indisponível.")
        if row.get("environment") == "client":
            row["warnings"].append("Mod Fabric declarado apenas para cliente.")
    return rows


def mutate(root: Path, name: str, action: str):
    with offline(root):
        path = child(child(root, "mods"), name)
        if path.parent != root / "mods" or not name.endswith((".jar", ".jar.disabled")):
            raise ValueError("Arquivo de mod inválido.")
        if action != "remove":
            dest = path.with_name(name.removesuffix(".disabled") if name.endswith(".disabled") else name + ".disabled")
            if dest.exists():
                raise FileExistsError(dest)
        copy_backup(root, path)
        if action == "remove":
            path.unlink()
        else:
            path.rename(dest)


def http_chunks(response, limit, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        block = response.read1(min(65536, limit + 1))
        if not block:
            return
        limit -= len(block)
        if limit < 0:
            raise ValueError("Resposta Modrinth excede o tamanho esperado.")
        yield block
    raise TimeoutError("Tempo limite lendo a resposta do Modrinth.")


def api(path: str, **query):
    url = BASE + path
    if query:
        url += "?" + urllib.parse.urlencode(query)
    with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=12) as response:
        return json.loads(b"".join(http_chunks(response, 8_000_000, 20)))


def search(term: str, version: str, loader="fabric"):
    facets = [["project_type:mod"], [f"versions:{version}"], [f"categories:{loader}"],
              ["server_side:required", "server_side:optional"]]
    return api("/search", query=term, facets=json.dumps(facets), limit=25)["hits"]


def compatible(project: str, version: str, loader="fabric"):
    project = urllib.parse.quote(project, safe="")
    return api(f"/project/{project}/version", loaders=json.dumps([loader]),
               game_versions=json.dumps([version]))


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha512").hexdigest()


def update_for(root: Path, name: str, version: str):
    path = child(child(root, "mods"), name)
    hashed = digest(path)
    try:
        original = api(f"/version_file/{hashed}", algorithm="sha512")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    versions = compatible(original["project_id"], version)
    candidate = next((v for v in versions if v["version_type"] == "release"), None)
    if candidate and candidate["id"] != original["id"] and candidate["date_published"] > original["date_published"]:
        return candidate
    return None


def install(root: Path, candidate: dict, version: str, replaces: str | None = None):
    if version not in candidate["game_versions"] or "fabric" not in candidate["loaders"]:
        raise ValueError("Versão incompatível com o perfil.")
    if api("/project/" + urllib.parse.quote(candidate["project_id"], safe="")).get("server_side") == "unsupported":
        raise ValueError("Projeto exclusivamente cliente.")
    file = next((f for f in candidate["files"] if f.get("primary")), candidate["files"][0])
    url = urllib.parse.urlparse(file["url"])
    if url.scheme != "https" or url.hostname != "cdn.modrinth.com":
        raise ValueError("Origem do arquivo inválida.")
    filename = file["filename"]
    if Path(filename).name != filename or not filename.endswith(".jar"):
        raise ValueError("Nome de arquivo inválido.")
    folder = child(root, "mods")
    with tempfile.TemporaryDirectory(dir=profile(root) if WINDOWS else None) as temp:
        downloaded = Path(temp) / filename
        with urllib.request.urlopen(urllib.request.Request(url.geturl(), headers=HEADERS), timeout=20) as response:
            if urllib.parse.urlparse(response.geturl()).hostname != "cdn.modrinth.com":
                raise ValueError("Redirecionamento de download inválido.")
            with downloaded.open("wb") as stream:
                for block in http_chunks(response, min(int(file["size"]), LIMIT), 120):
                    stream.write(block)
        if digest(downloaded) != file["hashes"]["sha512"]:
            raise ValueError("Hash SHA-512 divergente.")
        data, bundled = read_archive(downloaded)
        if data.get("environment") == "client":
            raise ValueError("O mod é exclusivo do cliente.")
        if not data.get("id"):
            raise ValueError("O JAR não declara um identificador Fabric.")
        with offline(root):
            installed = [row for row in inventory(root) if row["enabled"] and row["file"] != replaces]
            if any(row.get("id") == data["id"] for row in installed):
                raise ValueError("Já existe um mod ativo com o mesmo identificador.")
            provided = profile_versions(root, version)
            for source in [bundled, *(row["bundled"] for row in installed)]:
                for key, value in source.items():
                    provided.setdefault(key, []).append(value)
            missing, incompatible, breaks = dependency_diagnostics({**data, "conflicts": {}}, provided)
            reverse = [row["file"] for row in installed if any(
                matches(value, row.get("breaks", {}).get(key, [])) is True
                for key, value in bundled.items())]
            if missing or incompatible or breaks or reverse:
                raise ValueError("Dependências ou conflitos pendentes: " +
                                 ", ".join([*missing, *incompatible, *breaks, *reverse]))
            folder.mkdir(exist_ok=True)
            destination = child(folder, filename + (".disabled" if replaces and replaces.endswith(".disabled") else ""))
            previous = child(folder, replaces) if replaces else None
            if destination.exists() and destination != previous:
                raise FileExistsError(destination)
            if previous:
                copy_backup(root, previous)
            with tempfile.TemporaryDirectory(dir=folder) as stage:
                staged = Path(stage) / filename
                shutil.copyfile(downloaded, staged)
                if destination == previous:
                    os.replace(staged, destination)
                else:
                    commit_new(staged, destination)
                    if previous:
                        try:
                            previous.unlink()
                        except OSError:
                            destination.unlink()
                            raise
            return destination

