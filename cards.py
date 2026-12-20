"""Read and update the knowledge base without rewriting Markdown cards."""

from dataclasses import dataclass
from datetime import datetime
import hashlib
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile
from urllib.parse import quote

STATUSES = ("todo", "doing", "done")
STUDY = Path("projects/учеба/задания")
INDEX = Path("projects/учеба/index.md")
TEMPLATE = Path("templates/задание.md")
SKIP_DIRS = {"raw", "templates", "исходники", "venv", "node_modules", "__pycache__", "build"}
PROJECTS = Path("projects")
GENERAL = Path(".")
HEADER = re.compile(r"(?m)^(#{1,6})[ \t]+([^\r\n]+)")
FENCE = re.compile(r"(?m)^ {0,3}(`{3,}|~{3,})[^\n]*\r?\n.*?(?:^ {0,3}\1[\x60~]*[ \t]*\r?$|\Z)", re.S | re.M)
STATUS = re.compile(
    r"(?m)^[ \t]*[-*][ \t]+(?:\*\*Статус:\*\*|\*\*Статус\*\*:|Статус:)"
    r"[ \t]*(?P<wrap>`|\*\*|\*|__|_|)(?P<value>[\w-]+)(?P=wrap)(?=[.,;:—–\t \r\n]|$)"
)
TYPE_MARK = b"<!-- md-kanban: section-type -->"
ARCHIVE_MARK = "<!-- md-kanban: archived -->"
ARCHIVE_LINE = re.compile(r"\r?\n" + re.escape(ARCHIVE_MARK) + r"[ \t]*\r?\n")
FIELD_TITLES = {
    "tag": "Тег",
    "deadline": "Дедлайн",
    "description": "Описание",
    "sources": "Материалы",
    "log": "Журнал",
}


@dataclass(frozen=True)
class SectionType:
    path: Path

    @property
    def name(self):
        if self.path == PROJECTS:
            return "Проект"
        if self.path == STUDY:
            return "Учебная дисциплина"
        return self.path.name


PROJECT_TYPE = SectionType(PROJECTS)
STUDY_TYPE = SectionType(STUDY)


@dataclass(frozen=True)
class Section:
    path: Path

    @property
    def academic(self):
        return self.path.parent == STUDY

    @property
    def key(self):
        return self.path.as_posix()

    @property
    def name(self):
        if self.path in {GENERAL, PROJECTS}:
            return "Общие задачи"
        return self.path.name

    @property
    def label(self):
        if self.academic:
            return "Учёба / " + self.name
        if self.path.parent == PROJECTS:
            return "Проекты / " + self.name
        if self.path == GENERAL:
            return "Корень базы"
        if self.path.is_relative_to(PROJECTS) and len(self.path.parts) == 3:
            return self.path.parent.name + " / " + self.name
        return self.name


def section_of(relative: Path, custom_types):
    if relative.is_relative_to(STUDY) and len(relative.parts) > len(STUDY.parts) + 1:
        return Section(STUDY / relative.parts[len(STUDY.parts)])
    if relative.is_relative_to(PROJECTS) and len(relative.parts) > 2:
        project = PROJECTS / relative.parts[1]
        if project in custom_types and len(relative.parts) > 3:
            project /= relative.parts[2]
        return Section(project)
    return Section(relative.parent)


def child_dirs(root: Path, parent: Path):
    local = root / parent
    if local.is_dir() and local.resolve() == local:
        return [parent / entry.name for entry in local.iterdir() if entry.is_dir()
                and not entry.is_symlink() and not entry.name.startswith(".")
                and entry.name not in SKIP_DIRS]
    return []


def custom_type_paths(root: Path):
    kinds = set()
    for folder in child_dirs(root, PROJECTS):
        if folder == STUDY.parent:
            continue
        index = root / folder / "index.md"
        if not index.is_file() or index.is_symlink():
            continue
        try:
            with index.open("rb") as file:
                if TYPE_MARK in file.read(4096).splitlines():
                    kinds.add(folder)
        except OSError:
            continue
    return kinds


def section_types_for(root: Path):
    kinds = [PROJECT_TYPE]
    if (root / TEMPLATE).is_file() and (root / INDEX).is_file():
        kinds.append(STUDY_TYPE)
    kinds.extend(SectionType(path) for path in sorted(custom_type_paths(root), key=lambda path: path.name.casefold()))
    return kinds


