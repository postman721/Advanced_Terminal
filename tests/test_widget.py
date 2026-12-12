"""Input, composition, and rendering regressions for the terminal viewport."""

import gc
import os
import unittest
import weakref
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QInputMethodEvent, QMouseEvent, QWheelEvent
from PyQt6.QtWidgets import QApplication

from terminal_widget import TerminalWidget


class WidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.widget = TerminalWidget(history=20)
        self.widget.resize(600, 300)
        self.widget.show()
        self.app.processEvents()

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def wheel(self, *, angle=0, pixels=0, phase=Qt.ScrollPhase.NoScrollPhase):
        event = QWheelEvent(
            QPointF(24, 24), QPointF(24, 24), QPoint(0, pixels), QPoint(0, angle),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, phase, False,
        )
        self.widget.wheelEvent(event)
        return event

    def test_precision_wheel_accumulates_fractional_lines(self):
        bar = self.widget.verticalScrollBar()
        bar.setRange(0, 200)
        bar.setValue(100)
        for _ in range(3):
            self.wheel(angle=10)
        self.assertEqual(bar.value(), 100)
        self.wheel(angle=10)
        self.assertEqual(bar.value(), 99)
        for _ in range(8):
            self.wheel(angle=10)
        self.assertEqual(bar.value(), 97)
        self.wheel(angle=-120)
        self.assertEqual(bar.value(), 100)

    def test_trackpad_prefers_pixels_and_scrolls_by_cell_height(self):
        bar = self.widget.verticalScrollBar()
        bar.setRange(0, 200)
        bar.setValue(100)
        height = self.widget._cell_height
        # Some platforms include both deltas; the pixel value is authoritative.
        self.wheel(angle=120, pixels=height - 1)
        self.assertEqual(bar.value(), 100)
        self.wheel(angle=120, pixels=1)
        self.assertEqual(bar.value(), 99)
        self.wheel(pixels=-height)
        self.assertEqual(bar.value(), 100)

    def test_new_gesture_discards_unconsumed_pixels(self):
        bar = self.widget.verticalScrollBar()
        bar.setRange(0, 200)
        bar.setValue(100)
        height = self.widget._cell_height
        self.wheel(pixels=height - 1, phase=Qt.ScrollPhase.ScrollBegin)
        self.wheel(phase=Qt.ScrollPhase.ScrollEnd)
        self.wheel(pixels=1, phase=Qt.ScrollPhase.ScrollBegin)
        self.assertEqual(bar.value(), 100)
        self.wheel(pixels=height - 1)
        self.assertEqual(bar.value(), 99)

    def test_tui_receives_one_wheel_click_per_complete_detent(self):
        self.widget.terminal.feed(b"\x1b[?1000;1006h")
        with patch.object(self.widget.process, "write") as write:
            for _ in range(3):
                self.wheel(angle=30)
            write.assert_not_called()
            self.wheel(angle=30)
            write.assert_called_once()
            self.assertTrue(write.call_args.args[0].startswith(b"\x1b[<64;"))
            self.assertTrue(write.call_args.args[0].endswith(b"M"))

    def test_shift_selection_remains_local_when_shift_is_released(self):
        widget = self.widget
        widget.terminal.feed(b"\x1b[?1002hhello selection")
        start = QPointF(widget._padding, widget._padding + widget._cell_height / 2)
        end = QPointF(widget._padding + 5 * widget._cell_width, start.y())
        press = QMouseEvent(QEvent.Type.MouseButtonPress, start, start,
                            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.ShiftModifier)
        move = QMouseEvent(QEvent.Type.MouseMove, end, end,
                           Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)
        release = QMouseEvent(QEvent.Type.MouseButtonRelease, end, end,
                              Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                              Qt.KeyboardModifier.NoModifier)
        with patch.object(widget.process, "write") as write:
            widget.mousePressEvent(press)
            widget.mouseMoveEvent(move)
            self.assertEqual(widget.selected_text(), "hello")
            widget.mouseReleaseEvent(release)
            write.assert_not_called()
        self.assertFalse(widget._selecting)

    def test_cursor_on_wide_tail_paints_whole_glyph_and_matches_ime_anchor(self):
        widget = self.widget
        widget.terminal.feed("界\x1b[2G".encode("utf-8"))
        self.assertEqual(widget.terminal.screen.cursor.x, 1)
        painter = Mock()
        with patch.object(widget, "hasFocus", return_value=True):
            widget._paint_cursor_and_preedit(painter, 0)
        rectangle = painter.fillRect.call_args.args[0]
        self.assertEqual(rectangle.x(), widget._padding)
        self.assertEqual(rectangle.width(), 2 * widget._cell_width)
        self.assertEqual(rectangle, widget.inputMethodQuery(Qt.InputMethodQuery.ImCursorRectangle))
        self.assertEqual(painter.drawText.call_args.args[1], "界")
        self.assertEqual(widget.terminal.screen.cursor.x, 1)

    def test_ime_anchor_is_updated_after_output_and_scrolling(self):
        widget = self.widget
        with patch("terminal_widget.QApplication.inputMethod") as input_method:
            widget._receive_data(b"a new prompt")
            widget._flush_paint()
            input_method.return_value.update.assert_any_call(Qt.InputMethodQuery.ImCursorRectangle)
            input_method.return_value.update.reset_mock()
            bar = widget.verticalScrollBar()
            bar.setRange(0, 10)
            bar.setValue(5)
            input_method.return_value.update.assert_called_with(Qt.InputMethodQuery.ImCursorRectangle)

    def test_shrinking_window_preserves_scrolled_up_view_when_history_evicts(self):
        widget = self.widget
        widget._receive_data(b"".join(f"line {number:02d}\r\n".encode("ascii")
                                     for number in range(50)))
        bar = widget.verticalScrollBar()
        self.assertEqual(bar.maximum(), 20)
        bar.setValue(10)
        before = dict(widget._row(bar.value()))
        evicted = widget.terminal.history_dropped
        widget.resize(widget.width(), 2 * widget._padding + 5 * widget._cell_height)
        self.app.processEvents()
        dropped = widget.terminal.history_dropped - evicted
        self.assertGreater(dropped, 0)
        self.assertEqual(bar.value(), 10 - dropped)
        self.assertEqual(dict(widget._row(bar.value())), before)

    def historical_view(self, position=10):
        """Prepare a painted viewport wholly within retained history."""
        widget = self.widget
        widget.resize(widget.width(), 2 * widget._padding + 4 * widget._cell_height)
        self.app.processEvents()
        widget._receive_data(b"".join(f"line {number:02d}\r\n".encode("ascii")
                                     for number in range(40)))
        widget.verticalScrollBar().setValue(position)
        widget.viewport().repaint()
        widget._paint_timer.stop()
        widget._blink_on = True

    def test_retained_history_does_not_repaint_until_visible_rows_are_evicted(self):
        self.historical_view()
        widget = self.widget
        bar = widget.verticalScrollBar()
        before = [dict(row) for row in widget._iter_rows(bar.value(), bar.value() + widget._rows)]
        with patch.object(widget._paint_timer, "start") as schedule:
            for _ in range(10):
                widget._receive_data(b"new output\r\n")
            schedule.assert_not_called()
            self.assertFalse(widget._full_repaint)
            self.assertEqual(bar.value(), 0)
            self.assertEqual([dict(row) for row in widget._iter_rows(0, widget._rows)], before)
            # The next row evicts the top visible line and must redraw it.
            widget._receive_data(b"changed visible output\r\n")
            schedule.assert_called_once()
            self.assertTrue(widget._full_repaint)

    def test_evicted_selection_repaints_even_when_visible_history_is_retained(self):
        self.historical_view()
        widget = self.widget
        widget._selection = (0, 0), (12, 3)
        widget.viewport().repaint()
        with patch.object(widget._paint_timer, "start") as schedule:
            widget._receive_data(b"new output\r\n")
            self.assertIsNone(widget._selection)
            schedule.assert_called_once()
            self.assertTrue(widget._full_repaint)

    def test_global_reverse_video_redraws_retained_history(self):
        self.historical_view()
        widget = self.widget
        with patch.object(widget.viewport(), "update") as repaint:
            widget._receive_data(b"\x1b[?5h")
            widget._flush_paint()
            repaint.assert_called_once_with()
        self.assertTrue(widget.terminal.screen.reverse_video)

    def test_copy_preserves_non_ascii_spaces_and_trims_only_grid_padding(self):
        widget = self.widget
        widget.terminal.feed("A\u00a0\r\nB\u3000".encode("utf-8"))
        widget._selection = (0, 0), (1, 3)
        self.assertEqual(widget.selected_text(), "A\u00a0\nB\u3000")
        widget.copy_selection()
        self.assertEqual(QApplication.clipboard().text(), "A\u00a0\nB\u3000")

    def test_hiding_tab_releases_glyph_layouts_and_show_rebuilds_without_text_loss(self):
        widget = self.widget
        widget.resize(1100, 600)
        self.app.processEvents()
        data = "".join(f"\x1b[{style}m{chr(code)}"
                       for code in range(33, 127) for style in ("0", "1", "0;3", "1;3"))
        widget._receive_data(data.encode("ascii"))
        widget.viewport().repaint()
        self.assertGreater(len(widget._ascii_glyphs), 100)
        layouts = [weakref.ref(value[1]) for value in widget._ascii_glyphs.values()]
        before = widget.terminal.screen.display
        widget.hide()
        gc.collect()
        self.assertTrue(all(reference() is None for reference in layouts))
        self.assertEqual(widget._ascii_glyphs, {})
        self.assertEqual(widget._fonts, {})
        self.assertFalse(widget._paint_timer.isActive())
        self.assertFalse(widget._cursor_timer.isActive())
        widget.show()
        self.app.processEvents()
        self.assertEqual(widget.terminal.screen.display, before)
        self.assertGreater(len(widget._ascii_glyphs), 100)

    def test_ended_session_clears_composition_and_cannot_restart(self):
        widget = self.widget
        widget.inputMethodEvent(QInputMethodEvent("unfinished", []))
        self.assertEqual(widget._preedit, "unfinished")
        widget.close_session()
        self.assertEqual(widget._preedit, "")
        event = QInputMethodEvent("stale", [])
        event.setCommitString("not sent")
        with patch.object(widget.process, "write") as write, patch.object(widget.process, "start") as start:
            widget.inputMethodEvent(event)
            widget.start()
            write.assert_not_called()
            start.assert_not_called()
        self.assertEqual(widget._preedit, "")
        self.assertFalse(event.isAccepted())
        self.assertFalse(widget.inputMethodQuery(Qt.InputMethodQuery.ImEnabled))

    def test_failed_shell_exit_removes_composition(self):
        self.widget.inputMethodEvent(QInputMethodEvent("unfinished", []))
        self.widget._session_finished(7)
        self.assertEqual(self.widget._preedit, "")
        self.assertFalse(self.widget.inputMethodQuery(Qt.InputMethodQuery.ImEnabled))
        self.assertIn("[Session exited: 7]", "\n".join(self.widget.terminal.screen.display))

if __name__ == "__main__":
    unittest.main()
