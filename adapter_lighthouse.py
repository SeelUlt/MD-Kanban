from pathlib import Path
import re
from cards import (Card, Section, STATUSES, split_sections, stamp, parse_card,
                   move, updated_bytes, append_journal, set_archived, plan_new, new_card_path)
import cards
from default_adapter import StandardAdapter
from vault_adapter import ChangeSet
import materials

# Test-only adapter for the synthetic Lighthouse vault, not general YAML.

_LIGHTHOUSE = "# Правила вымышленной базы команды маяка"
_PHASES = {"idea": "todo", "active": "doing", "shipped": "done"}
_PHASE_BACK = {status: word for word, status in _PHASES.items()}
_STANDARD_PARSE, _STANDARD_MOVE = parse_card, move
_STANDARD_EDIT, _STANDARD_LOG = updated_bytes, append_journal
_STANDARD_ARCHIVE, _STANDARD_NEW = set_archived, plan_new
_LH_FRONT = re.compile(r"\A\ufeff?---[ \t]*\r?\n(?P<header>.*?)^---[ \t]*\r?(?:\n|$)", re.S | re.M)
_LH_FIELDS = ("kind", "phase", "hidden", "topic", "due")
_LH_BLOCKS = {"description": "Brief", "sources": "References", "log": "Timeline"}

def _lh_enabled(root, path):
    marker = root / "AGENTS.md"
    return (
        path.is_relative_to(root / "sprints")
        and marker.is_file() and not marker.is_symlink()
        and marker.read_text(encoding="utf-8").splitlines()[:1] == [_LIGHTHOUSE]
    )

def _lh_fields(source, front):
    found = {}
    for key in _LH_FIELDS:
        matches = list(re.finditer(
            rf"(?m)^{key}:[ \t]*(?P<value>[^\r\n]*?)[ \t]*\r?$",
            source,  # restrict to the exact frontmatter span below
        ))
        matches = [m for m in matches if front.start("header") <= m.start() < front.end("header")]
        if len(matches) > 1:
            raise ValueError(f"Дублированное поле {key}.")
        if matches:
            found[key] = matches[0]
    return found

def _lh_blocks(source, front):
    sections = [item for item in split_sections(source) if item[2].start() >= front.end()]
    title = [item for item in sections if item[0] == 1]
    result = {}
    for name in _LH_BLOCKS.values():
        hits = [item for item in sections if item[:2] == (2, name)]
        if len(hits) > 1:
            raise ValueError(f"Дублированный раздел {name}.")
        if hits:
            result[name] = hits[0]
    return title, result

def parse_card(path, raw, root, custom_types=None):
    if not _lh_enabled(root, path):
        return _STANDARD_PARSE(path, raw, root, custom_types)
    source = raw.decode("utf-8")
    front = _LH_FRONT.match(source)
    if not front:
        return None
    if not re.search(r"(?m)^kind:[ \t]*task[ \t]*\r?$", front["header"]):
        return None
    f = _lh_fields(source, front)
    if any(key not in f for key in ("phase", "hidden")):
        raise ValueError("У задачи отсутствует phase или hidden.")
    if f["phase"]["value"] not in _PHASES or f["hidden"]["value"] not in {"yes", "no"}:
        raise ValueError("Неизвестный phase или hidden.")
    title, blocks = _lh_blocks(source, front)
    if len(title) != 1:
        raise ValueError("Требуется ровно один заголовок первого уровня.")
    t = title[0]
    result = {field: source[blocks[key][2].end():blocks[key][3]].strip()
              if key in blocks else "" for field, key in _LH_BLOCKS.items()}
    return Card(path=path, raw=raw, title=t[1], status=_PHASES[f["phase"]["value"]],
                archived=f["hidden"]["value"] == "yes", section=Section(path.relative_to(root).parent),
                tag=f["topic"]["value"] if "topic" in f else "",
                deadline=f["due"]["value"] if "due" in f else "",
                status_span=f["phase"].span("value"), title_span=t[2].span(2), score=None, **result)

