from pathlib import Path
import re
from urllib.parse import quote
from cards import (Card, Section, STATUSES, split_sections, stamp, parse_card, discover,
                   sections_for, plan_new, new_card_path, plan_section, plan_section_type, order,
                   escaped_content)
from vault_fs import compare
import materials
from default_adapter import StandardAdapter
from vault_adapter import ChangeSet

# Demonstration adapter for the explicitly marked folder/index format.
from dataclasses import dataclass as _split_dataclass
from urllib.parse import unquote as _split_unquote

_SPLIT_MARK = b"<!-- md-kanban-demo: folder-index-v1 -->"
_SPLIT_STATES = {"план": "todo", "работа": "doing", "готово": "done", "архив": "done"}
_SPLIT_BACK = {"todo": "план", "doing": "работа", "done": "готово"}
_SPLIT_ROW = re.compile(
    r"(?m)^[ \t]*\|[ \t]*\[[^\]\r\n]+\]\((?P<url>[^)\s]+)\)[ \t]*\|"
    r"[ \t]*(?P<phase>[^|\r\n]*?)[ \t]*\|[ \t]*[^|\r\n]*\|[ \t]*\r?$"
)
_SPLIT_FIELDS = {"project": "Проект", "tag": "Теги", "deadline": "Дедлайн"}
_SPLIT_SECTIONS = {"description": "Описание", "sources": "Материалы"}
_SPLIT_ORIGINAL_DISCOVER, _SPLIT_ORIGINAL_PARSE = discover, parse_card
_SPLIT_ORIGINAL_SECTIONS, _SPLIT_ORIGINAL_PATH, _SPLIT_ORIGINAL_NEW = sections_for, new_card_path, plan_new
_SPLIT_ORIGINAL_SECTION, _SPLIT_ORIGINAL_TYPE = plan_section, plan_section_type

@_split_dataclass
class FolderIndexCard(Card):
    root: Path
    index_raw: bytes
    index_span: tuple[int, int]
    journal_raw: bytes

def split_enabled(root):
    p = root / "index.md"
    if not p.is_file() or p.is_symlink() or p.resolve() != p:
        return False
    with p.open("rb") as stream:
        return _SPLIT_MARK in stream.read(4096).splitlines()

def _split_safe(p):
    if p.resolve() != p or p.is_symlink():
        raise ValueError(f"Недопустимый путь: {p.name}.")
    return p

def _split_name(value):
    v = value.strip()
    if not v or v.startswith(".") or any(c in v for c in "/\\|\r\n\x00") or len(v.encode()) > 200:
        raise ValueError("Название папки пустое или содержит неподдерживаемые символы.")
    return v

def _split_detail_path(root, url):
    s = _split_unquote(url)
    rel = Path(s)
    if (len(rel.parts) != 3 or rel.parts[0] != "tasks" or rel.name != "task.md"
            or any(t in ("..", ".") for t in s.split("/")) or "\\ " in s
            or "\\" in s or any(ord(c) < 32 for c in s)):
        raise ValueError("Запись индекса должна ссылаться на tasks/<Название>/task.md.")
    _split_name(rel.parts[1])
    return _split_safe(root / rel)

def _split_data(raw):
    source = raw.decode("utf-8")
    fields, blocks = {}, {}
    for key, label in _SPLIT_FIELDS.items():
        matches = list(re.finditer(rf"(?m)^- {label}:[ \t]*(?P<v>[^\r\n]*?)[ \t]*\r?$", source))
        if len(matches) > 1:
            raise ValueError(f"Поле «{label}» повторяется.")
        if matches:
            fields[key] = matches[0]
    for key, label in _SPLIT_SECTIONS.items():
        matches = [item for item in split_sections(source) if item[:2] == (2, label)]
        if len(matches) > 1:
            raise ValueError(f"Раздел «{label}» повторяется.")
        if matches:
            blocks[key] = matches[0]
    return source, fields, blocks

def _split_log(root):
    p = _split_safe(root / "log.md")
    return p.read_bytes() if p.is_file() else b""

def _split_rel(root, path):
    return quote(path.relative_to(root).as_posix(), safe="/")

def _split_card(root, path, index_raw, row, journal_raw, raw=None):
    raw = path.read_bytes() if raw is None else raw
    source, fields, blocks = _split_data(raw)
    if "project" not in fields:
        raise ValueError("Не указан проект.")
    project = _split_name(fields["project"]["v"])
    phase = row["phase"]
    if phase not in _SPLIT_STATES:
        raise ValueError(f"Неизвестный статус: {phase}.")
    marker = f"- [{_split_rel(root, path)}] "
    journal = "\n".join(line[len(marker):] for line in journal_raw.decode("utf-8").splitlines()
                        if line.startswith(marker))
    def field(key):
        return fields[key]["v"] if key in fields else ""
    def block(key):
        return source[blocks[key][2].end():blocks[key][3]].strip() if key in blocks else ""
    return FolderIndexCard(path, raw, path.parent.name, _SPLIT_STATES[phase], phase == "архив",
                           Section(Path("tasks") / project), field("tag"), field("deadline"),
                           block("description"), block("sources"), journal, (0, 0), (0, 0),
                           None, root, index_raw, row.span("phase"), journal_raw)

