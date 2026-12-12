"""GUI regressions; run with QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests.

Author: JJ Posti <techtimejourney.net> 2026
"""

import os
from pathlib import Path
import shlex
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt, QTimer, QUrl
from PyQt6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox, QTabBar

from advanced_terminal import EditorWidget, MainWindow, configure_application, document_utf8_chunks


class ApplicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        configure_application(cls.app)
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        # Widget tests do not need live shells or the user's startup files.
        self.startup = patch.object(MainWindow, "_start_terminal", lambda *_: None)
        self.startup.start()
        self.window = MainWindow(cwd=self.directory.name)
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
            self.window.close()
        self.app.processEvents()
        self.window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.startup.stop()
        self.directory.cleanup()

    def labels(self):
        tabs = self.window.tabs
        return [tabs.tabText(index) for index in range(tabs.count())]

    def inspect_dialog(self, action):
        """Inspect a real modal widget, then dismiss it without a human click."""
        found = {}

        def inspect():
            dialog = self.app.activeModalWidget()
            if dialog is not None:
                found["background"] = dialog.palette().window().color().name()
                found["foreground"] = dialog.palette().windowText().color().name()
                if isinstance(dialog, QFileDialog):
                    found["qt_file_dialog"] = dialog.testOption(QFileDialog.Option.DontUseNativeDialog)
                if isinstance(dialog, QMessageBox):
                    found["text"] = dialog.text()
                    found["format"] = dialog.textFormat()
                dialog.reject()

        QTimer.singleShot(0, inspect)
        action()
        self.assertEqual(found.get("background"), "#101010")
        self.assertEqual(found.get("foreground"), "#eeeeee")
        return found

    def test_terminal_names_survive_titles_reordering_and_failed_exit(self):
        first = self.window.active_terminal()
        second = self.window.new_terminal()
        first.terminal.feed(b"\x1b]0;unexpected title\x07")
        second.terminal.feed(b"\x1b]2;another title\x1b\\")
        self.assertEqual(self.labels(), ["tab1", "tab2"])
        self.window.tabs.tabBar().moveTab(1, 0)
        self.assertEqual(self.labels(), ["tab2", "tab1"])
        second.session_finished.emit(7)
        self.assertEqual(self.labels(), ["tab2", "tab1"])
        self.assertIn("7", self.window.tabs.tabToolTip(0))
        self.window.close_tab(1)
        self.window.new_terminal()
        self.assertEqual(self.labels(), ["tab2", "tab3"])

    def test_double_click_opens_one_tab_and_keeps_other_tab_controls_working(self):
        bar = self.window.tabs.tabBar()
        QTest.mouseDClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(0).center())
        self.app.processEvents()
        self.assertEqual(self.labels(), ["tab1", "tab2"])
        self.assertEqual(self.window.tabs.currentIndex(), 1)
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(0).center())
        self.assertEqual(self.labels(), ["tab1", "tab2"])
        QTest.keyClick(self.window.active_terminal(), Qt.Key.Key_T,
                       Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        self.app.processEvents()
        self.assertEqual(self.labels(), ["tab1", "tab2", "tab3"])
        bar.moveTab(2, 0)
        self.assertEqual(self.labels(), ["tab3", "tab1", "tab2"])
        close = (bar.tabButton(0, QTabBar.ButtonPosition.RightSide)
                 or bar.tabButton(0, QTabBar.ButtonPosition.LeftSide))
        QTest.mouseClick(close, Qt.MouseButton.LeftButton)
        self.assertEqual(self.labels(), ["tab1", "tab2"])

    def test_double_click_editor_tab_opens_a_terminal_and_keeps_edits(self):
        editor = self.window.new_editor()
        editor.text_edit.insertPlainText("keep this unsaved text")
        bar = self.window.tabs.tabBar()
        QTest.mouseDClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(1).center())
        self.app.processEvents()
        self.assertEqual(self.labels(), ["tab1", "Untitled *", "tab2"])
        self.assertIsNotNone(self.window.active_terminal())
        self.assertEqual(editor.text_edit.toPlainText(), "keep this unsaved text")
        self.assertTrue(editor.text_edit.document().isModified())

    def drop_events(self, terminal, mime, actions=Qt.DropAction.CopyAction | Qt.DropAction.MoveAction):
        """Deliver the event sequence to the viewport, as a file manager would."""
        position = QPoint(24, 24)
        buttons, modifiers = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier
        events = (QDragEnterEvent(position, actions, mime, buttons, modifiers),
                  QDragMoveEvent(position, actions, mime, buttons, modifiers),
                  QDropEvent(QPointF(position), actions, mime, buttons, modifiers))
        for event in events:
            self.app.sendEvent(terminal.viewport(), event)
        return events

    def test_dropped_paths_are_quoted_copied_and_never_submitted(self):
        terminal = self.window.active_terminal()
        directory = Path(self.directory.name)
        paths = [directory / name for name in (
            "with space.txt", "O'Reilly $HOME `id` $(echo x).txt", "päivä-日本語.txt",
            "100% # ? report.txt", "folder")]
        for path in paths[:-1]:
            path.write_text("unchanged", encoding="utf-8")
        paths[-1].mkdir()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        for bracketed in (False, True):
            with self.subTest(bracketed=bracketed), patch.object(terminal.process, "write") as write:
                terminal.terminal.feed(b"\x1b[?2004h" if bracketed else b"\x1b[?2004l")
                events = self.drop_events(terminal, mime)
                self.assertTrue(all(event.isAccepted() for event in events))
                self.assertTrue(all(event.dropAction() == Qt.DropAction.CopyAction for event in events))
                write.assert_called_once()
                payload = write.call_args.args[0]
                if bracketed:
                    self.assertTrue(payload.startswith(b"\x1b[200~") and payload.endswith(b"\x1b[201~"))
                    payload = payload[6:-6]
                self.assertFalse(any(value < 32 or value == 127 for value in payload))
                self.assertTrue(payload.endswith(b" "))
                self.assertEqual(shlex.split(payload.decode("utf-8")), [str(path) for path in paths])
                self.assertTrue(all(path.read_text() == "unchanged" for path in paths[:-1]))
                self.assertTrue(paths[-1].is_dir())

    def test_invalid_drop_batches_do_not_insert_anything(self):
        terminal = self.window.active_terminal()
        local = QUrl.fromLocalFile(str(Path(self.directory.name) / "valid.txt"))
        batches = [[], [QUrl("https://example.com/file")], [QUrl("file://remote-host/file")],
                   [QUrl.fromLocalFile("relative.txt")], [local, QUrl("https://example.com/file")],
                   [QUrl.fromEncoded(b"file:///tmp/invalid-%ff")]]
        batches.extend([local, QUrl.fromLocalFile("/tmp/bad" + char + "name")]
                       for char in ("\n", "\r", "\t", "\x1b", "\x00", "\x7f", "\x85"))
        for urls in batches:
            with self.subTest(urls=[url.toString() for url in urls]), \
                    patch.object(terminal.process, "write") as write:
                mime = QMimeData()
                mime.setUrls(urls)
                self.assertFalse(any(event.isAccepted() for event in self.drop_events(terminal, mime)))
                write.assert_not_called()
        mime = QMimeData()
        mime.setText("/tmp/file; echo arbitrary text")
        with patch.object(terminal.process, "write") as write:
            self.assertFalse(any(event.isAccepted() for event in self.drop_events(terminal, mime)))
            write.assert_not_called()

    def test_move_only_drags_and_finished_sessions_reject_paths(self):
        terminal = self.window.active_terminal()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(Path(self.directory.name) / "file.txt"))])
        with patch.object(terminal.process, "write") as write:
            events = self.drop_events(terminal, mime, Qt.DropAction.MoveAction)
            self.assertFalse(any(event.isAccepted() for event in events))
            terminal.process.finished.emit(7)
            self.assertIs(self.window.active_terminal(), terminal)
            self.assertFalse(any(event.isAccepted() for event in self.drop_events(terminal, mime)))
            write.assert_not_called()

    def test_editor_save_preserves_crlf_and_clears_dirty_state(self):
        path = Path(self.directory.name) / "notes.txt"
        path.write_bytes(b"one\r\ntwo\r\n")
        editor = self.window._add_tab(EditorWidget(str(path), self.window.tabs))
        editor.text_edit.selectAll()
        editor.text_edit.insertPlainText("one\nedited\n")
        self.assertTrue(editor.title.endswith(" *"))
        self.assertTrue(editor.save())
        self.assertEqual(path.read_bytes(), b"one\r\nedited\r\n")
        self.assertFalse(editor.text_edit.document().isModified())
        self.assertEqual(self.labels()[-1], "notes.txt")

    def test_editor_save_preserves_unicode_whitespace_across_chunk_boundaries(self):
        path = Path(self.directory.name) / "unicode.txt"
        expected = "abc😀\u00a0text\u2028line\r\n\r\nend\r\n".encode("utf-8")
        path.write_bytes(expected)
        editor = self.window._add_tab(EditorWidget(str(path), self.window.tabs))
        # A four-unit chunk would otherwise split the emoji's UTF-16 pair.
        with patch("advanced_terminal._EDITOR_SAVE_CHUNK", 4):
            self.assertTrue(editor.save())
        self.assertEqual(path.read_bytes(), expected)

    def test_editor_serialization_keeps_chunks_bounded_for_a_long_line(self):
        editor = self.window.new_editor()
        text = "😀\u00a0" * 40000 + "\nlast line\n"
        editor.text_edit.setPlainText(text)
        chunks = list(document_utf8_chunks(editor.text_edit.document()))
        self.assertGreater(len(chunks), 1)
        self.assertLessEqual(max(map(len, chunks)), 4 * 32768)
        self.assertEqual(b"".join(chunks), text.encode("utf-8"))

    def test_editor_save_preserves_existing_utf8_byte_order_marker(self):
        for contents in ("", "first\r\nsecond\r\n", "\ufeffliteral marker after encoding marker\n"):
            with self.subTest(contents=contents):
                path = Path(self.directory.name) / "with-bom.txt"
                expected = b"\xef\xbb\xbf" + contents.encode("utf-8")
                path.write_bytes(expected)
                editor = self.window._add_tab(EditorWidget(str(path), self.window.tabs))
                self.assertTrue(editor.save())
                self.assertEqual(path.read_bytes(), expected)

    def test_failed_streamed_save_keeps_existing_file_and_dirty_document(self):
        path = Path(self.directory.name) / "atomic.txt"
        path.write_text("original contents", encoding="utf-8")
        editor = self.window._add_tab(EditorWidget(str(path), self.window.tabs))
        editor.text_edit.insertPlainText("changed ")

        def partial_then_error(*_args):
            yield b"partial write"
            raise OSError("simulated write failure")

        with patch("advanced_terminal.document_utf8_chunks", side_effect=partial_then_error), \
                patch.object(QMessageBox, "warning") as warning:
            self.assertFalse(editor.save())
        warning.assert_called_once()
        self.assertEqual(path.read_text(encoding="utf-8"), "original contents")
        self.assertTrue(editor.text_edit.document().isModified())

    def test_editor_save_controls_status_and_zoom_follow_active_document(self):
        self.assertFalse(self.window._save_action.isEnabled())
        path = Path(self.directory.name) / "status.txt"
        path.write_bytes(b"first\r\nsecond\r\n")
        editor = self.window._add_tab(EditorWidget(str(path), self.window.tabs))
        self.assertFalse(editor.save_button.isEnabled())
        self.assertFalse(self.window._save_action.isEnabled())
        editor.text_edit.insertPlainText("new\n")
        self.assertTrue(editor.save_button.isEnabled())
        self.assertTrue(self.window._save_action.isEnabled())
        self.assertIn("Line 2, column 1", self.window._status_label.text())
        self.assertIn("UTF-8 / CRLF", self.window._status_label.text())
        self.assertIn("Unsaved changes", self.window._status_label.text())
        before = editor.text_edit.font().pointSize()
        self.window.change_font_size(1)
        self.assertEqual(editor.text_edit.font().pointSize(), before + 1)
        self.assertTrue(editor.save())
        self.assertFalse(editor.save_button.isEnabled())
        self.assertIn("Saved", self.window._status_label.text())
        self.window.tabs.setCurrentIndex(0)
        self.assertFalse(self.window._save_action.isEnabled())

    def test_cancel_and_discard_handle_unsaved_tabs(self):
        editor = self.window.new_editor()
        editor.text_edit.insertPlainText("keep this text")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
            self.window.close_tab(1)
            self.window.close()
        self.assertIs(self.window.tabs.widget(1), editor)
        self.assertTrue(self.window.isVisible())
        self.assertEqual(editor.text_edit.toPlainText(), "keep this text")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
            self.window.close_tab(1)
        self.assertEqual(self.labels(), ["tab1"])

    def test_save_before_close_writes_the_file(self):
        editor = self.window.new_editor()
        editor.text_edit.insertPlainText("saved before closing\n")
        path = Path(self.directory.name) / "new file.txt"
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Save), \
                patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            self.window.close_tab(1)
        self.assertEqual(self.labels(), ["tab1"])
        self.assertEqual(path.read_text(), "saved before closing\n")

    def test_failed_save_keeps_unsaved_text(self):
        editor = self.window.new_editor()
        editor.text_edit.insertPlainText("do not lose this")
        path = Path(self.directory.name) / "missing-directory" / "notes.txt"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")), \
                patch.object(QMessageBox, "warning") as warning:
            self.assertFalse(editor.save())
        warning.assert_called_once()
        self.assertIsNone(editor.path)
        self.assertTrue(editor.text_edit.document().isModified())
        self.assertEqual(editor.text_edit.toPlainText(), "do not lose this")
        self.assertFalse(path.exists())

    def test_file_dialogs_use_the_black_qt_theme(self):
        self.assertTrue(self.inspect_dialog(self.window.open_editor)["qt_file_dialog"])
        editor = self.window.new_editor()
        editor.text_edit.insertPlainText("not saved yet")
        self.assertTrue(self.inspect_dialog(editor.save)["qt_file_dialog"])
        self.assertIsNone(editor.path)
        self.assertTrue(editor.text_edit.document().isModified())
        self.inspect_dialog(editor.request_close)

    def test_about_shows_literal_author_and_application_icon(self):
        found = self.inspect_dialog(self.window.show_about)
        self.assertIn("Author: JJ Posti <techtimejourney.net>", found["text"])
        self.assertEqual(found["format"], Qt.TextFormat.PlainText)
        self.assertFalse(self.window.windowIcon().isNull())
        self.assertEqual(self.app.desktopFileName(), "advanced-terminal")

    def test_editor_rejects_oversized_files_before_allocating_a_document(self):
        path = Path(self.directory.name) / "large.txt"
        with path.open("wb") as output:
            output.truncate(8 * 1024 * 1024 + 1)
        before = self.window.tabs.count()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")), \
                patch.object(QMessageBox, "warning") as warning:
            self.window.open_editor()
        self.assertEqual(self.window.tabs.count(), before)
        self.assertIn("8 MiB", warning.call_args.args[2])

    @unittest.skipUnless(hasattr(os, "mkfifo"), "requires POSIX named pipes")
    def test_editor_rejects_named_pipes_without_waiting_for_a_writer(self):
        path = Path(self.directory.name) / "pipe"
        os.mkfifo(path)
        with self.assertRaisesRegex(ValueError, "regular UTF-8"):
            EditorWidget(str(path))

    def test_invalid_save_path_keeps_unsaved_editor_open(self):
        editor = self.window.new_editor()
        editor.text_edit.insertPlainText("keep this")
        path = Path(self.directory.name) / "loop"
        path.symlink_to(path.name)
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")), \
                patch.object(QMessageBox, "warning") as warning:
            self.assertFalse(editor.save())
        warning.assert_called_once()
        self.assertIsNone(editor.path)
        self.assertTrue(editor.text_edit.document().isModified())
        self.assertEqual(editor.text_edit.toPlainText(), "keep this")

    def test_nested_window_close_does_not_repeat_prompts_or_discard_new_work(self):
        editor = self.window.new_editor()
        editor.text_edit.insertPlainText("preserve this document")

        def while_prompting(*_args, **_kwargs):
            # Qt modal dialogs run an event loop; signal-driven close requests
            # and shortcuts can otherwise reenter the close review.
            self.window.close()
            self.assertIsNone(self.window.new_editor())
            self.assertIsNone(self.window.new_terminal())
            self.window.close_tab(1)
            return QMessageBox.StandardButton.Cancel

        with patch.object(QMessageBox, "question", side_effect=while_prompting) as question:
            self.window.close()
        question.assert_called_once()
        self.assertFalse(self.window._reviewing_close)
        self.assertFalse(self.window._closing)
        self.assertIs(self.window.tabs.widget(1), editor)
        self.assertTrue(self.window.isVisible())
        self.assertEqual(editor.text_edit.toPlainText(), "preserve this document")

    def test_tab_close_prompt_cannot_be_reentered_by_window_close(self):
        editor = self.window.new_editor()
        editor.text_edit.insertPlainText("preserve this tab")

        def while_prompting(*_args, **_kwargs):
            self.window.close()
            return QMessageBox.StandardButton.Cancel

        with patch.object(QMessageBox, "question", side_effect=while_prompting) as question:
            self.window.close_tab(1)
        question.assert_called_once()
        self.assertFalse(self.window._reviewing_close)
        self.assertFalse(self.window._closing)
        self.assertIs(self.window.tabs.widget(1), editor)
        self.assertEqual(editor.text_edit.toPlainText(), "preserve this tab")


if __name__ == "__main__":
    unittest.main()