def _lh_card(card):
    root = card.path
    for _ in range(len(card.section.path.parts) + 1):
        root = root.parent
    return _lh_enabled(root, card.path)

def _lh_apply(source, changes):
    for start, end, value in sorted(changes, key=lambda e: (e[0], e[1]), reverse=True):
        source = source[:start] + value + source[end:]
    return source

def _lh_line(value):
    stripped = value.strip()
    if any(c in stripped for c in "\r\n#") or ": " in stripped or (
        stripped and stripped[0] in "-?:,[]{}&*!|>'\"%@\x60"
    ):
        raise ValueError("Нужно простое однострочное значение без управляющего синтаксиса YAML.")
    return stripped

def _lh_text(value, nl):
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    return re.sub(r"(?m)^([ \t]{0,3})(#{1,2})(?=[ \t])", r"\1\\\2", text).replace("\n", nl)

def move(card, destination):
    if not _lh_card(card):
        raise ValueError("Карточка не принадлежит адаптеру «Мастерская маяка».")
    if destination not in _PHASE_BACK:
        raise ValueError("Неизвестный статус.")
    source = card.raw.decode("utf-8")
    raw = _lh_apply(source, [(*card.status_span, _PHASE_BACK[destination])]).encode()
    return raw

def set_archived(card, archived):
    if not _lh_card(card):
        raise ValueError("Карточка не принадлежит адаптеру «Мастерская маяка».")
    if card.archived == archived:
        return card.raw
    if archived and card.status != "done":
        raise ValueError("Архивируются только завершённые задачи.")
    source = card.raw.decode("utf-8")
    front = _LH_FRONT.match(source)
    m = _lh_fields(source, front)["hidden"]
    raw = _lh_apply(source, [(*m.span("value"), "yes" if archived else "no")]).encode()
    return raw

def _lh_append(source, note, nl):
    front = _LH_FRONT.match(source)
    _, blocks = _lh_blocks(source, front)
    line = stamp(" ".join(note.splitlines()).strip())
    if "Timeline" not in blocks:
        return source + (nl if source.endswith(nl) else nl * 2) + "## Timeline" + nl * 2 + line + nl
    _, _, heading, stop, _ = blocks["Timeline"]
    segment = source[heading.end():stop]
    offset = heading.end() + len(segment.rstrip("\r\n"))
    return source[:offset] + nl + line + source[offset:] if offset > heading.end() else (
        source[:heading.end()] + nl * 2 + line + source[heading.end():]
    )

def append_journal(card, note):
    if not _lh_card(card):
        raise ValueError("Карточка не принадлежит адаптеру «Мастерская маяка».")
    if not note.strip() or card.archived:
        raise ValueError("Введите запись в журнал активной карточки.")
    source = card.raw.decode("utf-8")
    raw = _lh_append(source, note, "\r\n" if "\r\n" in source else "\n").encode()
    return raw

def updated_bytes(card, fields, note, status=None):
    if not _lh_card(card):
        raise ValueError("Карточка не принадлежит адаптеру «Мастерская маяка».")
    source = card.raw.decode("utf-8")
    front = _LH_FRONT.match(source)
    meta = _lh_fields(source, front)
    _, blocks = _lh_blocks(source, front)
    nl = "\r\n" if "\r\n" in source else "\n"
    edits, new_metadata, new_blocks = [], [], []
    if status is not None and status not in _PHASE_BACK:
        raise ValueError("Неизвестный статус.")
    if status is not None and status != card.status:
        edits.append((*card.status_span, _PHASE_BACK[status]))
    if fields["title"] != card.title:
        if not fields["title"].strip() or "\n" in fields["title"] or "\r" in fields["title"]:
            raise ValueError("Название должно быть однострочным.")
        edits.append((*card.title_span, fields["title"].strip()))
    for field, key in (("tag", "topic"), ("deadline", "due")):
        if fields[field] != getattr(card, field):
            val = _lh_line(fields[field])
            if key in meta:
                edits.append((*meta[key].span("value"), val))
            elif val:
                new_metadata.append(f"{key}: {val}" + nl)
    if new_metadata:
        edits.append((front.end("header"), front.end("header"), "".join(new_metadata)))
    for field in ("description", "sources"):
        if fields[field] != getattr(card, field):
            name = _LH_BLOCKS[field]
            val = _lh_text(fields[field], nl)
            if name in blocks:
                _, _, heading, stop, _ = blocks[name]
                edits.append((heading.end(), stop, nl * 2 + val + (nl * 2 if stop < len(source) else nl)))
            else:
                new_blocks.append("## " + name + nl * 2 + val + nl)
    source = _lh_apply(source, edits)
    if new_blocks:
        source += (nl if source.endswith(nl) else nl * 2) + nl.join(new_blocks)
    if note.strip():
        source = _lh_append(source, note, nl)
    return source.encode()

