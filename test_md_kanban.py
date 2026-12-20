"""Integration checks using temporary files and a disposable Git remote."""

from pathlib import Path
import subprocess
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cards
import materials
from git_sync import GitError, github_auth, run_sync


def git(root, *args):
    return subprocess.check_output(["git", "-c", "core.quotepath=false", "-C", str(root), *args], text=True, stderr=subprocess.PIPE)


def provision(directory):
    root = directory / "base"
    remote = directory / "remote.git"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "init", "--bare", str(remote))
    git(root, "config", "user.name", "MD Kanban test")
    git(root, "config", "user.email", "md-kanban@example.invalid")
    git(root, "remote", "add", "origin", str(remote))
    return root, remote


LEGACY = (
    "# Проверить проект\r\n\r\n"
    "## Требования из письменного источника\r\n\r\n"
    "- Дисциплина: Вайб-кодинг.\r\n"
    "- Что нужно сделать: Проверить сценарий.\r\n"
    "- Срок: не указан.\r\n"
    "- Источник: [конспект](notes.md)\r\n\r\n"
    "## Выполнение\r\n\r\n"
    "- Статус: doing. Уже начато.\r\n"
    "- Следующий шаг: проверить запись.\r\n"
).encode()

TEMPLATE = """# Название задания или контрольной точки

## Требования из письменного источника

- Дисциплина: не указано
- Дата записи: не указано
- Источник: не указано
- Что нужно сделать: не указано
- Срок: не указано

## Выполнение

- Статус: todo
"""


class MarkdownTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "начальная.md"
        self.path.write_bytes(LEGACY)

    def test_move_preserves_bytes_and_checks_concurrent_updates(self):
        card = cards.parse_card(self.path, LEGACY, self.root)
        self.assertEqual(card.deadline, "")
        self.assertEqual(cards.move(card, "done"), LEGACY.replace(b"doing", b"done", 1))
        self.assertEqual(cards.discover(self.root)[0][0].status, "done")
        with self.assertRaises(ValueError):
            cards.move(card, "todo")

    def test_display_notes_and_sorting(self):
        self.path.write_bytes(LEGACY + "\r\n- Важность: 4\r\n- Срочность: 7\r\n".encode())
        invalid = self.root / "invalid.md"
        invalid.write_text("# Conflicting\n\n## Выполнение\n\n- Статус: done\n- Статус: todo")
        note = self.root / "note.md"
        note.write_text("# Обычная заметка\n\n```md\n## Выполнение\n- Статус: todo\n```")
        found, warnings = cards.discover(self.root)
        self.assertEqual([item.score for item in found], [11])
        self.assertEqual(len(warnings), 1)
        self.assertIn("invalid.md", warnings[0])

    def test_create_academic_card_and_edit_without_overwriting_requirements(self):
        discipline = "Вайб-кодинг"
        folder = self.root / cards.STUDY / discipline
        folder.mkdir(parents=True)
        template = self.root / cards.TEMPLATE
        template.parent.mkdir(parents=True)
        template.write_text(TEMPLATE)
        index = self.root / cards.INDEX
        index.write_text("# Список\n\n## Вайб-кодинг\n\n- [Старое](старое.md)\n\n## ROS\n")
        data = {"title": "Сделать прототип", "tag": discipline, "deadline": "2026-12-23",
                "description": "Собрать прототип.\n\nУточнить состояние.", "sources": "[ТЗ](https://example.test)"}
        edits = cards.plan_new(self.root, data, cards.Section(cards.STUDY / discipline), "Начальная запись")
        cards.create(edits)
        first = next(iter(edits))
        card = cards.parse_card(first, first.read_bytes(), self.root)
        self.assertEqual(card.status, "todo")
        self.assertEqual(card.description, data["description"])
        self.assertIn("Начальная запись", card.log)
        self.assertIn("[Сделать прототип]", index.read_text())
        data["deadline"] = ""
        data["description"] = "Новая формулировка"
        updated = cards.update(card, data, "Комментарий")
        new = cards.parse_card(first, updated, self.root)
        self.assertEqual(new.description, data["description"])
        self.assertEqual(new.deadline, "")
        self.assertIn("- Срок: 2026-12-23", updated.decode())
        self.assertIn("Комментарий", new.log)
        duplicate = next(iter(cards.plan_new(self.root, data, cards.Section(cards.STUDY / discipline), "")))
        self.assertNotEqual(first, duplicate)


    def test_project_cards_with_legacy_status_and_project_selection(self):
        projects = self.root / "projects"
        grape = projects / "orchard-fixture"
        robot = projects / "учебный-стенд"
        study = self.root / cards.STUDY / "ROS"
        for folder in (grape, robot, study):
            folder.mkdir(parents=True)
        sections = cards.sections_for(self.root)
        self.assertIn(cards.Section(grape.relative_to(self.root)), sections)
        self.assertIn(cards.Section(robot.relative_to(self.root)), sections)
        self.assertIn(cards.Section(study.relative_to(self.root)), sections)
        legacy = grape / "legacy.md"
        source = b"# Legacy\r\n\r\n- " + "Статус: **doing** — идёт проверка.".encode() + b"\r\n"
        legacy.write_bytes(source)
        card = cards.parse_card(legacy, source, self.root)
        self.assertEqual(card.tag, "orchard-fixture")
        self.assertEqual(card.section.key, "projects/orchard-fixture")
        self.assertEqual(cards.move(card, "done"), source.replace(b"doing", b"done"))
        missing_execution = (grape / "top-level.md")
        missing_execution.write_text("# Пример\n\n- Статус: todo.\n\n## Выполнение\n\n- Шаг оформлен.\n")
        found, warnings = cards.discover(self.root)
        self.assertEqual({value.path for value in found}, {legacy, self.path, missing_execution})
        self.assertFalse(warnings)
        fields = {"title": "Собрать прототип", "tag": "Проверка", "deadline": "",
                  "description": "Собрать", "sources": ""}
        edits = cards.plan_new(self.root, fields, cards.Section(Path("projects/учебный-стенд")), "")
        cards.create(edits)
        created = next(iter(edits))
        card = cards.parse_card(created, created.read_bytes(), self.root)
        self.assertEqual(created.parent, robot)
        self.assertEqual(card.section.name, "учебный-стенд")
        self.assertEqual(card.tag, "Проверка")


    def test_archive_round_trip_keeps_markdown_and_source(self):
        source_file = self.root / "notes.md"
        source_file.write_bytes(b"source attachment")
        before = LEGACY.replace(b"doing", b"done")
        self.path.write_bytes(before)
        card = cards.parse_card(self.path, before, self.root)
        archived = cards.set_archived(card, True)
        archived_card = cards.parse_card(self.path, archived, self.root)
        self.assertTrue(archived_card.archived)
        self.assertEqual(archived_card.sources, card.sources)
        self.assertEqual(archived_card.status, "done")
        self.assertEqual(source_file.read_bytes(), b"source attachment")
        self.assertEqual(cards.set_archived(archived_card, False), before)
        self.assertFalse(cards.discover(self.root)[0][0].archived)

    def test_create_sections_and_update_their_indexes(self):
        root_index = self.root / "index.md"
        root_index.write_text("# Разделы\n")
        study_index = self.root / cards.INDEX
        study_index.parent.mkdir(parents=True)
        study_index.write_text("# Учебные задания\n")
        template = self.root / cards.TEMPLATE
        template.parent.mkdir(parents=True)
        template.write_text(TEMPLATE)

        project, edits = cards.plan_section(self.root, "Стенд робота", cards.PROJECT_TYPE)
        cards.apply_section(edits)
        self.assertIn(project, cards.sections_for(self.root))
        self.assertTrue((self.root / project.path / "index.md").is_file())
        self.assertIn("Стенд робота", root_index.read_text())
        with self.assertRaises(ValueError):
            cards.plan_section(self.root, "Стенд робота", cards.PROJECT_TYPE)

        study, edits = cards.plan_section(self.root, "Динамика", cards.STUDY_TYPE)
        cards.apply_section(edits)
        self.assertIn(study, cards.sections_for(self.root))
        self.assertTrue((self.root / "raw/учеба/Динамика/.gitkeep").is_file())
        self.assertIn("## Динамика", study_index.read_text())
        with self.assertRaises(ValueError):
            cards.plan_section(self.root, "../escape", cards.PROJECT_TYPE)


    def test_custom_section_type_round_trip_and_legacy_paths(self):
        root_index = self.root / "index.md"
        root_index.write_text("# Разделы\n")
        kind, edits = cards.plan_section_type(self.root, "Личные дела")
        cards.apply_section(edits)
        self.assertIn(kind, cards.section_types_for(self.root))
        self.assertIn("Личные дела", root_index.read_text())
        with self.assertRaises(ValueError):
            cards.plan_section_type(self.root, "Личные дела")
        section, edits = cards.plan_section(self.root, "Дом", kind)
        cards.apply_section(edits)
        self.assertIn(section, cards.sections_for(self.root))
        self.assertNotIn(cards.Section(kind.path), cards.sections_for(self.root))
        self.assertIn("[Дом](%D0%94%D0%BE%D0%BC/index.md)", (self.root / kind.path / "index.md").read_text())
        fields = {"title": "Вещи для дома", "tag": "Дом", "deadline": "", "description": "", "sources": ""}
        edits = cards.plan_new(self.root, fields, section, "")
        cards.create(edits)
        created = next(iter(edits))
        card = next(item for item in cards.discover(self.root)[0] if item.path == created)
        self.assertEqual(card.section, section)
        self.assertEqual(card.section.label, "Личные дела / Дом")


    def test_academic_card_without_materials_and_legacy_source_display(self):
        discipline = "ROS"
        (self.root / cards.STUDY / discipline).mkdir(parents=True)
        template = self.root / cards.TEMPLATE
        template.parent.mkdir(parents=True)
        template.write_text(TEMPLATE)
        (self.root / cards.INDEX).write_text("# Учебные задания\n")
        fields = {"title": "Подготовить стенд", "tag": discipline, "deadline": "",
                  "description": "", "sources": ""}
        edits = cards.plan_new(self.root, fields, cards.Section(cards.STUDY / discipline), "")
        cards.apply_section(edits)
        path = next(iter(edits))
        card = cards.parse_card(path, path.read_bytes(), self.root)
        self.assertEqual(card.sources, "")
        self.assertIn("### Материалы", path.read_text())
        self.assertIn("- Источник: не указано", path.read_text())
        legacy = cards.parse_card(self.path, LEGACY, self.root)
        self.assertEqual(legacy.sources, "[конспект](notes.md)")

    def test_attach_files_without_overwriting_names_and_rollback(self):
        folder = self.root / "projects" / "Механика"
        folder.mkdir(parents=True)
        path = folder / "карточка.md"
        source_room = self.root.parent / (self.root.name + "-sources")
        source_room.mkdir()
        self.addCleanup(shutil.rmtree, source_room)
        original = source_room / "схема (версия 1).pdf"
        original.write_bytes(b"PDF attachment")
        other = source_room / "second"
        other.mkdir()
        another = other / original.name
        another.write_bytes(b"different document")
        section = cards.Section(folder.relative_to(self.root))
        plan = materials.plan(self.root, path, section, [original, another], False)
        self.assertEqual(len(plan.links), 2)
        self.assertIn("%28", plan.links[0])
        self.assertTrue(all(dest.is_relative_to(folder / "исходники") for dest in plan.copies))
        with self.assertRaisesRegex(ValueError, "test failure"):
            with materials.copy_files(plan.copies):
                raise ValueError("test failure")
        self.assertFalse(any(dest.exists() for dest in plan.copies))
        with materials.copy_files(plan.copies) as copied:
            self.assertEqual(set(copied.values()), {cards.digest(original.read_bytes()), cards.digest(another.read_bytes())})
        self.assertEqual({dest.read_bytes() for dest in plan.copies}, {original.read_bytes(), another.read_bytes()})
        same = materials.plan(self.root, path, section, [original], False)
        self.assertFalse(set(same.copies) & set(plan.copies))

    def test_inline_title_and_status_preserve_archive_source_fields(self):
        card = cards.parse_card(self.path, LEGACY, self.root)
        fields = {"title": "Другое название", "tag": "Разработка", "deadline": "",
                  "description": "Сделано", "sources": card.sources}
        raw = cards.updated_bytes(card, fields, "Проверено", "done")
        updated = cards.parse_card(self.path, raw, self.root)
        self.assertEqual((updated.title, updated.status), ("Другое название", "done"))
        self.assertIn("- Статус: done. Уже начато.", raw.decode())
        self.assertIn("- Источник: [конспект](notes.md)", raw.decode())
        self.assertEqual(updated.sources, card.sources)


class GitTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.root, self.remote = provision(self.directory)
        self.card = self.root / "первая.md"
        self.other = self.root / "другой.md"
        self.card.write_bytes(LEGACY)
        self.other.write_text("before")
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "Initial")
        git(self.root, "push", "-u", "origin", "main")
        self.reports = []

    def sync(self, action, pending=None):
        def committed(paths, made_commit):
            self.reports.append((paths, made_commit))
        return run_sync(self.root, action, pending or {}, "", "",
                        lambda *event: self.reports.append(event), committed)

    def test_pull_commit_push_and_preserve_unrelated_index(self):
        self.assertIn("актуальна", self.sync("pull"))
        self.other.write_text("keep staged")
        git(self.root, "add", self.other.name)
        parsed = cards.parse_card(self.card, self.card.read_bytes(), self.root)
        updated = cards.move(parsed, "done")
        pending = {self.card.name: {"digest": cards.digest(updated), "blocked": False}}
        self.assertIn("коммит создан", self.sync("commit", pending))
        self.assertEqual(git(self.root, "diff", "--cached", "--name-only").strip(), self.other.name)
        self.assertNotEqual(git(self.root, "rev-parse", "HEAD"), git(self.root, "rev-parse", "origin/main"))
        self.assertIn("отправлены", self.sync("push"))
        self.assertEqual(git(self.root, "rev-parse", "HEAD"), git(self.root, "rev-parse", "origin/main"))
        peer = self.directory / "peer"
        git(self.directory, "clone", "-b", "main", str(self.remote), str(peer))
        git(peer, "config", "user.name", "Peer")
        git(peer, "config", "user.email", "peer@example.invalid")
        new = peer / "remote-card.md"
        new.write_bytes(LEGACY)
        git(peer, "add", new.name)
        git(peer, "commit", "-m", "Remote update")
        git(peer, "push")
        self.assertIn("обновлена", self.sync("pull"))
        self.assertTrue((self.root / new.name).exists())
        self.assertEqual(git(self.root, "diff", "--cached", "--name-only").strip(), self.other.name)

    def test_new_card_and_concurrent_external_edit(self):
        fresh = self.root / "новая.md"
        fresh.write_bytes(LEGACY)
        pending = {
            fresh.name: {"digest": cards.digest(LEGACY), "blocked": False},
            self.card.name: {"digest": cards.digest(LEGACY), "blocked": False},
        }
        self.card.write_bytes(LEGACY + b"external")
        self.assertIn("Пропущено", self.sync("commit", pending))
        self.assertIn(fresh.name, git(self.root, "show", "--format=", "--name-only", "HEAD"))
        self.assertIn(b"external", self.card.read_bytes())

    def add_remote_commit(self, name, body):
        peer = self.directory / "peer"
        git(self.directory, "clone", "-b", "main", str(self.remote), str(peer))
        git(peer, "config", "user.name", "Peer")
        git(peer, "config", "user.email", "peer@example.invalid")
        (peer / name).write_bytes(body)
        git(peer, "add", "--", name)
        git(peer, "commit", "-m", "Remote update")
        git(peer, "push")
        return git(peer, "rev-parse", "HEAD").strip()

    def test_push_integrates_non_conflicting_divergence(self):
        remote_head = self.add_remote_commit("remote-only.md", b"# Remote")
        parsed = cards.parse_card(self.card, self.card.read_bytes(), self.root)
        updated = cards.move(parsed, "done")
        pending = {self.card.name: {"digest": cards.digest(updated), "blocked": False}}
        self.sync("commit", pending)
        local_head = git(self.root, "rev-parse", "HEAD").strip()
        with self.assertRaisesRegex(GitError, "ветки разошлись"):
            self.sync("pull")
        self.assertIn("Ветки объединены", self.sync("push"))
        tip, *parents = git(self.root, "rev-list", "--parents", "-n", "1", "HEAD").split()
        self.assertEqual(parents, [local_head, remote_head])
        self.assertEqual(tip, git(self.root, "rev-parse", "origin/main").strip())
        self.assertEqual(self.card.read_bytes(), updated)
        self.assertTrue((self.root / "remote-only.md").is_file())

    def test_push_reports_conflicts_without_modifying_worktree(self):
        remote_head = self.add_remote_commit(self.card.name, LEGACY.replace(b"doing", b"todo"))
        parsed = cards.parse_card(self.card, self.card.read_bytes(), self.root)
        updated = cards.move(parsed, "done")
        pending = {self.card.name: {"digest": cards.digest(updated), "blocked": False}}
        self.sync("commit", pending)
        local_head = git(self.root, "rev-parse", "HEAD").strip()
        with self.assertRaisesRegex(GitError, "Нужно разрешить конфликты Git") as failure:
            self.sync("push")
        self.assertIn(self.card.name, str(failure.exception))
        self.assertEqual(self.card.read_bytes(), updated)
        self.assertEqual(git(self.root, "status", "--porcelain"), "")
        self.assertEqual(git(self.root, "rev-parse", "HEAD").strip(), local_head)
        self.assertEqual(git(self.root, "rev-parse", "origin/main").strip(), remote_head)

    @unittest.skipUnless(shutil.which("git-lfs"), "Git LFS unavailable")
    def test_lfs_material_commits_as_pointer_and_keeps_working_file(self):
        git(self.root, "lfs", "install", "--local")
        original = self.directory / "панель.step"
        original.write_bytes(b"ISOTEST DATA")
        section = cards.Section(Path("."))
        plan = materials.plan(self.root, self.card, section, [original], True)
        with materials.copy_files(plan.copies) as hashes:
            cards.apply_section(plan.attributes)
        pending = {str(path.relative_to(self.root)): {"digest": sha, "blocked": False}
                   for path, sha in hashes.items()}
        for path, (_, raw) in plan.attributes.items():
            pending[str(path.relative_to(self.root))] = {"digest": cards.digest(raw), "blocked": False}
        self.sync("commit", pending)
        target = next(iter(plan.copies))
        committed = git(self.root, "show", f"HEAD:{target.relative_to(self.root)}")
        self.assertTrue(committed.startswith("version https://git-lfs.github.com/spec/v1\n"))
        self.assertEqual(original.read_bytes(), target.read_bytes())
        self.assertIn("отправлены", self.sync("push"))
        oid = cards.digest(original.read_bytes())
        self.assertTrue(any(path.name == oid for path in (self.remote / "lfs/objects").rglob("*")))

    def test_missing_lfs_preserves_local_commit_and_hook(self):
        import git_sync
        hook = self.root / ".git/hooks/pre-push"
        script = b"#!/bin/sh\ngit lfs pre-push \"$@\"\n"
        hook.write_bytes(script)
        hook.chmod(0o755)
        initial = git(self.root, "rev-parse", "origin/main")
        parsed = cards.parse_card(self.card, self.card.read_bytes(), self.root)
        updated = cards.move(parsed, "done")
        pending = {self.card.name: {"digest": cards.digest(updated), "blocked": False}}
        real_git = git_sync.git

        def without_lfs(root, *args, **kwargs):
            if args == ("lfs", "version"):
                raise GitError("git-lfs missing")
            return real_git(root, *args, **kwargs)

        with patch.object(git_sync, "git", side_effect=without_lfs):
            with self.assertRaisesRegex(GitError, "sudo apt install git-lfs"):
                self.sync("push", pending)
        self.assertEqual(git(self.root, "rev-parse", "origin/main"), initial)
        self.assertNotEqual(git(self.root, "rev-parse", "HEAD"), initial)
        self.assertEqual(hook.read_bytes(), script)

    def test_token_is_only_selected_for_exact_github_https(self):
        self.assertEqual(github_auth("https://github.com/account/repo.git", "a", "secret"), ("a", "secret"))
        self.assertIsNone(github_auth("https://github.com.example.com/account/repo.git", "a", "secret"))
        self.assertIsNone(github_auth("git@github.com:account/repo.git", "a", "secret"))
        with self.assertRaises(GitError):
            github_auth("https://github.com/account/repo.git", "", "secret")


if __name__ == "__main__":
    unittest.main()