def sections_for(root: Path, existing=()):
    kinds = custom_type_paths(root)
    projects = set(child_dirs(root, PROJECTS)) - kinds - {STUDY.parent}
    study = child_dirs(root, STUDY)
    custom = {path for kind in kinds for path in child_dirs(root, kind)}
    all_paths = {section.path for section in existing} | projects | set(study) | custom
    general = PROJECTS if (root / PROJECTS).is_dir() and not (root / PROJECTS).is_symlink() else GENERAL
    all_paths.discard(general)
    return [Section(general), *sorted((Section(path) for path in all_paths),
                                     key=lambda section: (section.academic, section.label.casefold()))]


@dataclass
class Card:
    path: Path
    raw: bytes
    title: str
    status: str
    archived: bool
    section: Section
    tag: str
    deadline: str
    description: str
    sources: str
    log: str
    status_span: tuple[int, int]
    title_span: tuple[int, int]
    score: int | None


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def file_digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def split_sections(source: str):
    masked = FENCE.sub(lambda match: re.sub(r"[^\r\n]", " ", match[0]), source)
    headers = list(HEADER.finditer(masked))
    for position, head in enumerate(headers):
        level = len(head[1])
        following = next(
            (later.start() for later in headers[position + 1:] if len(later[1]) <= level),
            len(source),
        )
        yield level, head[2].strip(), head, following, masked


def value_of(source: str, *names: str) -> str:
    for name in names:
        pattern = rf"(?m)^[ \t]*[-*][ \t]+(?:\*\*{name}:\*\*|\*\*{name}\*\*:|{name}:)[ \t]*([^\r\n]*)"
        match = re.search(pattern, source, re.I)
        if not match:
            continue
        continuation = []
        for line in source[match.end():].splitlines()[1:]:
            if line.startswith(("  ", "\t")):
                continuation.append(line.strip())
            elif not line.strip():
                continuation.append("")
            else:
                break
        value = "\n".join((match[1].strip(), *continuation)).strip()
        if value and not re.fullmatch(r"(?:не указан[оа]?|не задан[оа]?)[.!]?", value, re.I):
            return value
    return ""


def parse_card(path: Path, raw: bytes, root: Path, custom_types=None) -> Card | None:
    source = raw.decode("utf-8")
    leading_bom = int(source.startswith("\ufeff"))
    body = source[leading_bom:]
    archived = bool(ARCHIVE_LINE.search(body))
    body = ARCHIVE_LINE.sub(lambda match: re.sub(r"[^\r\n]", " ", match[0]), body)
    sections = list(split_sections(body))
    title = next((entry for entry in sections if entry[0] == 1), None)
    execution = [entry for entry in sections if entry[0:2] == (2, "Выполнение")]
    relative = path.relative_to(root)
    kinds = custom_type_paths(root) if custom_types is None else custom_types
    section = section_of(relative, kinds)
    is_project = (section.path.parent in ({PROJECTS} | kinds) and section.path != STUDY.parent)
    if len(execution) > 1:
        raise ValueError("неоднозначный раздел «Выполнение»")
    matches = []
    if execution:
        _, _, heading, end, masked = execution[0]
        matches = list(STATUS.finditer(masked, heading.end(), end))
    if not matches and is_project and sections:
        # Project cards in the same base also use a standalone status line.
        matches = list(STATUS.finditer(sections[0][4]))
    if not matches and not execution:
        return None
    if not title or len(matches) != 1 or matches[0]["value"] not in STATUSES:
        raise ValueError("требуется заголовок и один статус todo, doing или done")
    status = matches[0]
    requirements = next(
        (entry for entry in sections if entry[0] == 2 and entry[1].startswith("Требования")),
        None,
    )
    req = body[requirements[2].end():requirements[3]] if requirements else ""
    section_names = {entry[1]: entry for entry in sections if entry[0] == 2}
    metadata = section_names.get("Канбан")
    details = {}
    if metadata:
        for level, name, heading, stop, _ in sections:
            if level == 3 and metadata[2].end() < heading.start() < metadata[3]:
                details[name] = body[heading.end():stop].strip()
    default_tag = section.name if section.academic else value_of(req, "Дисциплина") or section.name
    default_deadline = value_of(req, "Срок", "Дедлайн") or value_of(body, "Срок", "Дедлайн")
    fallback_description = value_of(req, "Что нужно сделать", "Описание")
    if is_project and not fallback_description:
        for name in ("Описание", "Цель", "Задача и требования", "Поручение"):
            if description_section := section_names.get(name):
                fallback_description = body[description_section[2].end():description_section[3]].strip()
                break
    fallback_sources = value_of(req, "Источник", "Источники", "Материалы") or value_of(body, "Источник", "Источник требований", "Источники", "Материалы")
    urgency = value_of(body, "Срочность").strip("`")
    importance = value_of(body, "Важность").strip("`")
    scale = {str(number) for number in range(1, 11)}
    score = int(urgency) + int(importance) if urgency in scale and importance in scale else None
    log_entry = section_names.get("Журнал") or section_names.get("Логирование")
    original_log = body[log_entry[2].end():log_entry[3]].strip() if log_entry else ""
    return Card(
        path=path, raw=raw, title=title[1], status=status["value"], archived=archived, section=section,
        tag=details.get("Тег", default_tag),
        deadline=details.get("Дедлайн", default_deadline),
        description=details.get("Описание", fallback_description),
        sources=details.get("Материалы", details.get("Источники", fallback_sources)),
        log="\n\n".join(filter(None, (original_log, details.get("Журнал")))),
        status_span=(status.start("value") + leading_bom, status.end("value") + leading_bom),
        title_span=(title[2].start(2) + leading_bom, title[2].end(2) + leading_bom),
        score=score,
    )