def plan_new(root, fields, section, note, path=None):
    candidate = path or root / section.path / "_probe.md"
    if not _lh_enabled(root, candidate):
        return _STANDARD_NEW(root, fields, section, note, path)
    path = path or new_card_path(root, fields["title"], section)
    if (path.parent != root / section.path or path.parent.resolve() != path.parent
            or not path.is_relative_to(root / "sprints") or path.is_symlink()
            or path.suffix.lower() != ".md" or path.exists()):
        raise ValueError("Путь должен указывать на новый Markdown-файл внутри раздела.")
    title, topic, due = (fields[k].strip() for k in ("title", "tag", "deadline"))
    if not title or any(c in title for c in "\r\n"):
        raise ValueError("Название должно быть однострочным.")
    history = stamp("Карточка создана в MD Kanban.")
    if note.strip():
        history += "\n" + stamp(" ".join(note.splitlines()).strip())
    optional = f"due: {_lh_line(due)}\n" if due else ""
    raw = (
        f"---\nkind: task\nphase: idea\nhidden: no\ntopic: {_lh_line(topic)}\n{optional}---\n\n"
        f"# {title}\n\n## Brief\n\n{_lh_text(fields['description'], chr(10))}\n\n"
        f"## References\n\n{_lh_text(fields['sources'], chr(10))}\n\n## Timeline\n\n{history}\n"
    ).encode()
    if not parse_card(path, raw, root):
        raise ValueError("Не удалось собрать карточку.")
    return {path: (None, raw)}

class LighthouseAdapter(StandardAdapter):
    id = "lighthouse-phase"
    multiple_tags = False

    def accepts_tag(self, tag):
        if not super().accepts_tag(tag):
            return False
        try:
            _lh_line(tag)
        except ValueError:
            return False
        return True

    def supports(self, root):
        marker = root / "AGENTS.md"
        if marker.is_symlink() or marker.resolve() != marker or not marker.is_file():
            return False
        with marker.open(encoding="utf-8", errors="replace") as stream:
            return stream.readline(256).rstrip("\r\n") == _LIGHTHOUSE

    def discover(self, root):
        return cards.discover(root, parse_card)

    def plan_move(self, card, status):
        return self._single(card, move(card, status)) if _lh_card(card) else super().plan_move(card, status)

    def plan_archive(self, card, archived):
        return self._single(card, set_archived(card, archived)) if _lh_card(card) else super().plan_archive(card, archived)

    def plan_note(self, card, note):
        return self._single(card, append_journal(card, note)) if _lh_card(card) else super().plan_note(card, note)

    def plan_edit(self, card, fields, note, status):
        return self._single(card, updated_bytes(card, fields, note, status)) if _lh_card(card) else super().plan_edit(card, fields, note, status)

    def plan_create(self, root, fields, section, note, path):
        return ChangeSet(plan_new(root, fields, section, note, path))

    def plan_materials(self, root, path, section, inputs, has_git):
        if _lh_enabled(root, path):
            return materials.plan_to(root, path, inputs, has_git, root / "raw/md-kanban" / path.stem)
        return super().plan_materials(root, path, section, inputs, has_git)
