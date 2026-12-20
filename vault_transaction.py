"""Shared file transaction and receipt. Knows paths/bytes, not vault formats."""
from pathlib import Path
from typing import Callable
import materials
from vault_adapter import ChangeSet
from vault_fs import apply_section, compare, digest

def _validate_target(root: Path, path: Path):
    if (not path.is_absolute() or path == root or not path.is_relative_to(root)
            or path.resolve() != path or path.is_symlink()
            or {".git", ".hg", ".svn"}.intersection(path.relative_to(root).parts)):
        raise ValueError(f"Недопустимый путь записи: {path}.")

def _expect(path, before):
    if before is None:
        if path.exists() or path.is_symlink():
            raise ValueError(f"Файл уже существует: {path.name}.")
    else:
        compare(path, before)

def execute(root: Path, plan: ChangeSet, capture: Callable):
    """Return actual hashes and dirty flags for Git. Never perform a Git action."""
    if plan.files.keys() & plan.copies.keys():
        raise ValueError("Один путь указан и для записи, и для копирования.")
    expectations = plan.guards.copy()
    for path, pair in plan.files.items():
        before, _after = pair
        if path in expectations and expectations[path] != before:
            raise ValueError("Несовместимые ожидания для одного файла.")
        expectations[path] = before
    for target in plan.copies:
        if target in expectations and expectations[target] is not None:
            raise ValueError("Нельзя импортировать поверх существующего файла.")
        expectations[target] = None

    def verify(expected):
        for path, before in expected.items():
            _validate_target(root, path)
            _expect(path, before)

    verify(expectations)
    files = {path: pair for path, pair in plan.files.items() if pair[0] != pair[1]}
    if not (files or plan.copies):
        return {}, {}
    blocked = capture({**{p: before for p, (before, _) in files.items()}, **dict.fromkeys(plan.copies)})
    verify(expectations)
    with materials.copy_files(plan.copies) as copied:
        verify({p: before for p, before in expectations.items() if p not in plan.copies})
        apply_section(files)
    return {**{p: digest(after) for p, (_, after) in files.items()}, **copied}, blocked