def _split_rows(root, index_raw):
    for row in _SPLIT_ROW.finditer(index_raw.decode("utf-8")):
        try:
            yield _split_detail_path(root, row["url"]), row, None
        except ValueError as exc:
            yield None, row, str(exc)

def discover(root):
    if not split_enabled(root):
        return _SPLIT_ORIGINAL_DISCOVER(root)
    idx = _split_safe(root / "index.md").read_bytes()
    log = _split_log(root)
    rows, warnings, items = {}, [], []
    for path, row, error in _split_rows(root, idx):
        if error:
            warnings.append(error)
            continue
        rows.setdefault(path, []).append(row)
    for path, row in rows.items():
        try:
            if len(row) != 1:
                raise ValueError("Дублированная запись в index.md.")
            if not path.is_file() or path.stat().st_size > 2_000_000:
                raise ValueError("MD-файл задачи отсутствует или слишком большой.")
            items.append(_split_card(root, path, idx, row[0], log))
        except (OSError, ValueError) as exc:
            warnings.append(f"{path.relative_to(root)} — {exc}")
    return sorted(items, key=order), warnings

def parse_card(path, raw, root, custom_types=None):
    if not split_enabled(root):
        return _SPLIT_ORIGINAL_PARSE(path, raw, root, custom_types)
    idx = _split_safe(root / "index.md").read_bytes()
    rows = [row for candidate, row, _ in _split_rows(root, idx) if candidate == path]
    if len(rows) > 1:
        raise ValueError("Дублированная запись в index.md.")
    return _split_card(root, path, idx, rows[0], _split_log(root), raw) if rows else None

def sections_for(root, existing=()):
    if not split_enabled(root):
        return _SPLIT_ORIGINAL_SECTIONS(root, existing)
    return sorted(set(existing), key=lambda s: s.label.casefold()) or [Section(Path("tasks") / "Общие")]

def _split_patch(source, edits):
    for a, b, text in sorted(edits, key=lambda x: (x[0], x[1]), reverse=True):
        source = source[:a] + text + source[b:]
    return source

def _split_nl(source):
    return "\r\n" if "\r\n" in source else "\n"

def _split_change_index(card, phase):
    source = card.index_raw.decode("utf-8")
    a, b = card.index_span
    updated = (source[:a] + phase + source[b:]).encode()
    return {card.root / "index.md": (card.index_raw, updated)} if updated != card.index_raw else {}

def _split_assert_detail(card):
    compare(_split_safe(card.path), card.raw)

def plan_move_edits(card, state):
    if not isinstance(card, FolderIndexCard):
        if state not in STATUSES:
            raise ValueError("Неизвестный статус.")
        source = card.raw.decode("utf-8")
        a, b = card.status_span
        return {card.path: (card.raw, (source[:a] + state + source[b:]).encode())}
    _split_assert_detail(card)
    if state not in _SPLIT_BACK or card.archived:
        raise ValueError("Неизвестный статус или карточка в архиве.")
    return _split_change_index(card, _SPLIT_BACK[state])

def plan_archive_edits(card, archived):
    _split_assert_detail(card)
    if archived and card.status != "done":
        raise ValueError("Архивируются только завершённые задачи.")
    return _split_change_index(card, "архив" if archived else "готово")

def plan_journal_edits(card, note):
    _split_assert_detail(card)
    if not note.strip() or card.archived:
        raise ValueError("Введите запись в журнал активной карточки.")
    path = _split_safe(card.root / "log.md")
    initial = card.journal_raw if path.exists() or card.journal_raw else None
    source = card.journal_raw.decode("utf-8")
    nl = _split_nl(source)
    compact = " ".join(note.splitlines()).strip()
    entry = f"- [{_split_rel(card.root, card.path)}] " + stamp(compact).removeprefix("- ")
    return {path: (initial, (source + (nl if source and not source.endswith(nl) else "") + entry + nl).encode())}

def plan_folder_edit(card, fields, note, state):
    if fields["title"] != card.title:
        raise ValueError("Название хранится в имени папки. Переименование папок не включено.")
    _split_assert_detail(card)
    compare(_split_safe(card.root / "index.md"), card.index_raw)
    source, old, blocks = _split_data(card.raw)
    nl = _split_nl(source)
    edits, additions = [], []
    for key in ("tag", "deadline"):
        val = fields[key].strip()
        if "\n" in val or "\r" in val:
            raise ValueError("Теги и дедлайн должны быть однострочными.")
        if val == getattr(card, key):
            continue
        if key in old:
            edits.append((*old[key].span("v"), val))
        else:
            additions.append(f"- {_SPLIT_FIELDS[key]}: {val}")
    if additions:
        start = 1 if source.startswith("\ufeff") else 0
        edits.append((start, start, nl.join(additions) + nl))
    for key in _SPLIT_SECTIONS:
        if fields[key] == getattr(card,key):
            continue
        val = escaped_content(fields[key]).replace("\r\n", "\n").replace("\n", nl)
        if key in blocks:
            _, _, heading, stop, _ = blocks[key]
            edits.append((heading.end(), stop, nl * 2 + val + (nl * 2 if stop < len(source) else nl)))
        else:
            edits.append((len(source), len(source), nl * 2 + f"## {_SPLIT_SECTIONS[key]}" + nl * 2 + val + nl))
    raw = _split_patch(source, edits).encode()
    result = {card.path: (card.raw, raw)} if raw != card.raw else {}
    if state is not None and state != card.status:
        result.update(plan_move_edits(card, state))
    if note.strip():
        result.update(plan_journal_edits(card, note))
    return result

