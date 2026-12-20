from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QPushButton

import cards
import main
import test_final_features as tf
from adapter_lighthouse import LighthouseAdapter
from tag_values import color_key
from tag_widgets import TagPicker
import test_adapter_course_vault as course

class TagEditorTests(tf.BoardTest):
    def projects(self):
        for name in ("Демо","Учебный стенд"):
            directory=self.root/"projects"/name
            directory.mkdir(parents=True)
            (directory/"sample.md").write_text(f"# {name}\n\n## Выполнение\n\n- Статус: doing\n")

    def test_adapter_local_tag_inherits_section_and_keeps_custom_selection(self):
        self.projects()
        b=self.board()
        editor=main.CardEditor(b)
        self.addCleanup(editor.deleteLater)
        index=next(i for i in range(editor.kind.count())
                   if editor.kind.itemData(i).path==Path("projects/Демо"))
        editor.kind.setCurrentIndex(index)
        self.assertEqual(editor.fields["tag"].text(),"Демо")
        editor.fields["tag"].select_tag("личное")
        index=next(i for i in range(editor.kind.count())
                   if editor.kind.itemData(i).path==Path("projects/Учебный стенд"))
        editor.kind.setCurrentIndex(index)
        self.assertIn("личное",editor.fields["tag"].text())
        self.assertNotIn("Учебный стенд",editor.fields["tag"].text())

    def test_adapter_local_tag_popup_search_create_and_choose_multiple(self):
        board=self.board()
        board.register_tag("чай")
        board.register_tag("схема")
        picker=TagPicker(board,board)
        self.addCleanup(picker.deleteLater)
        picker.show()
        picker.open_popup()
        self.assertTrue(picker.popup.isVisible())
        QTest.keyClicks(picker.search,"schema")
        self.assertTrue(picker.create.isVisible())
        QTest.mouseClick(picker.create,Qt.MouseButton.LeftButton)
        self.assertEqual(picker.text(),"schema")
        self.assertIn("schema",board.custom_tags())
        picker.search.setText("чай")
        box=next(picker.rows_layout.itemAt(i).widget().findChild(QCheckBox)
                 for i in range(picker.rows_layout.count()) if picker.rows_layout.itemAt(i).widget())
        self.assertEqual(box.accessibleName(),"чай")
        QTest.keyClick(box,Qt.Key.Key_Space)
        self.assertIn("чай",picker.text())
        self.assertIn("schema",picker.text())
        self.assertTrue(picker.popup.isVisible())
        picker.popup.close()
        self.assertIn("schema",self.board().custom_tags())

    def test_adapter_local_single_tag_format_not_given_csv(self):
        board=self.board()
        board.adapter=LighthouseAdapter()
        picker=TagPicker(board,board,"оптика")
        self.addCleanup(picker.deleteLater)
        picker.select_tag("питание")
        self.assertEqual(picker.text(),"питание")
        self.assertFalse(board.adapter.accepts_tag("[список]"))

    def test_adapter_local_tag_color_without_sections(self):
        root=self.path/"course"
        for name,body in {"index.md":course.INDEX,"04_templates/task_template.md":course.TEMPLATE,
                         "04_templates/submission_template.md":course.SUBMISSION,
                         "05_meta/taxonomy.md":course.TAXONOMY,
                         "01_tasks/T-001-demo/task.md":course.SAMPLE}.items():
            f=root/name;f.parent.mkdir(parents=True,exist_ok=True);f.write_text(body,encoding="utf-8")
        task=root/"01_tasks/T-001-demo/task.md"
        before=task.read_bytes()
        board=self.board(root)
        card=board.known_cards[str(task)]
        self.assertFalse(board.adapter.section_types(root))
        self.assertEqual(board.primary_tag(card),"notes")
        board.set_tag_color("Notes","#239a7c")
        self.assertEqual(board.tag_color("notes",card),"#239a7c")
        self.assertEqual(self.board(root).tag_color("notes"),"#239a7c")
        self.assertIn(color_key("notes"),board.section_colors)
        self.assertEqual(task.read_bytes(),before)
        editor=main.CardEditor(board)
        self.addCleanup(editor.deleteLater)
        section_button=next(b for b in editor.findChildren(QPushButton) if b.toolTip()=="Добавить раздел")
        self.assertFalse(section_button.isEnabled())

    def test_adapter_local_tag_color_for_shared_tag_not_section(self):
        self.projects()
        b=self.board()
        with patch.object(main.QColorDialog,"getColor",return_value=QColor("#b05a77")):
            b.change_tag_color("Общий")
        self.assertEqual(b.tag_color("общий"),"#b05a77")
        self.assertEqual(b.tag_color("ОБЩИЙ"),"#b05a77")
        self.assertNotEqual(b.tag_color("другой"),"#b05a77")

for name in dir(tf.BoardTest):
    if name.startswith("test_") and callable(getattr(tf.BoardTest,name)):
        setattr(TagEditorTests,name,None)
