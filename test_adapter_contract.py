from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cards
import materials
import adapter_lighthouse as lh_module
import adapter_folder_index as fi_module
from adapter_registry import select_adapter
from adapter_test_fixtures import write_fixture
from vault_adapter import ChangeSet
from vault_transaction import execute
import test_final_features as tf
from test_final_features import git, local_identity

class _Common:
    def apply(self, plan):
        return execute(self.root, plan, lambda inputs: {})

class ChangeSetTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.a = self.root / "index.md"
        self.a.write_bytes(b"before\n")

    def test_adapter_contract_does_not_track_read_only_guards(self):
        b = self.root / "tasks" / "new.md"
        seen = {}
        def capture(inputs):
            seen.update(inputs)
            return {"tasks/new.md": False}
        hashes, blocked = execute(self.root, ChangeSet({b:(None,b"new")}, guards={self.a:b"before\n"}),capture)
        self.assertEqual(set(hashes), {b})
        self.assertEqual(seen, {b:None})
        self.assertEqual(blocked, {"tasks/new.md":False})

    def test_adapter_contract_refuses_external_and_git_destinations(self):
        for bad in (self.root / "../outside", self.root / ".git/config"):
            with self.assertRaises(ValueError):
                execute(self.root, ChangeSet({bad:(None,b"no")}),lambda _: {})
        self.assertEqual(self.a.read_bytes(), b"before\n")

    def test_adapter_contract_rechecks_dependencies_after_capture(self):
        b = self.root / "tasks" / "no.md"
        def capture(_):
            self.a.write_bytes(b"changed externally")
            return {}
        with self.assertRaises(ValueError):
            execute(self.root, ChangeSet({b:(None,b"new")}, guards={self.a:b"before\n"}),capture)
        self.assertFalse(b.exists())
        self.assertEqual(self.a.read_bytes(),b"changed externally")

    def test_adapter_contract_rolls_back_first_write_if_later_file_changes(self):
        import vault_fs
        b = self.root / "log.md"
        b.write_bytes(b"old log")
        original_replace = vault_fs.replace
        def competing_writer(path, before, after):
            if path == b:
                b.write_bytes(b"other writer")
            return original_replace(path, before, after)
        plan = ChangeSet({self.a:(b"before" + bytes([10]),b"new index"), b:(b"old log",b"new log")})
        with patch.object(vault_fs, "replace", competing_writer):
            with self.assertRaises(ValueError):
                execute(self.root, plan, lambda _: {})
        self.assertEqual(self.a.read_bytes(),b"before" + bytes([10]))
        self.assertEqual(b.read_bytes(),b"other writer")

    def test_adapter_registry_does_not_load_code_from_a_vault(self):
        (self.root / "adapter_registry.py").write_text("raise RuntimeError('must never import')")
        self.assertEqual(select_adapter(self.root).id,"standard")
        write_fixture("folder_index",self.root)
        (self.root/"AGENTS.md").write_text("# Правила вымышленной базы команды маяка\n")
        with self.assertRaises(ValueError):
            select_adapter(self.root)

