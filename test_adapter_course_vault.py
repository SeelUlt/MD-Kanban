from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cards
import test_final_features as tf
from test_final_features import git,local_identity,sync
from adapter_registry import DEFAULT,select_adapter
from adapter_course_vault import SECTION,parse_card
from vault_transaction import execute

SAMPLE="""---
id: T-001
title: "Синтетический пример"
status: active  # комментарий
priority: high
due: 2027-01-15
course: "Демо"
tags: [task, notes]
source_docs:
  - "02_sources/notes.md"
submission_folder: "03_submissions/T-001"
---

# T-001 — Синтетический пример

## Цель
Сохранить ссылки.

## Данные
- [материал](data/input.json)

## Исходники
- [[02_sources/notes]]
- [ссылка](../../02_sources/notes.md)

## Сдача
- [submission.md](submission.md)
"""
TEMPLATE=SAMPLE.replace("T-001","T-XXX").replace("Синтетический пример","Название задачи").replace("active  # комментарий","draft")
SUBMISSION="# Сдача T-XXX\n\n## Облачная папка\nhttps://cloud.example.com/folders/T-XXX-submissions\n"
INDEX="# Index\n\n## Задачи\n- [[01_tasks/T-001-demo/task|Демо]]\n\n## Источники\n- [[02_sources/notes]]\n"
TAXONOMY="# Таксономия\n\n## Статусы задач\n- draft\n- active\n- blocked\n- done\n- archived\n"