def order(card: Card):
    return card.score is None, -(card.score or 0), card.title.casefold(), str(card.path)


def discover(root: Path):
    cards, warnings = [], []
    kinds = custom_type_paths(root)
    def walk_error(exc):
        warnings.append(str(exc))
    for directory, dirs, names in os.walk(root, onerror=walk_error):
        location = Path(directory)
        dirs[:] = [name for name in dirs if not name.startswith(".") and name not in SKIP_DIRS
                   and not (location / name).is_symlink()]
        for name in sorted(names):
            path = location / name
            if (name.startswith(".") or name in {"AGENTS.md", "README.md", "index.md", "log.md"}
                    or path.suffix.lower() != ".md" or path.is_symlink()):
                continue
            try:
                if not path.is_file() or path.stat().st_size > 2_000_000:
                    continue
                card = parse_card(path, path.read_bytes(), root, kinds)
                if card:
                    cards.append(card)
            except (OSError, ValueError) as exc:
                warnings.append(f"{path.relative_to(root)} — {exc}")
    return sorted(cards, key=order), warnings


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


def move(card: Card, destination: str):
    if destination not in STATUSES:
        raise ValueError("Неизвестный статус.")
    source = card.raw.decode("utf-8")
    start, end = card.status_span
    updated = (source[:start] + destination + source[end:]).encode("utf-8")
    replace(card.path, card.raw, updated)
    return updated



def set_archived(card: Card, archived: bool):
    if card.archived == archived:
        return card.raw
    source = card.raw.decode("utf-8")
    if archived:
        if card.status != "done":
            raise ValueError("В архив можно перенести завершённую задачу.")
        newline = "\r\n" if "\r\n" in source else "\n"
        source += newline + ARCHIVE_MARK + newline
    else:
        source = ARCHIVE_LINE.sub("", source, count=1)
    raw = source.encode("utf-8")
    replace(card.path, card.raw, raw)
    return raw

def stamp(message: str) -> str:
    date = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
    return f"- {date} — {message}"


def escaped_content(value: str) -> str:
    # Reserve headings at the card's structural levels for the file format.
    return re.sub(r"(?m)^([ \t]{0,3})(#{1,3})(?=[ \t])", r"\1\\\2", value.strip())


def metadata_text(fields: dict, log: str, newline: str) -> str:
    blocks = [f"### {label}\n\n{escaped_content(value)}" for key, label in FIELD_TITLES.items()
              if (value := log if key == "log" else fields[key]) or key != "log"]
    return ("## Канбан\n\n" + "\n\n".join(blocks) + "\n").replace("\n", newline)