class LighthouseAdapterTest(_Common, tf.BoardTest):
    # Reuse Qt helpers, not standard test cases in this subclass.
    def setUp(self):
        super().setUp()
        self.root = self.path / "lighthouse"
        self.root.mkdir()
        write_fixture("lighthouse", self.root)
        self.format_adapter = select_adapter(self.root)
        self.file = self.root / "sprints/active.md"
        self.initial = self.file.read_bytes()

    def card(self, path=None):
        path = path or self.file
        return lh_module.parse_card(path, path.read_bytes(), self.root)

    def test_adapter_lh_discovery(self):
        (self.root / "sprints/linked.md").symlink_to(self.file)
        items, warnings = self.format_adapter.discover(self.root)
        self.assertEqual({c.path.name: (c.status, c.archived) for c in items},
                         {"idea.md": ("todo", False), "active.md": ("doing", False),
                          "archived.md": ("done", True)})
        self.assertEqual({w.split(" — ")[0] for w in warnings},
                         {"sprints/ambiguous.md", "sprints/unknown.md"})
        self.assertEqual(self.card().title, "Проверить линзу 🧪")
        self.assertEqual(self.card().deadline, "2027-01-15")
        self.assertEqual(self.card(self.root / "sprints/idea.md").deadline, "")

    def test_adapter_lh_qt_drop_exact_diff_and_reopen(self):
        git(self.root, "init", "-b", "main")
        local_identity(self.root)
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "Original fixtures")
        board = self.board()
        self.assertEqual([board.columns[key].count() for key in cards.STATUSES], [1, 1, 0])
        self.drop(board, self.file)
        self.assertEqual([board.columns[key].count() for key in cards.STATUSES], [1, 0, 1])
        self.assertEqual(self.file.read_bytes(), self.initial.replace(b"phase: active\r\n", b"phase: shipped\r\n", 1))
        self.assertEqual(git(self.root, "diff", "--name-only").strip(), "sprints/active.md")
        self.assertEqual(git(self.root, "diff", "--numstat").split()[:2], ["1", "1"])
        board.force_close = True
        board.close()
        self.assertEqual(self.board().known_cards[str(self.file)].status, "done")
        import sys
        import subprocess
        launch = (
            "from pathlib import Path; import sys, adapter_registry; "
            "root=Path(sys.argv[1]); p=root/'sprints/active.md'; "
            "print(next(c.status for c in adapter_registry.select_adapter(root).discover(root)[0] if c.path == p))"
        )
        self.assertEqual(subprocess.check_output([sys.executable, "-c", launch, str(self.root)], text=True).strip(), "done")

    def test_adapter_lh_concurrent_edit_not_overwritten(self):
        old = self.card()
        new = self.initial + b"\r\nExternal note\r\n"
        self.file.write_bytes(new)
        with self.assertRaises(ValueError):
            self.apply(self.format_adapter.plan_move(old,"done"))
        self.assertEqual(self.file.read_bytes(), new)

    def test_adapter_lh_archive_and_restore_exact(self):
        path = self.root / "sprints/archived.md"
        initial = path.read_bytes()
        self.apply(self.format_adapter.plan_archive(self.card(path), False))
        restored = path.read_bytes()
        self.assertEqual(restored, initial.replace(b"hidden: yes\n", b"hidden: no\n", 1))
        self.assertFalse(self.card(path).archived)
        self.apply(self.format_adapter.plan_archive(self.card(path), True))
        self.assertEqual(path.read_bytes(), initial)
        with self.assertRaises(ValueError):
            self.format_adapter.plan_archive(self.card(), True)

    def test_adapter_lh_edit_optional_and_preserve_unrelated(self):
        path = self.root / "sprints/idea.md"
        c = self.card(path)
        fields = {k: getattr(c, k) for k in ("title", "tag", "deadline", "description", "sources")}
        fields.update(title="Проверить зеркало", tag="механика", deadline="2027-02-01")
        self.apply(self.format_adapter.plan_edit(c, fields, "", None))
        new = self.card(path)
        self.assertEqual((new.title, new.tag, new.deadline), ("Проверить зеркало", "механика", "2027-02-01"))
        self.assertEqual((new.description, new.sources, new.log), (c.description, c.sources, c.log))
        c = self.card()
        fields = {k: getattr(c, k) for k in ("title", "tag", "deadline", "description", "sources")}
        fields.update(description="Новая заметка\nВторая строка", sources="- [Паспорт](../index.md)")
        self.apply(self.format_adapter.plan_edit(c, fields, "", None))
        result = self.file.read_bytes()
        self.assertTrue(result.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"unknown: keep-me\r\n", result)
        self.assertNotIn(b"\n", result.replace(b"\r\n", b""))
        self.assertIn("Паспорт", self.card().sources)
        self.assertIn("Вторая строка", self.card().description)
        self.assertEqual(self.card().log, c.log)

    def test_adapter_lh_journal_exact(self):
        c = self.card()
        with patch.object(lh_module, "stamp", lambda n: "- timestamp " + n):
            self.apply(self.format_adapter.plan_note(c, "Тест\nжурнала"))
        new = self.file.read_bytes()
        expected = self.initial.rstrip(b"\r\n") + "\r\n- timestamp Тест журнала\r\n".encode()
        self.assertEqual(new, expected)

    def test_adapter_lh_create_and_path_guard(self):
        fields = {"title": "Новая линза Ω", "description": "Сделать эскиз",
                  "tag": "оптика", "deadline": "", "sources": ""}
        section = cards.Section(Path("sprints"))
        nested = self.root / "sprints" / "north"
        nested.mkdir()
        nested_section = cards.Section(Path("sprints/north"))
        raw_before = (self.root / "index.md").read_bytes()
        path = self.format_adapter.new_card_path(self.root, fields["title"], nested_section)
        self.apply(self.format_adapter.plan_create(self.root, fields, nested_section, "Создано на VM", path))
        c = self.card(path)
        self.assertEqual((c.status, c.title, c.deadline, c.sources), ("todo", fields["title"], "", ""))
        self.assertEqual(c.section.path, Path("sprints/north"))
        self.assertIn("Создано на VM", c.log)
        self.assertEqual((self.root / "index.md").read_bytes(), raw_before)
        with self.assertRaises(ValueError):
            self.format_adapter.plan_create(self.root, fields, section, "", self.root / "sprints/../escape.md")

    def test_adapter_lh_adapter_is_not_applied_to_standard_base(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as td:
            root = Path(td)
            p = root / "task.md"
            p.write_text("# Standard\n\n## Выполнение\n\n- Статус: doing\n")
            c = cards.parse_card(p, p.read_bytes(), root)
            cards.move(c, "done")
            self.assertIn("- Статус: done", p.read_text())

# Inherit helpers without picking up the standard tests a second time.
for _name in dir(tf.BoardTest):
    if _name.startswith("test_") and callable(getattr(tf.BoardTest, _name)) and _name not in LighthouseAdapterTest.__dict__:
        setattr(LighthouseAdapterTest, _name, None)

class FolderIndexAdapterTest(_Common, tf.BoardTest):
    def setUp(self):
        super().setUp()
        self.root = self.path / "folder-index"
        self.root.mkdir()
        write_fixture("folder_index", self.root)
        self.format_adapter = select_adapter(self.root)
        self.file = self.root/"tasks/Проверить линзу 🧪/task.md"
        self.idx = self.root/"index.md"
        self.log = self.root/"log.md"
        self.initial = self.file.read_bytes()
        self.index_bytes = self.idx.read_bytes()
        self.log_bytes = self.log.read_bytes()
        self.raw_asset = self.root/"raw/линза.png"

    def card(self, path=None):
        path = path or self.file
        return fi_module.parse_card(path, path.read_bytes(), self.root)

    def commit_fixture(self):
        git(self.root, "init", "-b", "main")
        local_identity(self.root)
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "Original folder-index fixture")

    def snapshot(self):
        return {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*")
                if p.is_file() and ".git" not in p.relative_to(self.root).parts}

    def fields(self, card=None):
        c = card or self.card()
        return {name:getattr(c,name) for name in ("title","tag","deadline","description","sources")}

    def test_adapter_folder_discovery(self):
        items,warnings = self.format_adapter.discover(self.root)
        self.assertEqual(len(items),4)
        self.assertEqual(len(warnings),2)
        names={c.title:(c.status,c.archived) for c in items}
        self.assertEqual(names,{"Собрать макет":("todo",False), "Проверить линзу 🧪":("doing",False),
                                "Настроить датчик":("done",False), "Старый стенд":("done",True)})
        c=self.card()
        self.assertEqual((c.section.name,c.tag,c.deadline),("Оптика","пилот, линза","2027-01-15"))
        self.assertIn("Проверить линзу на стенде",c.description)
        self.assertIn("Старое событие",c.log)
        self.assertNotIn("Чужая запись",c.log)
        self.assertNotIn("Внутренний документ",names)
        from urllib.parse import unquote
        raw_link=materials.display_line(c.sources)[1]
        self.assertEqual((c.path.parent/unquote(raw_link)).resolve().read_bytes(), self.raw_asset.read_bytes())

    def test_adapter_drop_writes_and_commits_index_only(self):
        self.commit_fixture()
        baseline=self.snapshot()
        board=self.board()
        self.assertEqual([board.columns[s].count() for s in cards.STATUSES],[1,1,1])
        self.drop(board,self.file)
        self.assertEqual([board.columns[s].count() for s in cards.STATUSES],[1,0,2])
        self.assertEqual(set(board.pending), {"index.md"})
        old="| работа | Проверить линзу на стенде.".encode()
        new="| готово | Проверить линзу на стенде.".encode()
        expected=dict(baseline)
        expected[Path("index.md")]=self.index_bytes.replace(old,new,1)
        self.assertEqual(self.snapshot(),expected)
        self.assertEqual(git(self.root,"diff","--name-only").strip(),"index.md")
        self.assertEqual(git(self.root,"diff","--numstat").split()[:2],["1","1"])
        board.start_git("commit")
        self.wait_for(lambda: board.worker is None)
        self.assertFalse(board.pending)
        self.assertEqual(git(self.root,"show","--format=","--name-only","HEAD").strip(),"index.md")
        self.assertEqual(self.board().known_cards[str(self.file)].status,"done")
        import sys, subprocess
        cmd=("from pathlib import Path; import sys,adapter_registry; p=Path(sys.argv[1]); "
             "print([c.status for c in adapter_registry.select_adapter(p).discover(p)[0] if c.title == 'Проверить линзу 🧪'][0])")
        self.assertEqual(subprocess.check_output([sys.executable,"-c",cmd,str(self.root)],text=True).strip(),"done")

    def test_adapter_archive_touches_index_only(self):
        before=self.snapshot()
        board=self.board()
        path=self.root/"tasks/Настроить датчик/task.md"
        self.assertTrue(board.archive_card(self.card(path),True))
        self.assertTrue(self.card(path).archived)
        self.assertEqual(set(board.pending),{"index.md"})
        after=self.snapshot()
        self.assertEqual({k for k in before if before[k]!=after[k]},{Path("index.md")})
        self.assertTrue(board.archive_card(self.card(path),False))
        self.assertEqual(self.snapshot(),before)

    def test_adapter_journal_appends_to_global_log(self):
        before=self.snapshot()
        board=self.board()
        c=board.append_note(board,self.card(),"Новая запись\nв журнале")
        self.assertIsNotNone(c)
        after=self.snapshot()
        self.assertEqual({k for k in before if before[k]!=after[k]},{Path("log.md")})
        self.assertTrue(after[Path("log.md")].startswith(self.log_bytes))
        self.assertIn("Новая запись в журнале",c.log)
        self.assertEqual(set(board.pending),{"log.md"})

    def test_adapter_edit_details_and_optional_status(self):
        board=self.board()
        fields=self.fields()
        fields.update(tag="новый тег",deadline="2027-02-20",description="Новый текст")
        self.assertTrue(board.save_card(board,fields,self.card().section,"",[],self.card()))
        self.assertEqual(self.idx.read_bytes(),self.index_bytes)
        self.assertEqual(self.log.read_bytes(),self.log_bytes)
        self.assertIn("- Примечание: не менять".encode(),self.file.read_bytes())
        self.assertEqual(self.card().sources,self.fields()["sources"])
        self.assertEqual((self.card().tag,self.card().deadline,self.card().description),
                         ("новый тег","2027-02-20","Новый текст"))
        after=self.file.read_bytes()
        self.assertTrue(board.save_card(board,self.fields(),self.card().section,"",[],self.card(),"done"))
        self.assertEqual(self.file.read_bytes(),after)
        self.assertEqual(self.card().status,"done")
        fields=self.fields()
        fields["title"]="Нельзя переименовать без переноса"
        with self.assertRaises(ValueError):
            self.format_adapter.plan_edit(self.card(),fields,"",None)

    def test_adapter_create_folder_raw_and_refs(self):
        from urllib.parse import unquote
        external=self.path/"контрольная схема.png"
        payload=self.raw_asset.read_bytes()
        external.write_bytes(payload)
        board=self.board()
        fields={"title":"Проверить зеркало Ω","tag":"пилот","deadline":"","description":"Повторить измерение","sources":""}
        self.assertTrue(board.save_card(board,fields,self.card().section,"создали тестовую папку",[external]))
        p=self.root/"tasks/Проверить зеркало Ω/task.md"
        c=self.card(p)
        self.assertEqual((c.title,c.status,c.section.name,c.deadline),(fields["title"],"todo","Оптика",""))
        self.assertIn("Повторить измерение".encode(),self.idx.read_bytes())
        self.assertIn("создали тестовую папку",c.log)
        stored=(p.parent/unquote(materials.display_line(c.sources)[1])).resolve()
        self.assertTrue(stored.is_relative_to(self.root/"raw"))
        self.assertEqual(stored.read_bytes(),payload)
        self.assertEqual(self.raw_asset.read_bytes(),payload)
        self.assertNotIn(b"\n",self.idx.read_bytes().replace(b"\r\n",b""))
        self.assertIn("## Примечания".encode(),self.idx.read_bytes())
        with self.assertRaises(ValueError):
            self.format_adapter.new_card_path(self.root,"../За базой",c.section)
        with self.assertRaises(ValueError):
            self.format_adapter.new_card_path(self.root,fields["title"],c.section)

    def test_adapter_stale_index_and_detail_conflicts(self):
        c=self.card()
        other=self.index_bytes+b"\r\nexternal\r\n"
        self.idx.write_bytes(other)
        with self.assertRaises(ValueError):
            self.apply(self.format_adapter.plan_move(c,"done"))
        self.assertEqual(self.idx.read_bytes(),other)
        self.assertEqual(self.file.read_bytes(),self.initial)
        c=self.card()
        changed=self.initial+b"\r\nexternal detail\r\n"
        self.file.write_bytes(changed)
        with self.assertRaises(ValueError):
            self.format_adapter.plan_move(c,"done")
        self.assertEqual(self.file.read_bytes(),changed)

    def test_adapter_rollback_new_folder_on_index_conflict(self):
        fields={"title":"Папка для отката","tag":"","deadline":"","description":"","sources":""}
        section=self.card().section
        path=self.format_adapter.new_card_path(self.root,fields["title"],section)
        edits=self.format_adapter.plan_create(self.root,fields,section,"",path)
        other=self.index_bytes+b"\r\nconcurrent update\r\n"
        self.idx.write_bytes(other)
        with self.assertRaises(ValueError):
            self.apply(edits)
        self.assertFalse((self.root/"tasks/Папка для отката").exists())
        self.assertEqual(self.idx.read_bytes(),other)

for _name in dir(tf.BoardTest):
    if _name.startswith("test_") and callable(getattr(tf.BoardTest, _name)) and _name not in FolderIndexAdapterTest.__dict__:
        setattr(FolderIndexAdapterTest, _name, None)