class CourseTests(tf.BoardTest):
    def setUp(self):
        super().setUp()
        self.file.unlink()
        for name,body in {"index.md":INDEX,"04_templates/task_template.md":TEMPLATE,
                          "04_templates/submission_template.md":SUBMISSION,
                          "05_meta/taxonomy.md":TAXONOMY,"02_sources/notes.md":"# Источник\n",
                          "01_tasks/T-001-demo/submission.md":"# Сдача\n"}.items():
            f=self.root/name
            f.parent.mkdir(parents=True,exist_ok=True)
            f.write_text(body,encoding="utf-8")
        self.file=self.root/"01_tasks/T-001-demo/task.md"
        self.initial=("﻿"+SAMPLE.replace("\n","\r\n")).encode("utf-8")
        self.file.write_bytes(self.initial)
        self.adapter=select_adapter(self.root)

    def card(self):
        return parse_card(self.root,self.file,self.file.read_bytes())

    def apply(self,plan):
        return execute(self.root,plan,lambda _ : {})

    def test_adapter_local_discovery_all_states_and_missing_labels(self):
        for i,state in enumerate(("draft","blocked","done","archived","unknown"),2):
            new=f"T-{i:03d}"
            p=self.root/f"01_tasks/{new}-demo/task.md"
            p.parent.mkdir()
            p.write_text(SAMPLE.replace("T-001",new).replace("status: active","status: "+state))
        bad=self.root/"01_tasks/T-009-ambiguous/task.md"
        bad.parent.mkdir()
        bad.write_text(SAMPLE.replace("T-001","T-009").replace("status: active","status: active\nstatus: done"))
        found,warns=self.adapter.discover(self.root)
        self.assertEqual(self.adapter.id,"course-task-frontmatter")
        self.assertEqual(len(DEFAULT.discover(self.root)[0]),0)
        self.assertEqual([(c.status,c.archived) for c in found],
                         [("doing",False),("todo",False),("doing",False),("done",False),("done",True)])
        self.assertIn("[blocked]",found[2].tag)
        self.assertEqual(len(warns),2)
        self.assertEqual(self.card().deadline,"2027-01-15")
        self.assertIn("[[02_sources/notes]]",self.card().sources)

    def test_adapter_local_qt_move_diff_commit_and_reopen(self):
        git(self.root,"init","-b","main")
        local_identity(self.root)
        git(self.root,"add",".")
        git(self.root,"commit","-m","Synthetic snapshot")
        board=self.board()
        self.drop(board,self.file)
        self.assertEqual(self.file.read_bytes(),self.initial.replace(b"status: active ",b"status: done ",1))
        relative="01_tasks/T-001-demo/task.md"
        self.assertEqual(git(self.root,"diff","--name-only").strip(),relative)
        self.assertEqual(git(self.root,"diff","--numstat").split()[:2],["1","1"])
        self.assertEqual(self.board().known_cards[str(self.file)].status,"done")
        sync(self.root,"commit",{self.file:self.file.read_bytes()})
        self.assertEqual(git(self.root,"show","--format=","--name-only","HEAD").strip(),relative)

    def test_adapter_local_archive_and_restore(self):
        with self.assertRaises(ValueError):
            self.adapter.plan_archive(self.card(),True)
        self.apply(self.adapter.plan_move(self.card(),"done"))
        done=self.file.read_bytes()
        self.apply(self.adapter.plan_archive(self.card(),True))
        self.assertTrue(self.card().archived)
        self.assertEqual(self.file.read_bytes(),done.replace(b"status: done ",b"status: archived ",1))
        self.apply(self.adapter.plan_archive(self.card(),False))
        self.assertEqual(self.file.read_bytes(),done)

    def test_adapter_local_edit_journal_and_materials(self):
        card=self.card()
        original_attachment=self.path/"photo.txt"
        original_attachment.write_text("test bytes")
        mat=self.adapter.plan_materials(self.root,self.file,SECTION,[original_attachment],False)
        f={k:getattr(card,k) for k in ("title","tag","deadline","description","sources")}
        f.update(tag="task, новый",deadline="2027-02-01",description="Новая цель.",
                 sources=f["sources"]+"\n"+mat.links[0])
        self.apply(self.adapter.plan_edit(card,f,"",None).add_materials(mat))
        self.apply(self.adapter.plan_note(self.card(),"Проверено"))
        saved=self.file.read_bytes().decode()
        self.assertEqual(self.file.parent.joinpath("data/photo.txt").read_text(),"test bytes")
        self.assertIn("Проверено",self.card().log)
        self.assertIn("Новая цель.",self.card().description)
        for t in ("02_sources/notes.md","submission_folder:","## Данные","data/input.json","course:"):
            self.assertIn(t,saved)
        self.assertEqual((self.root/"index.md").read_text(),INDEX)

    def test_adapter_local_create_and_index_rollback(self):
        fields={"title":"Новая задача","tag":"task, demo","deadline":"2027-03-01",
                "description":"Выполнить проверку","sources":""}
        path=self.adapter.new_card_path(self.root,fields["title"],SECTION)
        plan=self.adapter.plan_create(self.root,fields,SECTION,"Запись",path)
        index=self.root/"index.md"
        index.write_text(INDEX+"\nВнешнее изменение\n")
        with self.assertRaises(ValueError):
            self.apply(plan)
        self.assertFalse(path.exists())
        self.assertFalse((self.root/"03_submissions/T-002/README.md").exists())
        index.write_text(INDEX)
        self.apply(self.adapter.plan_create(self.root,fields,SECTION,"Запись",path))
        new=parse_card(self.root,path,path.read_bytes())
        self.assertEqual((new.title,new.status),("Новая задача","todo"))
        self.assertTrue(path.with_name("submission.md").exists())
        self.assertTrue((self.root/"03_submissions/T-002/README.md").exists())
        self.assertIn("T-002 — Новая задача",index.read_text())
        self.assertIn("[[02_sources/notes]]",index.read_text())

    def test_adapter_local_refuses_concurrent_and_out_of_root_write(self):
        card=self.card()
        outside=self.path/"outside.md"; outside.write_text("must not change")
        with self.assertRaises(ValueError):
            self.adapter.plan_create(self.root,{"title":"X"},SECTION,"",outside)
        self.file.write_bytes(self.initial+b"\r\nexternal\r\n")
        with self.assertRaises(ValueError):
            self.apply(self.adapter.plan_move(card,"done"))
        self.assertTrue(self.file.read_bytes().endswith(b"external\r\n"))
        self.assertEqual(outside.read_text(),"must not change")

for name in dir(tf.BoardTest):
    if name.startswith("test_") and callable(getattr(tf.BoardTest,name)):
        setattr(CourseTests,name,None)