def updated_bytes(card: Card, fields: dict, note: str, status=None):
    source = card.raw.decode("utf-8")
    old_meta = next((entry for entry in split_sections(source) if entry[:2] == (2, "Канбан")), None)
    old_log = ""
    if old_meta:
        log_section = next((entry for entry in split_sections(source[old_meta[2].end():old_meta[3]])
                            if entry[:2] == (3, "Журнал")), None)
        if log_section:
            offset = old_meta[2].end()
            old_log = source[offset + log_section[2].end():offset + log_section[3]].strip()
    changed = [label for key, label in {"title": "Название", **FIELD_TITLES}.items()
               if key != "log" and fields[key] != getattr(card, key)]
    status = status or card.status
    if status not in STATUSES:
        raise ValueError("Неизвестный статус.")
    if status != card.status:
        start, end = card.status_span
        source = source[:start] + status + source[end:]
    if not changed and not note:
        return source.encode("utf-8")
    # Re-evaluate the header offsets after a status or title edit.
    old_meta = next((entry for entry in split_sections(source) if entry[:2] == (2, "Канбан")), None)
    if card.status_span[0] < card.title_span[0]:
        shift = len(status) - len(card.status)
        start, end = (offset + shift for offset in card.title_span)
    else:
        start, end = card.title_span
    additions = [stamp("Изменены поля «" + "», «".join(changed) + "».")] if changed else []
    if note:
        additions.append(stamp(note.replace("\n", " ").strip()))
    log = "\n".join(filter(None, (old_log.replace("\r\n", "\n"), *additions)))
    newline = "\r\n" if "\r\n" in source else "\n"
    section = metadata_text(fields, log, newline)
    source = source[:start] + fields["title"] + source[end:]
    if old_meta:
        _, _, heading, stop, _ = next(entry for entry in split_sections(source) if entry[:2] == (2, "Канбан"))
        source = source[:heading.start()] + section + (newline if stop < len(source) else "") + source[stop:]
    else:
        separator = newline if source.endswith(newline) else newline * 2
        source += separator + section
    return source.encode("utf-8")


def append_journal(card: Card, note: str):
    """Append one journal entry without rewriting any other fields."""
    note = note.strip()
    if not note or card.archived:
        raise ValueError("Введите запись в журнал активной карточки.")
    source = card.raw.decode("utf-8")
    newline = "\r\n" if "\r\n" in source else "\n"
    entry = stamp(note.replace("\r", " ").replace("\n", " ")) + newline
    sections = list(split_sections(source))
    metadata = next((item for item in sections if item[:2] == (2, "Канбан")), None)
    if metadata:
        journal = next((item for item in sections if item[:2] == (3, "Журнал")
                        and metadata[2].end() < item[2].start() < metadata[3]), None)
        offset = journal[3] if journal else metadata[3]
        preceding = source[:offset]
        if not preceding.endswith(newline):
            preceding += newline
        if not journal:
            preceding += newline + "### Журнал" + newline * 2
        raw = (preceding + entry + (newline if offset < len(source) else "") + source[offset:]).encode("utf-8")
    else:
        separator = newline if source.endswith(newline) else newline * 2
        raw = (source + separator + "## Канбан" + newline * 2 + "### Журнал" + newline * 2 + entry).encode("utf-8")
    replace(card.path, card.raw, raw)
    return raw


def update(card: Card, fields: dict, note: str):
    raw = updated_bytes(card, fields, note)
    if raw != card.raw:
        replace(card.path, card.raw, raw)
    return raw


def index_entry(raw: bytes, path: Path, title: str, discipline: str) -> bytes:
    source = raw.decode("utf-8")
    newline = "\r\n" if "\r\n" in source else "\n"
    relative = quote(path.as_posix(), safe="/")
    label = title.replace("[", "\\[").replace("]", "\\]")
    entry = f"- [{label}]({relative})"
    section = next((entry for entry in split_sections(source) if entry[:2] == (2, discipline)), None)
    if section:
        offset = section[3]
        prefix = source[:offset].rstrip("\r\n")
        suffix = source[offset:]
        updated = prefix + newline + entry + newline + (newline + suffix if suffix else "")
    else:
        updated = source.rstrip("\r\n") + newline * 2 + f"## {discipline}" + newline * 2 + entry + newline
    return updated.encode("utf-8")


def new_card_path(root: Path, title: str, section: Section):
    target = root / section.path
    if not target.is_dir() or target.resolve() != target or not target.is_relative_to(root):
        raise ValueError("Выберите существующую папку раздела внутри базы.")
    slug = re.sub(r"[^\w-]+", "_", title.lower()).strip("_-")[:100] or "задача"
    path = target / f"{slug}.md"
    number = 2
    while path.exists() or path.is_symlink():
        path = target / f"{slug}_{number}.md"
        number += 1
    return path


