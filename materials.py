"""Plan relative Markdown links and copy card material files into the base."""

from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import re
from urllib.parse import quote

LFS_LIMIT = 10 * 1024 * 1024
LFS_EXTENSIONS = {
    ".sldprt", ".sldasm", ".slddrw", ".step", ".stp", ".iges", ".igs", ".brep",
    ".stl", ".obj", ".fbx", ".blend", ".fcstd", ".usd", ".usda", ".usdc", ".usdz",
    ".zip", ".7z", ".rar", ".tar", ".gz", ".xz", ".tgz", ".bz2", ".mp3", ".wav",
    ".flac", ".m4a", ".ogg", ".mp4", ".mov", ".mkv", ".webm", ".avi",
}
LFS_RULES = b"* filter=lfs diff=lfs merge=lfs -text\n.gitattributes !filter !diff !merge !text\n"
LINK = re.compile(r"\[((?:\\.|[^\]\\])+)\]\((?:<([^>]+)>|([^\s)]+))\)")


@dataclass
class MaterialPlan:
    links: list[str] = field(default_factory=list)
    copies: dict[Path, Path] = field(default_factory=dict)
    attributes: dict[Path, tuple[bytes | None, bytes]] = field(default_factory=dict)


def display_line(line):
    if match := LINK.search(line):
        return re.sub(r"\\([\[\]\\])", r"\1", match[1]), match[2] or match[3]
    text = line.removeprefix("- ").strip()
    return text, text if text.startswith(("https://", "http://")) else ""


def markdown_link(label, url):
    escaped_label = re.sub(r"[\[\]\\]", lambda match: "\\" + match[0], label)
    return f"- [{escaped_label}]({url})"


def plan(root, card_path, section, inputs, has_git):
    """Compatibility entry point for callers using the standard layout."""
    directory = (root / "raw/учеба" / section.name if section.academic
                 else root / section.path / "исходники") / "md-kanban" / card_path.stem
    return plan_to(root, card_path, inputs, has_git, directory)


def plan_to(root, card_path, inputs, has_git, directory):
    result = MaterialPlan()
    if not inputs:
        return result
    if not directory.is_relative_to(root) or directory.resolve() != directory:
        raise ValueError("Папка материалов должна быть внутри базы.")
    for original in dict.fromkeys(inputs):
        source = original.resolve(strict=True)
        if not source.is_file():
            raise ValueError(f"Файл недоступен: {original.name}")
        if (source.name.lower() in {"token.txt", "github-token", "id_rsa", "id_ed25519", "credentials.json"}
                or source.name.lower().startswith(".env") or ".git" in source.parts):
            raise ValueError(f"Служебный файл нельзя приложить: {original.name}")
        with source.open("rb") as file:
            header = file.read(160)
        if b"PRIVATE KEY-----" in header:
            raise ValueError(f"Файл содержит закрытый ключ: {original.name}")
        if header.startswith(b"version https://git-lfs.github.com/spec/v1\n") and not source.is_relative_to(root):
            raise ValueError(f"Файл {original.name} содержит указатель Git LFS. Сначала загрузи оригинал.")
        if source.is_relative_to(root):
            target = source
        else:
            name = re.sub(r"[\r\n\x00]", "_", original.name).lstrip(".")
            if not name or name in {".", ".."}:
                raise ValueError("У файла нет подходящего имени.")
            uses_lfs = has_git and (source.stat().st_size >= LFS_LIMIT or Path(name).suffix.lower() in LFS_EXTENSIONS)
            destination = directory / "lfs" if uses_lfs else directory
            if destination.resolve() != destination:
                raise ValueError("Папка материалов указывает на другой путь.")
            target = destination / name
            counter = 2
            while target.exists() or target.is_symlink() or target in result.copies:
                suffix = Path(name).suffix
                target = destination / f"{Path(name).stem}_{counter}{suffix}"
                counter += 1
            if uses_lfs:
                attr = destination / ".gitattributes"
                if attr.is_symlink():
                    raise ValueError("Файл .gitattributes должен находиться в папке материалов.")
                before = attr.read_bytes() if attr.exists() else None
                if before != LFS_RULES:
                    if before is not None:
                        raise ValueError("В папке материалов уже настроены правила Git LFS. Проверь .gitattributes.")
                    result.attributes[attr] = (None, LFS_RULES)
            result.copies[target] = source
        relative = quote(os.path.relpath(target, card_path.parent), safe="/")
        result.links.append(markdown_link(original.name.replace("\n", " ").replace("\r", " "), relative))
    return result


@contextmanager
def copy_files(mapping):
    """Provide hashes while keeping card and file import rollback in one operation."""
    created = {}
    folders = []
    hashes = {}
    try:
        for target, source in mapping.items():
            parent = target.parent
            if parent.resolve() != parent:
                raise ValueError("Папка материалов изменилась.")
            missing = []
            while not parent.exists():
                missing.append(parent)
                parent = parent.parent
            for directory in reversed(missing):
                directory.mkdir()
                folders.append(directory)
            with source.open("rb") as input_file, target.open("xb") as output:
                info = os.fstat(output.fileno())
                created[target] = (info.st_dev, info.st_ino)
                sha = hashlib.sha256()
                while chunk := input_file.read(1024 * 1024):
                    output.write(chunk)
                    sha.update(chunk)
                output.flush()
                os.fsync(output.fileno())
                hashes[target] = sha.hexdigest()
        yield hashes
    except (OSError, ValueError, RuntimeError):
        for target, identity in created.items():
            if target.is_file() and not target.is_symlink():
                info = target.stat()
                if (info.st_dev, info.st_ino) == identity:
                    target.unlink()
        for folder in reversed(folders):
            if not any(folder.iterdir()):
                folder.rmdir()
        raise
