"""Filesystem boundary shared by all conversations in a research workspace."""

import hashlib
import os
import stat
import unicodedata
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile, TemporaryDirectory

from . import deadline
from .config import DEFAULT_WORKSPACE, NAMED_WORKSPACES, Settings
from .events import Stop
from .storage import private_open, storage_lock

TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl", ".rst", ".tex"}
PROTECTED_NAMES = {"agents.md", "skill.md", "config.json", "credentials.json", "secrets.json",
                   "credentials.txt", "secrets.txt", "api_keys.txt"}
PROTECTED_DIRS = {"researchos", "__pycache__", "tests", "build", "dist"}
READ_LIMIT = 64 * 1024
STARTER_FILES = {
    "notes/reading-notes.md": "# Reading notes\n",
    "comparisons/experiments.md": "# Experiments\n",
    "reports/literature-review.md": "# Literature review\n",
}


def digest(data: bytes | None) -> str | None:
    return hashlib.sha256(data).hexdigest() if data is not None else None


def _allowed_part(part: str) -> bool:
    return bool(part and not part.startswith(".") and part.casefold() not in PROTECTED_DIRS
                and "\x00" not in part and ":" not in part and "\\" not in part)


class Workspace:
    def __init__(self, settings: Settings, *, explicit=False, demo=False):
        self.root = settings.workspace_dir.expanduser().resolve()
        self.is_default = self.root == DEFAULT_WORKSPACE.resolve()
        if (explicit or not self.is_default) and not self.root.is_dir():
            raise ValueError("Select an existing research workspace directory.")
        if self.root.exists() and not self.root.is_dir():
            raise ValueError("Workspace must be a directory.")
        self.id = hashlib.sha256(os.fsencode(self.root)).hexdigest()
        self.storage_root = settings.session_dir.expanduser().absolute()
        self._private = self.storage_root.resolve()
        self.session_dir = self._private / "demo" if demo else self._private
        if self.session_dir.resolve() != self.session_dir:
            raise ValueError("Private session directories cannot use linked folders.")
        if self._in_storage(self.root):
            raise ValueError("Workspace must be outside private session storage.")

    def _in_storage(self, path: Path) -> bool:
        if path.is_relative_to(self._private):
            return True
        # Case and Unicode aliases on local filesystems can refer to the same folder.
        depth = len(self._private.parts)
        if len(path.parts) < depth:
            return False
        ancestor = Path(*path.parts[:depth])
        return self._private.exists() and ancestor.exists() and ancestor.samefile(self._private)

    def named_folder(self, name: str, *, create: bool) -> Path:
        """Create or locate one named project without changing this workspace."""
        if (not name or name.startswith(".") or name.endswith(".") or not name.isprintable()
                or any(char in name for char in '/\\:*?"<>|') or PureWindowsPath(name).is_reserved()):
            raise ValueError("Use a workspace name without paths or special characters.")
        parent = NAMED_WORKSPACES.absolute()
        folder = parent / name
        storage = self.storage_root.resolve()
        if parent.resolve() != parent or folder.is_symlink() or folder.is_junction():
            raise ValueError("Named workspaces cannot use linked folders.")
        if folder.is_relative_to(storage) or storage.is_relative_to(parent):
            raise ValueError("Named workspaces must be separate from session storage.")
        if not create:
            if not folder.is_dir():
                raise ValueError("Workspace not found. Use /list or /workspace new <name>.")
            return folder

        with storage_lock(self.storage_root):
            if folder.exists():
                raise ValueError("Workspace already exists. Use /workspace open <name>.")
            parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            # Only expose the new project once all its starter files are ready.
            with TemporaryDirectory(dir=parent) as temporary:
                root = Path(temporary)
                (root / "papers").mkdir()
                for relative, heading in STARTER_FILES.items():
                    path = root / relative
                    path.parent.mkdir(exist_ok=True)
                    path.write_text(heading, encoding="utf-8")
                root.rename(folder)
        return folder

    def remember(self):
        """One private record per canonical folder, independent of conversation logs."""
        with storage_lock(self.storage_root):
            self.session_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            record = self.session_dir / f"{self.id}.workspace"
            data = os.fsencode(self.root)
            if not record.is_symlink() and record.is_file() and record.read_bytes() == data:
                return
            with NamedTemporaryFile(dir=self.session_dir, delete=False) as stream:
                temporary = Path(stream.name)
                try:
                    stream.write(data)
                    stream.close()
                    os.replace(temporary, record)
                finally:
                    temporary.unlink(missing_ok=True)

    def known_workspaces(self) -> list[Path]:
        others = []
        for record in self.session_dir.glob("*.workspace"):
            try:
                if record.stem == self.id or record.is_symlink() or not record.is_file():
                    continue
                data = record.read_bytes()
                if digest(data) != record.stem:
                    continue
                root = Path(os.fsdecode(data))
                if root.is_absolute() and root.is_dir() and root.resolve() == root:
                    others.append(root)
            except (OSError, ValueError, RuntimeError):
                continue
        return [self.root, *sorted(others, key=lambda path: str(path).casefold())]

    def list_papers(self) -> list[str]:
        """List selectable PDFs without loading documents or following links."""
        if self.root.resolve() != self.root:
            raise Stop("Workspace location changed.")
        papers = []
        for folder, directories, files in self.root.walk():
            directories[:] = [name for name in directories
                              if _allowed_part(name) and not self._in_storage(folder / name)]
            for name in files:
                if not name.lower().endswith(".pdf"):
                    continue
                relative = (folder / name).relative_to(self.root).as_posix()
                try:
                    if self.path(relative).is_file():
                        papers.append(relative)
                except (Stop, OSError):
                    continue
        return sorted(papers, key=str.casefold)

    def relative(self, path: str, *, writing=False) -> str:
        # Reject Windows absolute paths too, even on Unix.
        parts = path.split("/")
        if (Path(path).is_absolute() or PureWindowsPath(path).drive
                or not all(_allowed_part(part) for part in parts)):
            raise Stop("File path must stay inside the research workspace.")
        candidate = self.root.joinpath(*parts)
        suffix = candidate.suffix.lower()
        if candidate.name.casefold() in PROTECTED_NAMES or suffix not in TEXT_SUFFIXES | {".pdf"}:
            raise Stop("File type or location is protected.")
        if writing and suffix == ".pdf":
            raise Stop("PDF files are read-only.")
        if self._in_storage(candidate):
            raise Stop("Private session storage is protected.")
        return candidate.relative_to(self.root).as_posix()

    def path(self, relative: str, *, writing=False) -> Path:
        relative = self.relative(relative, writing=writing)
        if self.root.is_symlink() or self.root.resolve() != self.root:
            raise Stop("Workspace location changed.")
        target = self.root
        for part in Path(relative).parts:
            target = target / part
            if target.is_symlink() or target.is_junction():
                raise Stop("Symbolic links are outside the file tool policy.")
        if not target.resolve().is_relative_to(self.root):
            raise Stop("File path must stay inside the research workspace.")
        if target.exists():
            info = target.stat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise Stop("Only ordinary research files are supported.")
        return target

    def snapshot(self, relative: str, *, writing=False) -> bytes | None:
        target = self.path(relative, writing=writing)
        try:
            with target.open("rb") as stream:
                return b"".join(deadline.chunks(stream))
        except TimeoutError:
            raise
        except FileNotFoundError:
            return None
        except OSError:
            raise Stop("Cannot read the workspace file.") from None

    @contextmanager
    def lock(self, relative: str):
        """One lock per path, across controllers and sessions sharing this folder."""
        if self.root.resolve() != self.root:
            raise Stop("Workspace location changed.")
        self.root.mkdir(parents=True, exist_ok=True)
        directory = self.root / ".researchos-locks"
        if directory.is_symlink() or self.root.resolve() != self.root:
            raise Stop("Workspace location changed.")
        directory.mkdir(mode=0o700, exist_ok=True)
        # Case and Unicode aliases on local filesystems share the same lock.
        key = hashlib.sha256(unicodedata.normalize("NFC", relative).casefold().encode()).hexdigest()
        path = directory / (key + ".lock")
        if path.is_symlink():
            raise Stop("Invalid workspace lock.")
        with private_open(path, "a+b") as lock:
            try:
                if os.name == "nt":
                    import msvcrt
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise Stop("Workspace file is busy. Create a new plan.") from None
            yield

    def commit(self, relative: str, data: bytes, before: str | None):
        target = self.path(relative, writing=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(dir=target.parent, prefix=".researchos-", delete=False) as stream:
                temporary = Path(stream.name)
                for offset in range(0, len(data), 1024 * 1024):
                    deadline.remaining()
                    stream.write(data[offset:offset + 1024 * 1024])
                stream.flush()
                os.fsync(stream.fileno())
            if digest(self.snapshot(relative, writing=True)) != before:
                raise Stop("Workspace file changed. Create a new plan.")
            deadline.remaining()
            os.replace(temporary, target)
            if os.name != "nt":
                fd = os.open(target.parent, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        except TimeoutError:
            raise
        except OSError:
            raise Stop("Could not commit the workspace file.") from None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