def new_card_path(root, title, section):
    if not split_enabled(root):
        return _SPLIT_ORIGINAL_PATH(root, title, section)
    path = _split_safe(root / "tasks" / _split_name(title) / "task.md")
    if path.parent.exists():
        raise ValueError("Папка задачи с таким названием уже есть.")
    return path

def plan_new(root, fields, section, note, path=None):
    if not split_enabled(root):
        return _SPLIT_ORIGINAL_NEW(root, fields, section, note, path)
    expected = new_card_path(root, fields["title"], section)
    if path is not None and path != expected:
        raise ValueError("Путь не соответствует имени папки задачи.")
    path = expected
    project = _split_name(section.name)
    fields = fields.copy()
    for key in ("tag","deadline"):
        if "\r" in fields[key] or "\n" in fields[key]:
            raise ValueError("Теги и дедлайн должны быть однострочными.")
    raw = (f"- Проект: {project}\n- Теги: {fields['tag']}\n- Дедлайн: {fields['deadline']}\n\n"
           f"## Описание\n\n{escaped_content(fields['description'])}\n\n"
           f"## Материалы\n\n{escaped_content(fields['sources'])}\n").encode()
    index = _split_safe(root / "index.md")
    before = index.read_bytes()
    src = before.decode("utf-8")
    nl = _split_nl(src)
    summary = " ".join(fields["description"].split()).replace("|","／")[:100]
    link = _split_rel(root, path)
    row = f"| [Задача]({link}) | план | {summary} |"
    rows = list(_SPLIT_ROW.finditer(src))
    if rows:
        stop = rows[-1].end()
        if src[stop-1:stop] == "\r":
            stop -= 1
        suffix = src[stop:] or nl
        index_after = src[:stop] + nl + row + suffix
    else:
        index_after = src.rstrip("\r\n") + nl + row + nl
    edits = {path:(None,raw),index:(before,index_after.encode())}
    if note.strip():
        log = _split_safe(root / "log.md")
        raw_log = log.read_bytes() if log.exists() else None
        old = (raw_log or b"").decode("utf-8")
        ln = _split_nl(old)
        entry = f"- [{link}] " + stamp(" ".join(note.splitlines())).removeprefix("- ")
        edits[log] = (raw_log,(old.rstrip("\r\n") + (ln if old else "") + entry + ln).encode())
    return edits

def plan_section(root, name, kind):
    if split_enabled(root):
        raise ValueError("В этой базе проект задаётся в MD-файле; отдельные папки разделов не создаются.")
    return _SPLIT_ORIGINAL_SECTION(root, name, kind)

def plan_section_type(root, name):
    if split_enabled(root):
        raise ValueError("Этот формат не поддерживает отдельные типы разделов.")
    return _SPLIT_ORIGINAL_TYPE(root, name)

class FolderIndexAdapter(StandardAdapter):
    id = "folder-index-v1"

    def supports(self, root):
        return split_enabled(root)

    def discover(self, root):
        return discover(root)

    def sections(self, root, existing):
        return sections_for(root, existing)

    def section_types(self, root):
        return []

    def can_create(self, root, section):
        return section.path.parent == Path("tasks")

    def can_rename(self, card):
        return False

    def new_card_path(self, root, title, section):
        return new_card_path(root, title, section)

    def plan_materials(self, root, path, section, inputs, has_git):
        return materials.plan_to(root, path, inputs, has_git, root / "raw/md-kanban" / path.parent.name)

    @staticmethod
    def _plan(card, files):
        return ChangeSet(files, guards={card.path: card.raw, card.root / "index.md": card.index_raw})

    def plan_move(self, card, status):
        return self._plan(card, plan_move_edits(card, status))

    def plan_archive(self, card, archived):
        return self._plan(card, plan_archive_edits(card, archived))

    def plan_note(self, card, note):
        return self._plan(card, plan_journal_edits(card, note))

    def plan_edit(self, card, fields, note, status):
        return self._plan(card, plan_folder_edit(card, fields, note, status))

    def plan_create(self, root, fields, section, note, path):
        return ChangeSet(plan_new(root, fields, section, note, path))

    def plan_section(self, root, name, kind):
        raise ValueError("Разделы здесь определяются полем «Проект».")

    def plan_section_type(self, root, name):
        raise ValueError("Этот формат не поддерживает отдельные типы разделов.")
