"""Coordinate normal writers with a confirmed local reset."""

import os
import re
import shutil
from contextlib import contextmanager
from pathlib import Path

from .config import DEFAULT_WORKSPACE, NAMED_WORKSPACES
from .events import Stop

_HASH = re.compile(r"[0-9a-f]{64}")


@contextmanager
def storage_lock(root: Path, *, exclusive=False):
    """Keep independent sessions concurrent while excluding a reset across both modes."""
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "nt":
        import msvcrt
        fd = os.open(root / ".researchos.lock", os.O_RDWR | os.O_CREAT, 0o600)
    else:
        import fcntl
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            if os.name == "nt":
                msvcrt.locking(fd, msvcrt.LK_NBLCK if exclusive else msvcrt.LK_NBRLCK, 1)
            else:
                mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
        except OSError:
            raise Stop("ResearchOS storage is busy. Wait for active work to finish and try again.") from None
        yield
    finally:
        os.close(fd)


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
              and path.suffix in (".workspace", ".jsonl", ".lock")):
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