def plan_new(root: Path, fields: dict, section: Section, note: str, path=None):
    path = path or new_card_path(root, fields["title"], section)
    target = path.parent
    discipline = section.name if section.academic else None
    if discipline:
        template = (root / TEMPLATE).read_text(encoding="utf-8-sig")
        common_fields = {
            "Дисциплина": discipline,
            "Дата записи": datetime.now().astimezone().date().isoformat(),
            "Источник": fields["sources"].splitlines()[0].removeprefix("- ") if fields["sources"] else "",
            "Что нужно сделать": fields["description"].splitlines()[0] if fields["description"] else "",
            "Срок": fields["deadline"],
        }
        for field, value in common_fields.items():
            if value:
                template = re.sub(rf"(?m)^- {re.escape(field)}: не указано(?: \(.*\))?$", lambda _: f"- {field}: {value}", template, count=1)
        if not parse_card(target / "test.md", template.encode(), root):
            raise ValueError("Шаблон должен содержать заголовок и раздел «Выполнение».")
        template = re.sub(r"(?m)^# [^\r\n]+", lambda _: f"# {fields['title']}", template, count=1)
    else:
        template = f"# {fields['title']}\n\n## Выполнение\n\n- Статус: todo\n"
    log = stamp("Карточка создана в MD Kanban.")
    if note:
        log += "\n" + stamp(note.replace("\n", " ").strip())
    raw = (template.rstrip() + "\n\n" + metadata_text(fields, log, "\n")).encode("utf-8")
    created = parse_card(path, raw, root)
    if not created or created.status != "todo":
        raise ValueError("Начальный статус шаблона должен быть todo.")
    edits = {path: (None, raw)}
    if discipline:
        index = root / INDEX
        if index.is_symlink() or index.resolve() != index:
            raise ValueError("Учебный индекс должен находиться внутри базы.")
        before = index.read_bytes()
        edits[index] = (before, index_entry(before, path.relative_to(index.parent), fields["title"], discipline))
    return edits



def available_folder(root: Path, parent: Path, name: str):
    if (not name or name.startswith(".") or any(char in name for char in "/\\\x00\r\n")
            or name in SKIP_DIRS or name.casefold() == STUDY.parent.name.casefold()):
        raise ValueError("Введите имя без скрытого префикса, слешей и служебных имён.")
    folder = root / parent / name
    if folder.resolve() != folder or folder.exists() or folder.is_symlink():
        raise ValueError("Имя уже используется или папка недоступна.")
    if (folder.parent.is_dir()
            and any(entry.name.casefold() == name.casefold() for entry in folder.parent.iterdir())):
        raise ValueError("Имя уже используется.")
    return folder


def append_index_link(index: Path, target: Path, name: str, edits: dict):
    if index.is_file() and index.resolve() == index:
        before = index.read_bytes()
        newline = b"\r\n" if b"\r\n" in before else b"\n"
        label = name.replace("[", "\\[").replace("]", "\\]")
        relative = quote(target.relative_to(index.parent).as_posix(), safe="/")
        entry = f"- [{label}]({relative})".encode()
        edits[index] = (before, before.rstrip(b"\r\n") + newline + entry + newline)


def plan_section_type(root: Path, name: str):
    if name.casefold() in {PROJECT_TYPE.name.casefold(), STUDY_TYPE.name.casefold()}:
        raise ValueError("Такой тип уже существует.")
    folder = available_folder(root, PROJECTS, name)
    index = folder / "index.md"
    edits = {index: (None, f"# {name}\n\n".encode() + TYPE_MARK + b"\n")}
    append_index_link(root / "index.md", index, name, edits)
    return SectionType(folder.relative_to(root)), edits


def plan_section(root: Path, name: str, kind: SectionType):
    if kind not in section_types_for(root):
        raise ValueError("Выберите существующий тип раздела.")
    folder = available_folder(root, kind.path, name)
    academic = kind == STUDY_TYPE
    edits = {}
    if academic:
        index = root / INDEX
        if not index.is_file() or index.resolve() != index or not (root / TEMPLATE).is_file():
            raise ValueError("Для новой дисциплины нужны шаблон заданий и учебный индекс.")
        raw_dir = root / "raw/учеба" / name
        if raw_dir.resolve() != raw_dir or (raw_dir.exists() and not raw_dir.is_dir()):
            raise ValueError("Папка исходников дисциплины недоступна.")
        edits[folder / ".gitkeep"] = (None, b"")
        if not raw_dir.exists():
            edits[raw_dir / ".gitkeep"] = (None, b"")
        before = index.read_bytes()
        source = before.decode("utf-8")
        newline = "\r\n" if "\r\n" in source else "\n"
        if not any(item[:2] == (2, name) for item in split_sections(source)):
            edits[index] = (before, (source.rstrip("\r\n") + newline * 2 + f"## {name}" + newline).encode())
    else:
        start = folder / "index.md"
        edits[start] = (None, f"# {name}\n".encode())
        index = root / "index.md" if kind == PROJECT_TYPE else root / kind.path / "index.md"
        append_index_link(index, start, name, edits)
    return Section(folder.relative_to(root)), edits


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
