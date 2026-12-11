"""Platform primitives for the desktop backend and its independent workers."""
import errno
import os
import subprocess
import sys
import time
from pathlib import Path

WINDOWS = os.name == "nt"
PORTABLE = Path(sys.executable).resolve().parents[2] if WINDOWS else None
BACKGROUND = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {"start_new_session": True}

if WINDOWS:
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    for name in ("GetNamedPipeClientProcessId", "GetNamedPipeServerProcessId"):
        function = getattr(kernel, name)
        function.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG)]
        function.restype = wintypes.BOOL
    kernel.PeekNamedPipe.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                                     wintypes.LPVOID, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    kernel.PeekNamedPipe.restype = wintypes.BOOL
else:
    import fcntl


def worker(module, *args):
    interpreter = [sys.executable, "-X", "utf8"] if WINDOWS else [sys.executable]
    return [*interpreter, "-m", module, *map(str, args)]


def lock_file(stream, blocking=False):
    if WINDOWS:
        stream.seek(0)
        while True:
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                return
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if not blocking:
                    raise BlockingIOError(errno.EAGAIN, "Arquivo bloqueado.") from exc
                time.sleep(.05)
    else:
        fcntl.flock(stream, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))


def linked(path):
    if WINDOWS:
        try:
            return bool(path.lstat().st_file_attributes & 0x400)
        except FileNotFoundError:
            return False
    return path.is_symlink()


def private(path):
    return not linked(path) and (WINDOWS or (path.stat().st_uid == os.getuid() and not path.stat().st_mode & 0o077))


def ordinary_file(path):
    return not linked(path) and path.is_file() and path.stat().st_nlink == 1


def commit_new(source, destination):
    if WINDOWS:
        source.rename(destination)
    else:
        os.link(source, destination)


def pipe_peer(handle, *, server):
    import psutil

    pid = wintypes.ULONG()
    query = kernel.GetNamedPipeServerProcessId if server else kernel.GetNamedPipeClientProcessId
    try:
        if query(handle, ctypes.byref(pid)) and psutil.Process(pid.value).username() == psutil.Process().username():
            return
    except psutil.Error:
        pass
    raise PermissionError("Usuário do canal local inválido.")


def pipe_available(handle):
    size = wintypes.DWORD()
    if kernel.PeekNamedPipe(handle, None, 0, None, ctypes.byref(size), None):
        return size.value
    error = ctypes.get_last_error()
    if error in (109, 232, 233):
        return -1
    raise ctypes.WinError(error)


def readable_pipe(stream):
    return pipe_available(msvcrt.get_osfhandle(stream.fileno()))


def allocation_unit(path):
    root = ctypes.create_unicode_buffer(32768)
    sectors, size = wintypes.DWORD(), wintypes.DWORD()
    volume = kernel.GetVolumePathNameW
    volume.restype = wintypes.BOOL
    volume.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    space = kernel.GetDiskFreeSpaceW
    space.restype = wintypes.BOOL
    space.argtypes = [wintypes.LPCWSTR] + [ctypes.POINTER(wintypes.DWORD)] * 4
    if not volume(str(path), root, len(root)) or not space(root, ctypes.byref(sectors), ctypes.byref(size), None, None):
        raise ctypes.WinError(ctypes.get_last_error())
    return sectors.value * size.value


def share_read(path, *, reject_links=False):
    if not WINDOWS:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK if reject_links else os.O_RDONLY
        return os.fdopen(os.open(path, flags), "rb")
    import _winapi
    handle = _winapi.CreateFile(str(path), 0x80000000, 7, 0, 3, 0x00200000 if reject_links else 0, 0)
    try:
        if reject_links:
            info = os.lstat(path)
            if info.st_file_attributes & 0x400:
                raise PermissionError("Links e junções não são aceitos.")
        descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        _winapi.CloseHandle(handle)
        raise
    return os.fdopen(descriptor, "rb")
