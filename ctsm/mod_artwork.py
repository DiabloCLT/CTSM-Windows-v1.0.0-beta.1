"""Arte autenticada pelo SHA-512 do JAR para a galeria desktop."""
import base64
from .platform_io import lock_file
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from pathlib import Path

from . import mods
from .core import atomic, child, private_dir, profile, read_json
from .zip_safety import ZipBudget

IMAGE_LIMIT = 2_000_000
TTL = 7 * 24 * 3600


def image_uri(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "png"
    elif data.startswith(b"\xff\xd8\xff"):
        mime = "jpeg"
    elif data.startswith((b"GIF87a", b"GIF89a")):
        mime = "gif"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        mime = "webp"
    else:
        return None
    if len(data) > IMAGE_LIMIT:
        return None
    return f"data:image/{mime};base64," + base64.b64encode(data).decode("ascii")


def jar_icon(path):
    budget = ZipBudget(8 * 1024 * 1024)
    with mods.bounded_jar(path) as archive:
        icons = mods.metadata(archive, budget).get("icon")
        if isinstance(icons, dict):
            icons = [icons[key] for key in sorted(
                (key for key in icons if key.isdecimal()), key=int, reverse=True)]
        else:
            icons = [icons]
        for entry in icons:
            if isinstance(entry, str):
                try:
                    info = archive.getinfo(entry)
                    if info.file_size <= min(IMAGE_LIMIT, budget.remaining) and (
                            icon := image_uri(budget.read(archive, info, IMAGE_LIMIT))):
                        return icon
                except KeyError:
                    continue
    return None


def cdn(url):
    parsed = urllib.parse.urlsplit(url)
    return parsed.scheme == "https" and parsed.netloc == "cdn.modrinth.com"


class CDNRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not cdn(newurl):
            raise ValueError("Redirecionamento de imagem inválido.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


CACHE_LIMIT = 128 * 1024**2


def cache_write(path, data):
    try:
        with (path.parent / ".budget.lock").open("ab") as gate:
            lock_file(gate)
            total = len(data)
            for item in path.parent.iterdir():
                if item != path and item.suffix in {".json", ".image", ".icon"}:
                    total += item.stat().st_size
                    if total > CACHE_LIMIT:
                        return
            if total <= CACHE_LIMIT:
                atomic(path, data)
    except OSError:
        pass


def cached_image(cache, url):
    if not isinstance(url, str) or not cdn(url):
        return None
    target = cache / (hashlib.sha256(url.encode()).hexdigest() + ".image")
    try:
        with target.open("rb") as stream:
            data = stream.read(IMAGE_LIMIT + 1)
    except OSError:
        try:
            opener = urllib.request.build_opener(CDNRedirect())
            request = urllib.request.Request(url, headers=mods.HEADERS)
            with opener.open(request, timeout=6) as response:
                data = response.read(IMAGE_LIMIT + 1)
        except (OSError, ValueError):
            return None
        if image_uri(data):
            cache_write(target, data)
    return image_uri(data)


def identify(sha512):
    try:
        version = mods.api(f"/version_file/{sha512}", algorithm="sha512")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {}
        raise
    project_id = version.get("project_id", "")
    if not re.fullmatch(r"[A-Za-z0-9]+", project_id) or not any(
        item.get("hashes", {}).get("sha512") == sha512 for item in version.get("files", [])
    ):
        return {}
    project = mods.api(f"/project/{project_id}")
    if project.get("id") != project_id:
        return {}
    gallery = project.get("gallery") or []
    banner = next((item for item in gallery if item.get("featured")), gallery[0] if gallery else {})
    return {"name": project.get("title"), "description": project.get("description"),
            "version": version.get("version_number"), "icon": project.get("icon_url"),
            "banner": banner.get("raw_url") or banner.get("url"), "project": project_id}


def artwork(root, filename):
    if Path(filename).name != filename or not filename.endswith((".jar", ".jar.disabled")):
        raise ValueError("Arquivo de mod inválido.")
    path = child(child(root, "mods"), filename)
    cache = private_dir(profile(root) / "mod-artwork")
    stamp = path.stat()
    identity = f"{stamp.st_dev}:{stamp.st_ino}:{stamp.st_size}:{stamp.st_mtime_ns}:{stamp.st_ctime_ns}"
    key = hashlib.sha256(identity.encode()).hexdigest()
    metadata_path = cache / (key + ".json")
    try:
        stored = read_json(metadata_path, {})
    except (OSError, ValueError):
        stored = {}
    if not isinstance(stored, dict) or not isinstance(stored.get("data", {}), dict):
        stored = {}
    remote = stored.get("data", {})
    checked = stored.get("checked", 0)
    if not isinstance(checked, (int, float)) or time.time() - checked > TTL:
        try:
            remote = identify(mods.digest(path))
            cache_write(metadata_path, json.dumps({"checked": time.time(), "data": remote}).encode())
        except (OSError, ValueError, TypeError, KeyError):
            # A network failure must not replace a verified cache entry.
            pass
    local_icon_path = cache / (key + ".icon")
    try:
        with local_icon_path.open("rb") as stream:
            local_icon = stream.read(3_000_000).decode("ascii") or None
    except (OSError, ValueError):
        try:
            local_icon = jar_icon(path)
        except (OSError, ValueError, zipfile.BadZipFile, RuntimeError, EOFError, zlib.error):
            local_icon = None
        cache_write(local_icon_path, (local_icon or "").encode("ascii"))
    # Reads may update atime, which does not identify file contents.
    current = path.stat()
    if (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns, current.st_ctime_ns) != (
        stamp.st_dev, stamp.st_ino, stamp.st_size, stamp.st_mtime_ns, stamp.st_ctime_ns
    ):
        return {}
    return {**remote, "icon": local_icon or cached_image(cache, remote.get("icon")),
            "banner": cached_image(cache, remote.get("banner"))}
