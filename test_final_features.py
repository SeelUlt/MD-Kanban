"""Regression tests for the onboarding, shared settings and P1 workflow."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import unittest
from unittest.mock import patch

from PySide6.QtCore import QMimeData, QByteArray, QPointF, Qt, QSettings, QTimer, QEventLoop
from PySide6.QtGui import QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QPushButton

import cards
import base_setup
import main
from git_sync import git, run_sync


def local_identity(root):
    git(root, 'config', 'user.name', 'MD Kanban tests')
    git(root, 'config', 'user.email', 'md-kanban@example.invalid')


def sync(root, action, files):
    pending = {str(path.relative_to(root)): {'digest': cards.digest(raw), 'blocked': False}
               for path, raw in files.items()}
    return run_sync(root, action, pending, '', '', lambda *_: None, lambda *_: None)


class BaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.root = self.path / 'base'
        self.root.mkdir()

    def test_new_base_and_empty_remote_first_push_and_clone(self):
        remote = self.path / 'remote.git'
        git(self.path, 'init', '--bare', '-b', 'main', str(remote))
        generated = base_setup.prepare_base(self.root, 'new', str(remote), '', '')
        self.assertTrue((self.root / cards.TEMPLATE).exists())
        self.assertTrue((self.root / cards.INDEX).exists())
        self.assertTrue(cards.STUDY_TYPE in cards.section_types_for(self.root))
        local_identity(self.root)
        sync(self.root, 'push', generated)
        self.assertTrue(git(self.root, 'rev-parse', 'HEAD').strip())
        other = self.path / 'clone'
        other.mkdir()
        base_setup.prepare_base(other, 'existing', str(remote), '', '')
        self.assertEqual((other / cards.TEMPLATE).read_bytes(), (self.root / cards.TEMPLATE).read_bytes())
        self.assertEqual(base_setup.configured_remote(other), str(remote))
        self.assertEqual(git(other, 'rev-parse', 'HEAD'), git(self.root, 'rev-parse', 'HEAD'))

    def test_local_commit_uses_repository_default_only_when_identity_missing(self):
        generated = base_setup.prepare_base(self.root, 'new', '', '', '')
        global_config = self.path / 'clean-git-config'
        with patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': str(global_config), 'GIT_CONFIG_NOSYSTEM': '1'}):
            for key in ('GIT_AUTHOR_NAME', 'GIT_AUTHOR_EMAIL', 'GIT_COMMITTER_NAME', 'GIT_COMMITTER_EMAIL', 'EMAIL'):
                os.environ.pop(key, None)
            # Even on a system with a usable automatic username, require explicitly configured identity.
            git(self.root, 'config', '--local', 'user.useConfigOnly', 'true')
            pending = {str(path.relative_to(self.root)): {'digest': cards.digest(raw), 'blocked': False}
                       for path, raw in generated.items()}
            from git_sync import GitError
            with self.assertRaisesRegex(GitError, 'имя и email автора'):
                run_sync(self.root, 'commit', pending, '', '', lambda *_: None, lambda *_: None)
            self.assertFalse(git(self.root, 'rev-parse', '--verify', 'HEAD', accepted=(0,128)).strip())
            run_sync(self.root, 'commit', pending, '', '', lambda *_: None, lambda *_: None,
                     allow_local_default=True)
            self.assertEqual(git(self.root, 'log', '-1', '--format=%an <%ae>').strip(),
                             'MD Kanban <md-kanban@localhost>')
            self.assertFalse(global_config.exists())
            git(self.root, 'config', '--local', 'user.name', 'Configured Name')
            git(self.root, 'config', '--local', 'user.email', 'configured@example.invalid')
            file = self.root / 'second.md'
            raw = b'# Second task\n\n## Execution\n'
            file.write_bytes(raw)
            run_sync(self.root, 'commit', {'second.md': {'digest': cards.digest(raw), 'blocked': False}},
                     '', '', lambda *_: None, lambda *_: None, allow_local_default=True)
            self.assertEqual(git(self.root, 'log', '-1', '--format=%an <%ae>').strip(),
                             'Configured Name <configured@example.invalid>')

    def test_existing_nonempty_refused_for_new_base(self):
        existing = self.root / 'existing.md'
        existing.write_text('Existing file', encoding='utf-8')
        with self.assertRaises(ValueError):
            base_setup.prepare_base(self.root, 'new', '', '', '')
        self.assertEqual(list(self.root.iterdir()), [existing])
        self.assertEqual(existing.read_text(), 'Existing file')

    def test_remote_validation(self):
        for url in ('https://github.com/user/base.git', 'git@github.com:user/base.git', 'ssh://git@github.com/user/base.git'):
            self.assertEqual(base_setup.validate_remote(url), url)
        for url in ('--upload-pack=bad', 'ext::bad', 'https://user:secret@github.com/a/b', 'https://github.com/a/b?token=secret'):
            with self.assertRaises(ValueError):
                base_setup.validate_remote(url)

    def test_application_token_cannot_be_attached_as_material(self):
        import materials
        token = self.path / 'github-token'
        token.write_text('dummy-only', encoding='utf-8')
        with self.assertRaises(ValueError):
            materials.plan(self.root, self.root / 'task.md', cards.Section(cards.GENERAL), [token], True)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_journal_only_appends_in_existing_metadata(self):
        path = self.root / 'task.md'
        before = ('# Задача\r\n\r\n## Выполнение\r\n\r\n- Статус: doing\r\n\r\n'
                  '## Канбан\r\n\r\n### Журнал\r\n\r\n- Старая запись\r\n\r\n'
                  '### Неизвестное поле\r\n\r\nОставить\r\n').encode()
        path.write_bytes(before)
        card = cards.parse_card(path, before, self.root)
        after = cards.append_journal(card, 'Новая запись')
        fresh = cards.parse_card(path, after, self.root)
        self.assertIn('Новая запись', fresh.log)
        self.assertIn('Старая запись', fresh.log)
        self.assertEqual(after.split('### Неизвестное поле'.encode())[1], before.split('### Неизвестное поле'.encode())[1])
        self.assertTrue(after.startswith(before.split('### Неизвестное поле'.encode())[0]))
        self.assertNotIn(b'\n', after.replace(b'\r\n', b''))
        with self.assertRaises(ValueError):
            cards.append_journal(card, 'Устаревшая копия')


class BoardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setApplicationName('MD Kanban tests')
        cls.app.setOrganizationName('MD Kanban tests')
        main.install_theme(cls.app)

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.settings = QSettings(str(self.path / 'settings.ini'), QSettings.Format.IniFormat)
        self.settings_patch = patch.object(main, 'QSettings', lambda: self.settings)
        self.settings_patch.start()
        self.addCleanup(self.settings_patch.stop)
        self.token_patch = patch.object(main, 'token_file', lambda: self.path / 'config/token')
        self.token_patch.start()
        self.addCleanup(self.token_patch.stop)
        self.root = self.path / 'base'
        self.root.mkdir()
        self.file = self.root / 'task.md'
        self.initial = '# Task\n\n## Выполнение\n\n- Статус: doing\n- Следующий шаг: Keep\n'.encode()
        self.file.write_bytes(self.initial)
        self.boards = []
        self.addCleanup(self.close_boards)

    def board(self, root=None):
        board = main.Board(str(root or self.root), pull_on_open=False)
        self.boards.append(board)
        board.show()
        self.app.processEvents()
        return board

    def close_boards(self):
        for board in self.boards:
            board.force_close = True
            board.close()
            board.deleteLater()
        self.app.processEvents()

    def drop(self, board, path, source_status='doing', dest_status='done'):
        source = board.columns[source_status]
        dest = board.columns[dest_status]
        class Drop(QDropEvent):
            def source(self):
                return source
        mime = QMimeData()
        mime.setData(main.CARD_MIME, QByteArray(str(path).encode()))
        event = Drop(QPointF(5, 5), Qt.DropAction.MoveAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        dest.dropEvent(event)
        self.assertTrue(event.isAccepted())
        self.app.processEvents()

    def test_add_buttons_use_font_portable_ascii_plus(self):
        from PySide6.QtGui import QFontMetrics
        board = self.board()
        editor = main.CardEditor(board)
        section = main.SectionDialog(board, board)
        self.addCleanup(editor.deleteLater)
        self.addCleanup(section.deleteLater)
        buttons = [
            board.new,
            next(b for b in editor.findChildren(QPushButton) if b.toolTip() == "Добавить раздел"),
            next(b for b in section.findChildren(QPushButton) if b.toolTip() == "Добавить тип раздела"),
        ]
        for button in buttons:
            self.assertTrue(button.text().startswith("+"), button.text())
            self.assertTrue(QFontMetrics(button.font()).inFont("+"))

    def test_p1_actual_drop_and_reopen(self):
        git(self.root, 'init', '-b', 'main')
        local_identity(self.root)
        git(self.root, 'add', '.')
        git(self.root, 'commit', '-m', 'Fixture')
        board = self.board()
        self.assertEqual([board.columns[key].count() for key in cards.STATUSES], [0, 1, 0])
        self.drop(board, self.file)
        self.assertEqual([board.columns[key].count() for key in cards.STATUSES], [0, 0, 1])
        self.assertEqual(self.file.read_bytes(), self.initial.replace(b'doing', b'done', 1))
        self.assertEqual(git(self.root, 'diff', '--name-only').strip(), 'task.md')
        self.assertEqual(self.board().known_cards[str(self.file)].status, 'done')

    def test_journal_send_button_and_enter_preserve_unsaved_editor(self):
        board = self.board()
        dialog = main.DetailDialog(board, board, board.known_cards[str(self.file)], [])
        dialog.show()
        dialog.description.setPlainText('Unsaved description')
        dialog.note.setText('First note')
        QTest.mouseClick(dialog.send_note, Qt.MouseButton.LeftButton)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.description.toPlainText(), 'Unsaved description')
        self.assertIn('First note', dialog.journal.toPlainText())
        self.assertNotIn(b'Unsaved description', self.file.read_bytes())
        dialog.note.setText('Second note')
        dialog.note.setFocus()
        QTest.keyClick(dialog.note, Qt.Key.Key_Return)
        self.assertTrue(dialog.isVisible())
        self.assertIn('Second note', dialog.journal.toPlainText())
        self.assertEqual(dialog.note.text(), '')
        dialog.save()
        raw = self.file.read_bytes()
        self.assertIn(b'First note', raw)
        self.assertIn(b'Second note', raw)
        self.assertIn(b'Unsaved description', raw)

    def test_colors_sync_between_two_copies_and_migrate_legacy(self):
        remote = self.path / 'remote.git'
        git(self.path, 'init', '--bare', '-b', 'main', str(remote))
        git(self.root, 'init', '-b', 'main')
        local_identity(self.root)
        git(self.root, 'add', '.')
        git(self.root, 'commit', '-m', 'Fixture')
        base_setup.configure_remote(self.root, str(remote), '', '')
        sync(self.root, 'push', {})
        board = self.board()
        section = board.known_cards[str(self.file)].section
        board.settings.setValue(board.pending_key() + '/colors', '{".": "#112233"}')
        board.load_cards()
        self.assertEqual(board.section_colors[section.key], '#112233')
        board.set_section_color(section, '#aabbcc')
        self.assertIn(str(base_setup.COLORS_FILE), board.pending)
        self.assertEqual(base_setup.read_colors(self.root)[1], {section.key: '#aabbcc'})
        sync(self.root, 'push', {self.root / base_setup.COLORS_FILE: (self.root / base_setup.COLORS_FILE).read_bytes()})
        other = self.path / 'clone'
        other.mkdir()
        base_setup.prepare_base(other, 'existing', str(remote), '', '')
        second = self.board(other)
        self.assertEqual(second.section_colors[section.key], '#aabbcc')
        self.assertEqual(second.columns['doing'].section_colors[section.key], '#aabbcc')

    def test_tutorial_all_steps_and_skip_isolate_real_base(self):
        board = self.board()
        with patch.object(board, 'open_settings') as setup:
            board.begin_tutorial()
            self.assertTrue(board.new.property("tutorialHighlight"))
            self.assertNotEqual(board.root, self.root)
            training = board.root
            self.assertTrue((training / cards.TEMPLATE).is_file())
            editor = main.CardEditor(board)
            self.assertTrue(editor.fields['title'].property("tutorialHighlight"))
            editor.fields['title'].setText('Training task')
            self.assertFalse(editor.fields['title'].property("tutorialHighlight"))
            self.assertTrue(editor.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).property("tutorialHighlight"))
            editor.validate()
            self.app.processEvents()
            created = board.tutorial['card']
            self.assertEqual(board.tutorial['step'], 1)
            self.assertFalse(board.new.property("tutorialHighlight"))
            self.assertEqual(board.columns['todo'].tutorial_path, created)
            self.assertTrue(board.column_frames['done'].property("tutorialHighlight"))
            self.drop(board, created, 'todo')
            self.assertEqual(board.tutorial['step'], 2)
            self.assertFalse(board.column_frames['done'].property("tutorialHighlight"))
            self.assertEqual(board.columns['done'].tutorial_path, created)
            detail = main.DetailDialog(board, board, board.known_cards[str(created)], [])
            self.assertTrue(detail.description.property("tutorialHighlight"))
            detail.description.setPlainText('Updated')
            self.assertFalse(detail.description.property("tutorialHighlight"))
            self.assertTrue(detail.findChild(QPushButton, 'primary').property("tutorialHighlight"))
            detail.save()
            self.app.processEvents()
            self.assertEqual(board.tutorial['step'], 3)
            self.assertTrue(board.local.property("tutorialHighlight"))
            with patch.object(main, 'GitWorker', side_effect=AssertionError('Training must not run Git')):
                board.start_git('commit')
                self.app.processEvents()
                self.assertTrue(board.cloud.property("tutorialHighlight"))
                board.start_git('push')
            self.app.processEvents()
            self.assertEqual(board.tutorial['step'], 5)
            self.assertTrue(board.configure.property("tutorialHighlight"))
            self.assertTrue(board.columns['done'].tutorial_menu)
            settings = main.SettingsDialog(board)
            self.assertTrue(settings.color_button.property("tutorialHighlight"))
            settings.reject()
            card = board.known_cards[str(created)]
            board.set_section_color(card.section, '#123456')
            self.app.processEvents()
            self.assertEqual(board.tutorial['step'], 6)
            self.assertFalse(board.configure.property("tutorialHighlight"))
            self.assertTrue(board.columns['done'].tutorial_menu)
            with patch.object(main.TutorialMenu,'exec',side_effect=lambda *_: None) as menu_exec:
                item = board.columns['done'].item(0)
                board.card_menu(board.columns['done'],board.columns['done'].visualItemRect(item).center())
                menu_exec.assert_called_once()
            board.archive_card(board.known_cards[str(created)], True)
            self.app.processEvents()
            self.assertIsNone(board.tutorial)
            self.assertFalse(training.exists())
            self.assertEqual(board.root, self.root)
            self.assertFalse(board.tutorial_highlights)
            self.assertIsNone(board.columns['done'].tutorial_path)
            setup.assert_not_called()
            self.assertEqual(board.tutorial_finish_dialog.windowTitle(), "Окончание обучения")
            button, = board.tutorial_finish_dialog.buttons()
            self.assertEqual(button.text(), "Ок")
            button.click()
            self.app.processEvents()
            setup.assert_called_once()
            self.assertEqual(self.file.read_bytes(), self.initial)
            board.begin_tutorial()
            training = board.root
            board.finish_tutorial()
            self.assertFalse(training.exists())
            self.assertEqual(board.root, self.root)
            self.assertEqual(setup.call_count, 2)

    def test_transfer_welcome_with_fixed_base_shows_once_and_skips_cleanly(self):
        env = self.board()
        self.settings.setValue(env.pending_key() + "/local-only", True)
        with patch.object(main.Board, "start_git", side_effect=AssertionError("No auto-sync")):
            board = main.Board(str(self.root), transfer_welcome=True)
            self.boards.append(board)
            board.show()
            self.app.processEvents()
            message = board.welcome_dialog
            self.assertIsNotNone(message)
            self.assertEqual(message.windowTitle(), "Добро пожаловать в MD Kanban")
            self.assertTrue(message.isVisible())
            next(button for button in message.buttons() if button.text() == "Пропустить").click()
            self.app.processEvents()
            self.assertIsNone(board.welcome_dialog)
            self.assertIsNone(board.settings_dialog)
            self.assertEqual(board.root, self.root)
            self.assertTrue(board.local_only)
        with patch.object(main.Board, "offer_tutorial") as offer:
            next_board = main.Board(str(self.root), pull_on_open=False, transfer_welcome=True)
            self.boards.append(next_board)
            next_board.show()
            self.app.processEvents()
            offer.assert_not_called()
        self.assertEqual(self.file.read_bytes(), self.initial)

    def test_transfer_tutorial_completion_returns_to_local_preselected_base(self):
        env = self.board()
        self.settings.setValue(env.pending_key() + "/local-only", True)
        board = main.Board(str(self.root), pull_on_open=False, transfer_welcome=True)
        self.boards.append(board)
        board.show()
        self.app.processEvents()
        next(button for button in board.welcome_dialog.buttons() if button.text() == "Начать обучение").click()
        self.app.processEvents()
        self.assertNotEqual(board.root, self.root)
        training = board.root
        board.tutorial["finishing"] = True
        board.finish_tutorial()
        self.assertIsNotNone(board.tutorial_finish_dialog)
        self.assertTrue(board.tutorial_finish_dialog.isVisible())
        board.tutorial_finish_dialog.buttons()[0].click()
        self.app.processEvents()
        self.assertEqual(board.root, self.root)
        self.assertTrue(board.local_only)
        self.assertIsNone(board.settings_dialog)
        self.assertFalse(training.exists())
        self.assertEqual(self.file.read_bytes(), self.initial)

    def test_settings_create_new_base_and_open_without_repository(self):
        board = self.board()
        target = self.path / 'new-base'
        target.mkdir()
        dialog = main.SettingsDialog(board)
        dialog.set_directory(str(target), 'new')
        self.assertFalse(dialog.tabs.isTabEnabled(1))
        dialog.validate()
        for _ in range(300):
            if not dialog.setup_worker:
                break
            self.app.processEvents()
            QTest.qWait(10)
        self.assertIsNone(dialog.setup_worker)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertTrue((target / cards.TEMPLATE).exists())
        self.assertTrue((target / '.git').exists())
        self.assertIn(target / cards.INDEX, dialog.generated)
        self.assertEqual(board.root, self.root)

    def wait_for(self, condition):
        if condition():
            return
        loop = QEventLoop()
        poll = QTimer()
        poll.setInterval(10)
        poll.timeout.connect(lambda: loop.quit() if condition() else None)
        timeout = QTimer()
        timeout.setSingleShot(True)
        timeout.timeout.connect(loop.quit)
        poll.start()
        timeout.start(10000)
        loop.exec()
        poll.stop()
        timeout.stop()
        self.assertTrue(condition(), "Timed out waiting for Qt background operation")

    def test_finish_tutorial_clone_leaves_board_open(self):
        remote = self.path / 'remote.git'
        git(self.path, 'init', '--bare', '-b', 'main', str(remote))
        git(self.root, 'init', '-b', 'main')
        local_identity(self.root)
        git(self.root, 'add', '.')
        git(self.root, 'commit', '-m', 'Fixture')
        base_setup.configure_remote(self.root, str(remote), '', '')
        sync(self.root, 'push', {})
        target = self.path / 'cloned'
        target.mkdir()
        board = self.board()
        board.begin_tutorial()
        board.finish_tutorial()
        dialog = board.settings_dialog
        self.assertIsInstance(dialog, main.SettingsDialog)
        dialog.set_directory(str(target), 'existing')
        dialog.repository_url.setText(str(remote))
        dialog.buttons.button(QDialogButtonBox.StandardButton.Save).click()
        # Run an actual Qt event loop while clone and its progress signals are delivered.
        loop = QEventLoop()
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(lambda: loop.quit() if board.root == target and not board.worker else None)
        timer.start()
        timeout = QTimer()
        timeout.setSingleShot(True)
        timeout.timeout.connect(loop.quit)
        timeout.start(5000)
        loop.exec()
        timer.stop(); timeout.stop()
        self.assertEqual(board.root, target)
        self.assertIsNone(board.settings_dialog)
        self.assertIsNone(board.worker)
        self.assertTrue(board.isVisible())
        self.assertTrue(board.new.isEnabled())
        self.assertIn(str(target / 'task.md'), board.known_cards)

    def test_local_mode_new_base_edit_archive_and_commit_without_remote(self):
        board = self.board()
        target = self.path / 'offline'
        target.mkdir()
        board.open_settings()
        dialog = board.settings_dialog
        dialog.set_directory(str(target), 'new')
        dialog.local_mode.setChecked(True)
        self.assertFalse(dialog.repository_url.isEnabled())
        dialog.validate()
        self.wait_for(lambda: board.root == target and not board.settings_dialog)
        self.assertTrue(board.isVisible())
        self.assertFalse(board.cloud.isEnabled())
        self.assertTrue(board.local.isEnabled())
        self.assertEqual(git(target, 'remote').strip(), '')
        git(target, 'config', '--local', 'user.useConfigOnly', 'true')
        editor = main.CardEditor(board)
        editor.fields['title'].setText('Local task')
        editor.validate()
        card = next(iter(board.known_cards.values()))
        self.drop(board, card.path, 'todo')
        fresh = board.known_cards[str(card.path)]
        detail = main.DetailDialog(board, board, fresh, [])
        detail.description.setPlainText('Offline content')
        detail.note.setText('Offline note')
        detail.submit_note()
        detail.save()
        fresh = board.known_cards[str(card.path)]
        board.set_section_color(fresh.section, '#124578')
        board.archive_card(board.known_cards[str(card.path)], True)
        with patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': str(self.path / 'empty-config'), 'GIT_CONFIG_NOSYSTEM': '1'}):
            for key in ('GIT_AUTHOR_NAME', 'GIT_AUTHOR_EMAIL', 'GIT_COMMITTER_NAME', 'GIT_COMMITTER_EMAIL', 'EMAIL'):
                os.environ.pop(key, None)
            board.start_git('commit')
            self.wait_for(lambda: not board.worker)
            self.assertEqual(git(target, 'log', '-1', '--format=%an <%ae>').strip(),
                             'MD Kanban <md-kanban@localhost>')
        self.assertTrue(git(target, 'rev-parse', 'HEAD').strip())
        self.assertFalse(board.pending)
        reopened = self.board(target)
        stored = reopened.known_cards[str(card.path)]
        self.assertTrue(stored.archived)
        self.assertEqual(stored.description, 'Offline content')
        self.assertIn('Offline note', stored.log)
        self.assertEqual(reopened.section_colors[stored.section.key], '#124578')
        self.assertFalse(reopened.cloud.isEnabled())

    def test_local_mode_with_preconfigured_remote_never_starts_network_worker(self):
        git(self.root, 'init', '-b', 'main')
        git(self.root, 'remote', 'add', 'origin', 'https://github.com/example/unreachable.git')
        local_identity(self.root)
        board = self.board()
        board.open_settings()
        dialog = board.settings_dialog
        self.assertTrue(dialog.repository_url.text())
        dialog.local_mode.setChecked(True)
        with patch.object(main, 'GitWorker', side_effect=AssertionError('No Git network worker in local mode')):
            dialog.validate()
            self.wait_for(lambda: not board.settings_dialog)
            board.start_git('pull')
            board.start_git('push')
            self.assertIsNone(board.worker)
        self.assertTrue(board.local_only)
        self.assertFalse(board.cloud.isEnabled())
        self.assertEqual(base_setup.configured_remote(self.root), 'https://github.com/example/unreachable.git')
        self.assertFalse(self.board().cloud.isEnabled())

    def test_settings_author_identity_independent_of_github_login_and_local_mode(self):
        board = self.board()
        board.open_settings()
        dialog = board.settings_dialog
        dialog.local_mode.setChecked(True)
        self.assertFalse(dialog.login.isEnabled())
        self.assertFalse(dialog.token.isEnabled())
        self.assertTrue(dialog.author_name.isEnabled())
        self.assertTrue(dialog.author_email.isEnabled())
        dialog.author_name.setText('Local Author')
        dialog.author_email.setText('local-author@example.invalid')
        dialog.validate()
        self.wait_for(lambda: not board.settings_dialog)
        self.assertEqual(git(self.root, 'config', '--local', '--get', 'user.name').strip(), 'Local Author')
        self.assertEqual(git(self.root, 'config', '--local', '--get', 'user.email').strip(), 'local-author@example.invalid')
        board.open_settings()
        dialog = board.settings_dialog
        self.assertEqual(dialog.author_email.text(), 'local-author@example.invalid')
        remote = self.path / 'remote.git'
        git(self.path, 'init', '--bare', '-b', 'main', str(remote))
        dialog.local_mode.setChecked(False)
        dialog.repository_url.setText(str(remote))
        dialog.login.setText('account-without-at-sign')
        dialog.token.setText('dummy-only')
        dialog.author_name.setText('Cloud Author')
        dialog.author_email.setText('different-email@example.invalid')
        dialog.validate()
        self.wait_for(lambda: not board.settings_dialog and not board.worker)
        self.assertEqual(board.login, 'account-without-at-sign')
        self.assertEqual(git(self.root, 'config', '--local', '--get', 'user.name').strip(), 'Cloud Author')
        self.assertEqual(git(self.root, 'config', '--local', '--get', 'user.email').strip(), 'different-email@example.invalid')
        self.assertTrue(board.isVisible())

    def test_author_fields_refresh_when_switching_repositories(self):
        git(self.root, 'init', '-b', 'main')
        git(self.root, 'config', 'user.name', 'First Author')
        git(self.root, 'config', 'user.email', 'first@example.invalid')
        second = self.path / 'second'
        second.mkdir()
        git(second, 'init', '-b', 'main')
        git(second, 'config', 'user.name', 'Second Author')
        git(second, 'config', 'user.email', 'second@example.invalid')
        dialog = main.SettingsDialog(self.board())
        self.assertEqual(dialog.author_name.text(), 'First Author')
        dialog.set_directory(str(second), 'existing')
        self.assertEqual(dialog.author_name.text(), 'Second Author')
        self.assertEqual(dialog.author_email.text(), 'second@example.invalid')
        dialog.reject()

    def test_manual_folder_change_does_not_reuse_previous_repo(self):
        git(self.root, 'init', '-b', 'main')
        git(self.root, 'remote', 'add', 'origin', 'https://github.com/example/old.git')
        other = self.path / 'other'
        other.mkdir()
        board = self.board()
        dialog = main.SettingsDialog(board)
        self.assertEqual(dialog.repository_url.text(), 'https://github.com/example/old.git')
        dialog.directory.setText(str(other))
        dialog.directory.textEdited.emit(str(other))
        dialog.detect_directory_remote()
        self.assertEqual(dialog.repository_url.text(), '')
        dialog.repository_url.setText('https://github.com/example/new.git')
        dialog.directory.textEdited.emit(str(other))
        self.assertEqual(dialog.repository_url.text(), 'https://github.com/example/new.git')
        dialog.reject()

    def test_reset_synced_color_and_external_change_refused(self):
        board = self.board()
        section = board.known_cards[str(self.file)].section
        board.set_section_color(section, '#123456')
        path = self.root / base_setup.COLORS_FILE
        path.write_bytes(base_setup.color_bytes({section.key: '#223344'}))
        with self.assertRaises(ValueError):
            board.persist_section_colors({})
        board.load_cards()
        self.assertEqual(board.section_colors[section.key], '#223344')
        board.persist_section_colors({})
        self.assertEqual(base_setup.read_colors(self.root)[1], {})

    def test_script_input_and_token_permissions(self):
        import stat
        board = self.board()
        dialog = main.DetailDialog(board, board, board.known_cards[str(self.file)], [])
        payload = '<script>alert("audit")</script>'
        dialog.description.setPlainText(payload)
        dialog.save()
        fresh = board.known_cards[str(self.file)]
        self.assertEqual(fresh.description, payload)
        self.assertEqual(main.DetailDialog(board, board, fresh, []).description.toPlainText(), payload)
        main.store_token('dummy-only')
        self.assertEqual(stat.S_IMODE(main.token_file().stat().st_mode), 0o600)
        self.assertEqual(main.read_token(), 'dummy-only')
        self.assertFalse(main.token_file().is_relative_to(self.root))

if __name__ == '__main__':
    unittest.main()
