"""Coordinate normal writers with a confirmed local reset."""

import hashlib
import json
import os
import re
import shutil
import stat
from contextlib import contextmanager
from pathlib import Path

from .config import DEFAULT_WORKSPACE, NAMED_WORKSPACES
from .events import Stop
from .session_entries import Header

_HASH = re.compile(r"[0-9a-f]{64}")


def private_open(path: Path, mode: str):
    """Check the opened descriptor before reading, appending or changing permissions."""
    def opener(name, flags):
        if path.parent.resolve() != path.parent or path.is_symlink():
            raise OSError("Linked private path.")
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(name, flags, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise OSError("Unsafe private file.")
            if os.name == "posix" and "a" in mode and stat.S_IMODE(info.st_mode) != 0o600:
                os.fchmod(fd, 0o600)
            return fd
        except BaseException:
            os.close(fd)
            raise

    return open(path, mode, opener=opener)


if os.name == "nt":
    import ctypes
    import msvcrt
    from ctypes.wintypes import DWORD, HANDLE

    class _Overlapped(ctypes.Structure):
        _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                    ("Offset", DWORD), ("OffsetHigh", DWORD), ("hEvent", HANDLE)]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _LOCKFILE_FAIL_IMMEDIATELY = 1
    _LOCKFILE_EXCLUSIVE_LOCK = 2


@contextmanager
def _locked(fd: int, busy: str, *, exclusive: bool):
    if os.name == "nt":
        # The CRT's LK_NBRLCK is exclusive too. LockFileEx supports shared readers.
        handle = HANDLE(msvcrt.get_osfhandle(fd))
        offset = ctypes.byref(_Overlapped())
        flags = _LOCKFILE_FAIL_IMMEDIATELY | (_LOCKFILE_EXCLUSIVE_LOCK if exclusive else 0)
        if not _kernel32.LockFileEx(handle, flags, 0, 1, 0, offset):
            if ctypes.get_last_error() == 33:  # ERROR_LOCK_VIOLATION
                raise Stop(busy)
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield
        finally:
            if not _kernel32.UnlockFileEx(handle, 0, 1, 0, offset):
                raise ctypes.WinError(ctypes.get_last_error())
    else:
        import fcntl
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(fd, mode | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Stop(busy) from None
        yield


@contextmanager
def file_lock(path: Path, busy: str, *, exclusive=True):
    with private_open(path, "a+b") as lock, _locked(lock.fileno(), busy, exclusive=exclusive):
        yield


@contextmanager
def storage_lock(root: Path, *, exclusive=False):
    """Keep independent sessions concurrent while excluding a reset across both modes."""
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    busy = "ResearchOS storage is busy. Wait for active work to finish and try again."
    if os.name == "nt":
        with file_lock(root.resolve() / ".researchos.lock", busy, exclusive=exclusive):
            yield
    else:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with _locked(fd, busy, exclusive=exclusive):
                yield
        finally:
            os.close(fd)


def _owned_record(path: Path, *, workspace: bool) -> bool:
    try:
        with private_open(path, "rb") as stream:
            if path.suffix == ".workspace":
                data = stream.read()
                root = Path(os.fsdecode(data))
                return (not workspace and root.is_absolute() and os.fsencode(root) == data
                        and ".." not in root.parts and b"\x00" not in data
                        and hashlib.sha256(data).hexdigest() == path.stem)
            # A complete header establishes ownership even if later entries are damaged.
            header = Header.model_validate_json(stream.readline(), strict=True)
    except (OSError, ValueError):
        return False
    return (hashlib.sha256(json.dumps(header.id, ensure_ascii=False).encode()).hexdigest() == path.stem
            and (header.workspace_id is None or _HASH.fullmatch(header.workspace_id) is not None)
            and (not workspace or header.workspace_id == path.parent.name))


def _clear_records(directory: Path, *, workspace=False) -> bool:
    """Custom storage can share a directory with unrelated files."""
    removed = False
    for path in directory.iterdir():
        if path.is_symlink() or path.is_junction():
            continue
        if not workspace and _HASH.fullmatch(path.name) and path.is_dir():
            if _clear_records(path, workspace=True):
                removed = True
                if not any(path.iterdir()):
                    path.rmdir()
        elif (_HASH.fullmatch(path.stem) and path.is_file()
              and path.suffix in (".workspace", ".jsonl") and _owned_record(path, workspace=workspace)):
            if path.suffix == ".jsonl":
                lock = path.with_suffix(".lock")
                try:
                    with private_open(lock, "rb") as stream:
                        empty = not stream.read(1)
                except OSError:
                    empty = False
                # Remove the verified session's empty lock first, so a retry can still identify it.
                if empty:
                    lock.unlink()
            path.unlink()
            removed = True
    return removed


def reset_storage(root: Path):
    """Forget all projects. Never use a saved workspace path as a deletion target."""
    managed = (DEFAULT_WORKSPACE.absolute(), NAMED_WORKSPACES.absolute())
    demo = root / "demo"
    if (root.resolve() != root or demo.is_symlink() or demo.is_junction()
            or any(path.resolve() != path or root.is_relative_to(path) for path in managed)):
        raise Stop("Reset cancelled. Check for linked or overlapping storage directories.")
    with storage_lock(root, exclusive=True):
        if demo.is_dir() and _clear_records(demo) and not any(demo.iterdir()):
            demo.rmdir()
        _clear_records(root)
        for path in managed:
            if path.is_dir():
                shutil.rmtree(path)
