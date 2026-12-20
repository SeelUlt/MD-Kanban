"""Filesystem primitives shared by the adapters and Git."""
import hashlib
import os
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile

def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def file_digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def compare(path: Path, expected: bytes):
    if path.is_symlink() or path.read_bytes() != expected:
        raise ValueError("Файл изменился на диске. Обновите доску и повторите действие.")


def write_new(path: Path, raw: bytes):
    with path.open("xb") as destination:
        try:
            destination.write(raw)
            destination.flush()
            os.fsync(destination.fileno())
        except OSError:
            path.unlink()
            raise


def replace(path: Path, expected: bytes, raw: bytes):
    compare(path, expected)
    permissions = stat.S_IMODE(path.stat().st_mode)
    with NamedTemporaryFile(dir=path.parent, delete=False) as pending:
        temporary = Path(pending.name)
        try:
            pending.write(raw)
            pending.flush()
            os.fsync(pending.fileno())
            temporary.chmod(permissions)
            compare(path, expected)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def apply_section(edits: dict):
    paths_created = []
    directories_created = []
    completed = []
    try:
        for path, (before, after) in edits.items():
            if before is not None:
                replace(path, before, after)
                completed.append((path, before, after))
                continue
            ancestors = []
            folder = path.parent
            while not folder.exists():
                ancestors.append(folder)
                folder = folder.parent
            for folder in reversed(ancestors):
                folder.mkdir()
                directories_created.append(folder)
            write_new(path, after)
            paths_created.append((path, after))
    except (ValueError, OSError):
        for path, before, after in reversed(completed):
            if path.is_file() and not path.is_symlink() and path.read_bytes() == after:
                replace(path, after, before)
        for path, after in reversed(paths_created):
            if path.is_file() and not path.is_symlink() and path.read_bytes() == after:
                path.unlink()
        for folder in reversed(directories_created):
            if not any(folder.iterdir()):
                folder.rmdir()
        raise

def create(edits: dict):
    paths = list(edits)
    path = paths[0]
    write_new(path, edits[path][1])
    try:
        for index in paths[1:]:
            replace(index, *edits[index])
    except (OSError, ValueError):
        if not path.is_symlink() and path.read_bytes() == edits[path][1]:
            path.unlink()
        raise
