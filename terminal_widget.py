"""Draw the terminal grid and translate Qt input into PTY bytes.

The screen/parser lives in terminal_core; this module only presents its cells.
Rendering is deliberately monochrome: ANSI colors cannot override the black
background and white text, while reverse video and selections remain visible.

Author: JJ Posti <techtimejourney.net> 2026
"""

from __future__ import annotations

import math
import re
import shlex
from collections.abc import Mapping
from itertools import groupby, islice
from operator import attrgetter
from urllib.parse import unquote

from PyQt6.QtCore import QEvent, QMimeData, QPointF, QRect, QSignalBlocker, QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import (
    QColor, QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent,
    QFont, QFontDatabase, QFontMetricsF, QInputMethodEvent,
    QKeyEvent, QMouseEvent, QPainter, QPalette, QRegion, QStaticText, QTransform, QWheelEvent,
)
from PyQt6.QtWidgets import QAbstractScrollArea, QApplication, QFrame, QMenu

from terminal_core import PtyProcess, TerminalScreen


BACKGROUND = QColor("#000000")
FOREGROUND = QColor("#eeeeee")
# Neutral emphasis preserves TUI focus and mouse selection without colored text.
REVERSE = QColor("#282828")
SELECTION = QColor("#424242")
CURSOR = QColor("#ffffff")
DROP_BORDER = QColor("#9a9a9a")


_MOUSE_BUTTON_MOTION = 1002
_MOUSE_ANY_MOTION = 1003
_MOUSE_NO_BUTTON = 3
_MOUSE_WHEEL_UP = 64
_MOUSE_WHEEL_DOWN = 65

_KEYPAD = {
    Qt.Key.Key_0: "p", Qt.Key.Key_1: "q", Qt.Key.Key_2: "r",
    Qt.Key.Key_3: "s", Qt.Key.Key_4: "t", Qt.Key.Key_5: "u",
    Qt.Key.Key_6: "v", Qt.Key.Key_7: "w", Qt.Key.Key_8: "x",
    Qt.Key.Key_9: "y", Qt.Key.Key_Period: "n", Qt.Key.Key_Comma: "l",
    Qt.Key.Key_Plus: "k", Qt.Key.Key_Minus: "m", Qt.Key.Key_Asterisk: "j",
    Qt.Key.Key_Slash: "o", Qt.Key.Key_Equal: "X", Qt.Key.Key_Enter: "M",
    Qt.Key.Key_Return: "M", Qt.Key.Key_Insert: "p", Qt.Key.Key_End: "q",
    Qt.Key.Key_Down: "r", Qt.Key.Key_PageDown: "s", Qt.Key.Key_Left: "t",
    Qt.Key.Key_Clear: "u", Qt.Key.Key_Right: "v", Qt.Key.Key_Home: "w",
    Qt.Key.Key_Up: "x", Qt.Key.Key_PageUp: "y", Qt.Key.Key_Delete: "n",
}

_CURSOR_KEYS = {
    Qt.Key.Key_Up: "A", Qt.Key.Key_Down: "B",
    Qt.Key.Key_Right: "C", Qt.Key.Key_Left: "D",
    Qt.Key.Key_Home: "H", Qt.Key.Key_End: "F",
}

_TILDE_KEYS = {
    Qt.Key.Key_Insert: 2, Qt.Key.Key_Delete: 3,
    Qt.Key.Key_PageUp: 5, Qt.Key.Key_PageDown: 6,
    Qt.Key.Key_F5: 15, Qt.Key.Key_F6: 17, Qt.Key.Key_F7: 18,
    Qt.Key.Key_F8: 19, Qt.Key.Key_F9: 20, Qt.Key.Key_F10: 21,
    Qt.Key.Key_F11: 23, Qt.Key.Key_F12: 24,
}


def encode_key(event: QKeyEvent, application_cursor: bool = False,
               application_keypad: bool = False) -> bytes:
    """Encode xterm keys; application shortcuts are handled by the widget."""
    key = event.key()
    modifiers = event.modifiers()
    shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
    alt = bool(modifiers & Qt.KeyboardModifier.AltModifier)
    control = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
    # On layouts using AltGr, Qt reports GroupSwitch (occasionally alongside
    # Ctrl+Alt). The composed character must reach the shell unchanged.
    if modifiers & Qt.KeyboardModifier.GroupSwitchModifier:
        return event.text().encode("utf-8")
    if modifiers & Qt.KeyboardModifier.MetaModifier:
        return b""

    if (application_keypad and (modifiers & Qt.KeyboardModifier.KeypadModifier)
            and key in _KEYPAD):
        return ("\x1bO" + _KEYPAD[key]).encode("ascii")

    modifier = 1 + int(shift) + 2 * int(alt) + 4 * int(control)
    if key in _CURSOR_KEYS:
        suffix = _CURSOR_KEYS[key]
        if modifier != 1:
            return f"\x1b[1;{modifier}{suffix}".encode("ascii")
        prefix = "\x1bO" if application_cursor else "\x1b["
        return (prefix + suffix).encode("ascii")

    if key in _TILDE_KEYS:
        number = _TILDE_KEYS[key]
        parameter = "" if modifier == 1 else f";{modifier}"
        return f"\x1b[{number}{parameter}~".encode("ascii")
    if Qt.Key.Key_F1 <= key <= Qt.Key.Key_F4:
        suffix = chr(ord("P") + key - Qt.Key.Key_F1)
        prefix = "\x1bO" if modifier == 1 else f"\x1b[1;{modifier}"
        return (prefix + suffix).encode("ascii")

    value: bytes
    if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
        value = b"\r"
    elif key == Qt.Key.Key_Backspace:
        value = b"\x08" if control else b"\x7f"
    elif key == Qt.Key.Key_Backtab or (key == Qt.Key.Key_Tab and shift):
        return b"\x1b[Z"
    elif key == Qt.Key.Key_Tab:
        value = b"\t"
    elif key == Qt.Key.Key_Escape:
        value = b"\x1b"
    elif control:
        if Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
            value = bytes([key - Qt.Key.Key_A + 1])
        elif key in (Qt.Key.Key_Space, Qt.Key.Key_At, Qt.Key.Key_2):
            value = b"\x00"
        elif key in (Qt.Key.Key_BracketLeft, Qt.Key.Key_3):
            value = b"\x1b"
        elif key in (Qt.Key.Key_Backslash, Qt.Key.Key_4):
            value = b"\x1c"
        elif key in (Qt.Key.Key_BracketRight, Qt.Key.Key_5):
            value = b"\x1d"
        elif key in (Qt.Key.Key_AsciiCircum, Qt.Key.Key_6):
            value = b"\x1e"
        elif key in (Qt.Key.Key_Underscore, Qt.Key.Key_Minus, Qt.Key.Key_7):
            value = b"\x1f"
        elif key in (Qt.Key.Key_Question, Qt.Key.Key_8):
            value = b"\x7f"
        else:
            return b""
    else:
        value = event.text().encode("utf-8")
    return (b"\x1b" + value) if alt and value else value


# An explicit first character enables fast skipping of clean text; the tail
# removes consecutive controls in one match without retaining empty pieces.
_PASTE_CONTROLS = re.compile(
    r"[\x00-\x08\x0b-\x1f\x7f-\x9f]"
    r"[\x00-\x08\x0b-\x1f\x7f-\x9f]*"
)


def encode_paste(text: str, bracketed: bool = False) -> bytes:
    """Normalize newlines and strip controls, including embedded paste endings."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _PASTE_CONTROLS.sub("", text)
    if not text:
        return b""
    if bracketed:
        return b"\x1b[200~" + text.encode("utf-8") + b"\x1b[201~"
    return text.replace("\n", "\r").encode("utf-8")


_PATH_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]")


def dropped_paths(mime: QMimeData) -> str:
    """Turn a complete local-file drop into separate POSIX shell arguments."""
    urls = mime.urls()
    if not urls:
        return ""
    paths = []
    for url in urls:
        if (not url.isValid() or not url.isLocalFile()
                or url.authority() not in ("", "localhost")
                or url.hasQuery() or url.hasFragment()):
            return ""
        # Decode once, rejecting invalid UTF-8 rather than changing a filename.
        try:
            path = unquote(url.path(QUrl.ComponentFormattingOption.FullyEncoded), errors="strict")
        except UnicodeError:
            return ""
        if not path.startswith("/") or _PATH_CONTROLS.search(path):
            # Reject, rather than silently alter a filename or send a Return.
            return ""
        paths.append(path)
    # Separators also make a drop immediately after a command name useful.
    return " " + shlex.join(paths) + " "


class TerminalWidget(QAbstractScrollArea):
    """A character-cell terminal, with the shell retaining ownership of its input."""

    session_finished = pyqtSignal(int)
    session_error = pyqtSignal(str)

    def __init__(
        self, parent=None, shell: str | None = None, cwd: str | None = None,
        history: int = 10000, font_size: int = 12,
    ) -> None:
        super().__init__(parent)
        self._padding = 16
        self._font_size = max(6, min(48, int(font_size)))
        # Cache only finite style combinations and ASCII glyphs, never output.
        self._fonts: dict[tuple[bool, ...], QFont | None] = {}
        self._ascii_glyphs: dict[tuple[str, bool, bool], tuple[QFont, QStaticText, float]] = {}
        self._selection: tuple[tuple[int, int], tuple[int, int]] | None = None
        self._selecting = False
        self._preedit = ""
        self._blink_on = True
        self._blink_rows: set[int] = set()
        self._unicode_rows: set[int] = set()
        self._full_repaint = True
        self._repaint_blink = False
        self._started = False
        self._ended = False
        self._drop_active = False
        self._wheel_remainder = 0
        self._wheel_source = None
        self._columns, self._rows = 80, 24
        self._default_font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self._default_font.setStyleHint(QFont.StyleHint.Monospace)
        self._default_font.setFixedPitch(True)
        self._measure_font()

        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled)
        self.viewport().setMouseTracking(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setMinimumSize(240, 100)
        self.setAccessibleName("Terminal")
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Base, BACKGROUND)
        palette.setColor(QPalette.ColorRole.Window, BACKGROUND)
        palette.setColor(QPalette.ColorRole.Text, FOREGROUND)
        self.setPalette(palette)
        self.viewport().setAutoFillBackground(True)
        self.verticalScrollBar().setStyleSheet(
            "QScrollBar:vertical { background: #000000; width: 10px; margin: 0; }"
            "QScrollBar::handle:vertical { background: #555555; min-height: 32px; "
            "border-radius: 3px; margin: 2px; }"
            "QScrollBar::handle:vertical:hover, QScrollBar::handle:vertical:pressed "
            "{ background: #aaaaaa; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical "
            "{ height: 0; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical "
            "{ background: none; }"
        )
        self.verticalScrollBar().valueChanged.connect(self._scroll_changed)

        self.process = PtyProcess(shell=shell, cwd=cwd, parent=self)
        self.terminal = TerminalScreen(
            columns=self._columns, rows=self._rows, history=history,
            write_callback=self.process.write,
            bell_callback=self._bell,
        )
        self.process.data_received.connect(self._receive_data)
        self.process.finished.connect(self._session_finished)
        self.process.error.connect(self._session_error)
        self._paint_timer = QTimer(self)
        self._paint_timer.setSingleShot(True)
        self._paint_timer.setInterval(16)
        self._paint_timer.timeout.connect(self._flush_paint)
        self._cursor_timer = QTimer(self)
        self._cursor_timer.setInterval(600)
        self._cursor_timer.timeout.connect(self._blink_cursor)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._full_repaint = True
        self.viewport().update()
        if not self._ended:
            self._blink_on = True
            self._cursor_timer.start()

    def hideEvent(self, event) -> None:
        self._set_drop_active(False)
        self._cursor_timer.stop()
        self._paint_timer.stop()
        # Native glyph layouts are inexpensive to rebuild, but retaining one
        # set per inactive tab wastes memory for sessions that are not painted.
        self._ascii_glyphs.clear()
        self._fonts.clear()
        self._full_repaint = True
        super().hideEvent(event)

    def sizeHint(self) -> QSize:
        return QSize(96 * self._cell_width + 2 * self._padding + self.verticalScrollBar().sizeHint().width(),
                     28 * self._cell_height + 2 * self._padding)

    @property
    def font_size(self) -> int:
        return self._font_size

    def _measure_font(self) -> None:
        self._default_font.setPointSize(self._font_size)
        self.setFont(self._default_font)
        metrics = QFontMetricsF(self._default_font)
        self._cell_width = max(1, math.ceil(metrics.horizontalAdvance("M")))
        self._cell_height = max(1, math.ceil(metrics.height()) + 2)
        self._baseline = math.ceil(metrics.ascent()) + 1
        self._fonts.clear()
        self._ascii_glyphs.clear()

    def start(self) -> None:
        if self._started or self._ended:
            return
        self._started = True
        self._resize_terminal()
        self.process.start(rows=self._rows, columns=self._columns)

    def close_session(self) -> None:
        """Stop repaint timers; the PTY owns asynchronous process cleanup."""
        self._ended = True
        self._preedit = ""
        self._set_drop_active(False)
        self._paint_timer.stop()
        self._cursor_timer.stop()
        QApplication.inputMethod().update(Qt.InputMethodQuery.ImEnabled)
        self.process.close()

    def working_directory(self) -> str | None:
        return self.process.working_directory()

    def set_font_size(self, size: int) -> None:
        size = max(6, min(48, int(size)))
        if size == self._font_size:
            return
        self._font_size = size
        self._measure_font()
        self._resize_terminal()
        self.viewport().update()

    def clear_scrollback(self) -> None:
        self.terminal.clear_history()
        self._clear_selection()
        self._update_scrollbar(True)
        self._full_repaint = True
        self.viewport().update()

    def _bell(self) -> None:
        QApplication.beep()
        QApplication.alert(self.window(), 500)

    def _session_finished(self, code: int) -> None:
        self._receive_data(f"\r\n\x1b[0m[Session exited: {code}]\r\n".encode("ascii"))
        self._ended = True
        self._preedit = ""
        self._drop_active = False
        self._paint_timer.stop()
        self._cursor_timer.stop()
        QApplication.inputMethod().update(Qt.InputMethodQuery.ImEnabled)
        self.viewport().update()
        self.session_finished.emit(code)

    def _session_error(self, message: str) -> None:
        safe = "".join(character for character in message
                       if ord(character) >= 32 and not 0x7F <= ord(character) <= 0x9F)
        self._receive_data(f"\r\n\x1b[0mTerminal error: {safe}\r\n".encode("utf-8"))
        self.session_error.emit(message)

    def _receive_data(self, data: bytes) -> None:
        """Follow new output only when already at the bottom of scrollback."""
        bar = self.verticalScrollBar()
        was_at_bottom = bar.value() == bar.maximum()
        position = bar.value()
        generation = self.terminal.history_generation
        evicted = self.terminal.history_dropped
        history_length = len(self.terminal.history)
        reverse_video = self.terminal.screen.reverse_video
        had_selection = self._selection is not None
        cursor_row = self.terminal.screen.cursor.y
        self.terminal.feed(data)
        dropped = self.terminal.history_dropped - evicted
        # Selection coordinates include history rows. Eviction shifts them;
        # a screen reset invalidates them entirely.
        if generation != self.terminal.history_generation:
            self._clear_selection()
            was_at_bottom = True
        elif dropped and self._selection:
            if min(point[0] for point in self._selection) < dropped:
                self._clear_selection()
            else:
                self._selection = tuple((row - dropped, column) for row, column in self._selection)
        self._update_scrollbar(was_at_bottom, max(0, position - dropped))
        # Archived rows are immutable. New output cannot change an entirely
        # historical viewport unless it evicts a visible row, resets the screen,
        # or changes global reverse video. Keep reading the PTY without painting
        # the same old output on every frame while the user is scrolled up.
        unchanged_history_view = (
            position + self._rows <= history_length
            and dropped <= position
            and generation == self.terminal.history_generation
            and reverse_video == self.terminal.screen.reverse_video
        )
        if (reverse_video != self.terminal.screen.reverse_video
                or (had_selection and self._selection is None)
                or (not unchanged_history_view
                    and (generation != self.terminal.history_generation or dropped
                         or history_length != len(self.terminal.history)
                         or position != bar.value()))):
            self._full_repaint = True
        self.terminal.screen.dirty.update((cursor_row, self.terminal.screen.cursor.y))
        self._repaint_blink |= not self._blink_on
        self._blink_on = True
        if (self.isVisible() and not self._ended and not self._paint_timer.isActive()
                and (not unchanged_history_view or self._full_repaint or self._repaint_blink)):
            self._paint_timer.start()

    def _scroll_changed(self) -> None:
        self._full_repaint = True
        QApplication.inputMethod().update(Qt.InputMethodQuery.ImCursorRectangle)
        self.viewport().update()

    def _flush_paint(self) -> None:
        """Coalesce output into visible row damage, keeping untouched rows cached."""
        screen = self.terminal.screen
        shift = len(self.terminal.history) - self.verticalScrollBar().value()
        rows = {row + shift for row in screen.dirty}
        screen.dirty.clear()
        if self._repaint_blink:
            rows.update(self._blink_rows)
        self._repaint_blink = False
        rows = {row for row in rows if 0 <= row < self._rows}
        if not self.isVisible():
            self._full_repaint = True
            return
        # Candidate windows follow cursor motion as output arrives, including on
        # Wayland. Coalesce these notifications with the normal repaint batch.
        QApplication.inputMethod().update(Qt.InputMethodQuery.ImCursorRectangle)
        # Unicode fallback fonts and stacked accents may exceed a row's bounds.
        # Include previous glyphs too, so replacing one with ASCII erases its ink.
        if (self._full_repaint or self._preedit or rows & self._unicode_rows
                or any(not cell.data.isascii() for row in rows
                       for cell in screen.buffer.get(row - shift, {}).values())):
            self._full_repaint = False
            self.viewport().update()
            return
        region = QRegion()
        for row in rows:
            region |= QRegion(QRect(0, self._padding + row * self._cell_height,
                                    self.viewport().width(), self._cell_height))
        if not region.isEmpty():
            self.viewport().update(region)

    def _update_scrollbar(self, at_bottom: bool, position: int | None = None) -> None:
        bar = self.verticalScrollBar()
        length = len(self.terminal.history)
        # Output is repainted by the frame timer; scrollbar signals would bypass it.
        with QSignalBlocker(bar):
            bar.setPageStep(self._rows)
            bar.setSingleStep(1)
            bar.setRange(0, length)
            if at_bottom:
                bar.setValue(length)
            elif position is not None:
                bar.setValue(position)

    def _resize_terminal(self) -> None:
        self._full_repaint = True
        columns = max(2, (self.viewport().width() - 2 * self._padding) // self._cell_width)
        rows = max(1, (self.viewport().height() - 2 * self._padding) // self._cell_height)
        if (columns, rows) != (self._columns, self._rows):
            bar = self.verticalScrollBar()
            position = bar.value()
            at_bottom = position == bar.maximum()
            evicted = self.terminal.history_dropped
            self._columns, self._rows = columns, rows
            self.terminal.resize(columns, rows)
            self.process.resize(rows, columns)
            self._clear_selection()
            self._blink_rows.clear()
            self._unicode_rows.clear()
            dropped = self.terminal.history_dropped - evicted
            self._update_scrollbar(at_bottom, max(0, position - dropped))
        QApplication.inputMethod().update(Qt.InputMethodQuery.ImCursorRectangle)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "terminal"):
            self._resize_terminal()

    def _row(self, index: int) -> Mapping:
        """Address history and the live grid as one continuous row sequence."""
        history = self.terminal.history
        if index < len(history):
            return history[index] if index >= 0 else {}
        return self.terminal.screen.buffer.get(index - len(history), {})

    def _iter_rows(self, start: int, stop: int):
        """Read a range once, instead of repeatedly indexing a long deque."""
        history = self.terminal.history
        count = len(history)
        if start < count:
            end = min(stop, count)
            if start > count // 2:
                reverse_start = count - end
                reverse_stop = count - start
                reverse_rows = islice(reversed(history), reverse_start, reverse_stop)
                yield from reversed(list(reverse_rows))
            else:
                yield from islice(history, start, end)
        for row in range(max(start, count), stop):
            yield self.terminal.screen.buffer.get(row - count, {})

    def _font_for(self, character, *, grid: bool = False) -> QFont | None:
        """Cache normal styles and fixed-grid ASCII variants together."""
        key = (character.bold, character.italics,
               character.underscore, character.strikethrough, grid)
        if key not in self._fonts:
            font = QFont(self._default_font)
            font.setBold(key[0])
            font.setItalic(key[1])
            font.setUnderline(key[2])
            font.setStrikeOut(key[3])
            if grid:
                metrics = QFontMetricsF(font)
                advance = metrics.horizontalAdvance("M")
                if all(metrics.horizontalAdvance(chr(code)) == advance for code in range(32, 127)):
                    font.setKerning(False)
                    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing,
                                          self._cell_width - advance)
                    metrics = QFontMetricsF(font)
                    if any(metrics.horizontalAdvance(chr(code)) != self._cell_width
                           for code in range(32, 127)):
                        font = None
                else:
                    font = None
            self._fonts[key] = font
        return self._fonts[key]

    def _selection_bounds(self):
        if self._selection is None or self._selection[0] == self._selection[1]:
            return None
        first, last = sorted(self._selection)
        # A drag touching either half of a wide glyph selects the whole glyph.
        default = self.terminal.screen.default_char
        if first[1] and not self._row(first[0]).get(first[1], default).data:
            first = first[0], first[1] - 1
        if last[1] < self._columns and not self._row(last[0]).get(last[1], default).data:
            last = last[0], last[1] + 1
        return first, last

    def paintEvent(self, event) -> None:
        region = event.region()
        if region.contains(self.viewport().rect()):
            self._full_repaint = False
            self._repaint_blink = False
            self.terminal.screen.dirty.clear()
        painter = QPainter(self.viewport())
        try:
            painter.setClipRegion(region)
            painter.fillRect(event.rect(), BACKGROUND)
            top = self.verticalScrollBar().value()
            first = max(0, (event.rect().top() - self._padding) // self._cell_height)
            last = min(self._rows, (event.rect().bottom() - self._padding) // self._cell_height + 1)
            self._paint_rows(painter, top, first, last, region)
            self._paint_cursor_and_preedit(painter, top)
            if self._drop_active:
                painter.setPen(DROP_BORDER)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(self.viewport().rect().adjusted(4, 4, -5, -5), 6, 6)
        finally:
            painter.end()

    def _paint_rows(self, painter: QPainter, top: int, first: int, last: int,
                    clip: QRegion | None = None) -> None:
        screen = self.terminal.screen
        default = screen.default_char
        reverse_video = screen.reverse_video
        bounds = self._selection_bounds()
        # All glyphs use one pen, regardless of requested ANSI colors.
        painter.setPen(FOREGROUND)
        previous_font = None
        for visible_row, row in enumerate(self._iter_rows(top + first, top + last), first):
            y = self._padding + visible_row * self._cell_height
            if clip is not None and not clip.intersects(QRect(
                    0, y, self.viewport().width(), self._cell_height)):
                continue
            self._blink_rows.discard(visible_row)
            self._unicode_rows.discard(visible_row)
            absolute_row = top + visible_row
            selected_start = selected_end = 0
            if bounds and bounds[0][0] <= absolute_row <= bounds[1][0]:
                selected_start = bounds[0][1] if absolute_row == bounds[0][0] else 0
                selected_end = bounds[1][1] if absolute_row == bounds[1][0] else self._columns
            if not row and selected_start == selected_end and not (default.reverse ^ reverse_video):
                continue  # The viewport fill already covers this empty row.
            cells = [row.get(column, default) for column in range(self._columns)]
            selection = selected_start, selected_end
            # Backgrounds precede glyphs so wide characters keep both cells.
            self._paint_row_backgrounds(painter, cells, y, selection, reverse_video)
            previous_font = self._paint_row_text(painter, cells, visible_row, previous_font)

    def _paint_row_backgrounds(self, painter: QPainter, cells, y: int,
                               selection, reverse_video: bool) -> None:
        # Reversal is a cell property; selection is one contiguous overlay.
        start = 0
        for reverse, span in groupby(cells, attrgetter("reverse")):
            end = start + sum(1 for _ in span)
            if reverse != reverse_video:
                painter.fillRect(self._padding + start * self._cell_width, y,
                                 (end - start) * self._cell_width, self._cell_height, REVERSE)
            start = end
        selected_start, selected_end = selection
        if selected_start < selected_end:
            painter.fillRect(self._padding + selected_start * self._cell_width, y,
                             (selected_end - selected_start) * self._cell_width,
                             self._cell_height, SELECTION)

    def _paint_row_text(self, painter: QPainter, cells, visible_row: int, previous_font):
        """Batch plain ASCII; keep Unicode and decorated glyphs on their cells."""
        baseline = self._padding + visible_row * self._cell_height + self._baseline
        left_to_right = (self.layoutDirection() == Qt.LayoutDirection.LeftToRight
                         and QApplication.layoutDirection() == Qt.LayoutDirection.LeftToRight
                         and painter.layoutDirection() != Qt.LayoutDirection.RightToLeft)
        # Fractional/high-DPI rasterization and RTL keep the individual-cell path.
        batch_ascii = left_to_right and painter.device().devicePixelRatioF() == 1
        length = len(cells)
        column = 0
        while column < length:
            character = cells[column]
            x = self._padding + column * self._cell_width
            column += 1
            if not character.data.isascii():
                self._unicode_rows.add(visible_row)
            if not character.data or (character.data == " " and
                    not character.underscore and not character.strikethrough):
                continue
            if character.blink:
                self._blink_rows.add(visible_row)
                if not self._blink_on:
                    continue
            text = character.data
            ascii_glyph = (len(text) == 1 and "!" <= text <= "~"
                           and not character.underscore and not character.strikethrough)
            run_font = None
            if batch_ascii and ascii_glyph and column < length:
                run_font = self._font_for(character, grid=True)
                if run_font is not None:
                    start = column - 1
                    # Cell's four font flags follow its text; background-only
                    # reversal need not split an otherwise uniform ASCII run.
                    style = character[1:5]
                    while column < length:
                        following = cells[column]
                        if (following[1:5] != style or following.blink != character.blink
                                or len(following.data) != 1
                                or not " " <= following.data <= "~"):
                            break
                        column += 1
                    if column > start + 1:
                        text = "".join(cell.data for cell in cells[start:column])
                    else:
                        run_font = None
            layout = None
            if run_font is not None:
                font = run_font
            elif left_to_right and ascii_glyph:
                key = (text, character.bold, character.italics)
                glyph = self._ascii_glyphs.get(key)
                if glyph is None:
                    font = self._font_for(character)
                    layout = QStaticText(text)
                    layout.setTextFormat(Qt.TextFormat.PlainText)
                    layout.prepare(QTransform(), font)
                    glyph = font, layout, QFontMetricsF(font).ascent()
                    # 94 ASCII glyphs × four bold/italic combinations at most.
                    self._ascii_glyphs[key] = glyph
                font, layout, ascent = glyph
            else:
                # Unicode fallback and decorations keep their original layout.
                font = self._font_for(character)
            if font is not previous_font:
                painter.setFont(font)
                previous_font = font
            if layout is None:
                painter.drawText(QPointF(x, baseline), text)
            else:
                painter.drawStaticText(QPointF(x, baseline - ascent), layout)
        return previous_font

    def _cursor_cell(self):
        """Use a wide glyph's whole span without moving the logical cursor."""
        screen = self.terminal.screen
        column = min(screen.cursor.x, self._columns - 1)
        cells = screen.buffer.get(screen.cursor.y, {})
        character = cells.get(column, screen.default_char)
        if not character.data and column:
            column -= 1
            character = cells.get(column, screen.default_char)
        width = 2 if (character.data and column + 1 < self._columns
                      and cells.get(column + 1, screen.default_char).data == "") else 1
        return column, character, width

    def _paint_cursor_and_preedit(self, painter: QPainter, top: int) -> None:
        screen = self.terminal.screen
        cursor = screen.cursor
        column, character, width = self._cursor_cell()
        row = len(self.terminal.history) + cursor.y - top
        if (not self._ended and not cursor.hidden and 0 <= row < self._rows
                and (self._blink_on or not self.hasFocus())):
            rectangle = QRect(self._padding + column * self._cell_width,
                              self._padding + row * self._cell_height,
                              width * self._cell_width, self._cell_height)
            painter.setPen(CURSOR)
            if self.hasFocus():
                painter.fillRect(rectangle, CURSOR)
                painter.setPen(BACKGROUND)
                painter.setFont(self._font_for(character))
                painter.drawText(QPointF(rectangle.x(), rectangle.y() + self._baseline),
                                 character.data)
            else:
                painter.drawRect(rectangle.adjusted(0, 0, -1, -1))
        if self._preedit and 0 <= row < self._rows:
            font = QFont(self._default_font)
            font.setUnderline(True)
            painter.setFont(font)
            painter.setPen(FOREGROUND)
            painter.drawText(QPointF(self._padding + column * self._cell_width,
                                     self._padding + row * self._cell_height + self._baseline),
                             self._preedit)

    def _blink_cursor(self) -> None:
        self._blink_on = not self._blink_on
        if not self.isVisible():
            return
        rows = self._blink_rows.copy()
        cursor = self.terminal.screen.cursor
        row = len(self.terminal.history) + cursor.y - self.verticalScrollBar().value()
        if self.hasFocus() and not cursor.hidden and 0 <= row < self._rows:
            rows.add(row)
        if rows & self._unicode_rows or self._preedit:
            self.viewport().update()
            return
        for row in rows:
            self.viewport().update(0, self._padding + row * self._cell_height,
                                   self.viewport().width(), self._cell_height)

    def _clear_selection(self) -> None:
        self._selection = None
        self._selecting = False

    def _write_input(self, data: bytes) -> None:
        if not data or self._ended:
            return
        bar = self.verticalScrollBar()
        selection_cleared = self._selection is not None and self._selection[0] != self._selection[1]
        display_changed = selection_cleared or bar.value() != bar.maximum() or not self._blink_on
        self._clear_selection()
        bar.setValue(bar.maximum())
        self._blink_on = True
        self.process.write(data)
        if display_changed:
            self.viewport().update()

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.ShortcutOverride and isinstance(event, QKeyEvent):
            modifiers = event.modifiers()
            gui_modifiers = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
            # Let explicitly modified application shortcuts through; ordinary
            # Ctrl/Alt keys (including menu mnemonics) belong to Readline/TUI apps.
            zoom_shortcut = bool(modifiers & Qt.KeyboardModifier.ControlModifier) and event.key() in (
                Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Minus, Qt.Key.Key_0)
            if (not zoom_shortcut and (modifiers & gui_modifiers) != gui_modifiers
                    and encode_key(event)):
                event.accept()
                return True
        return super().event(event)

    def focusNextPrevChild(self, next: bool) -> bool:
        # Tab must complete shell words, never move GUI focus.
        return False

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        modifiers = event.modifiers()
        mask = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
        ctrl_shift = (modifiers & mask) == mask
        if ctrl_shift and key == Qt.Key.Key_C:
            self.copy_selection()
        elif ctrl_shift and key == Qt.Key.Key_V:
            self.paste_clipboard()
        elif ctrl_shift and key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Minus):
            self.set_font_size(self._font_size + (-1 if key == Qt.Key.Key_Minus else 1))
        elif modifiers == Qt.KeyboardModifier.ShiftModifier and key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() + (-self._rows if key == Qt.Key.Key_PageUp else self._rows))
        elif modifiers == Qt.KeyboardModifier.ShiftModifier and key == Qt.Key.Key_Insert:
            self.paste_clipboard()
        else:
            data = encode_key(event, self.terminal.application_cursor, self.terminal.application_keypad)
            if not data:
                event.ignore()
                return
            self._write_input(data)
        event.accept()

    def selected_text(self) -> str:
        bounds = self._selection_bounds()
        if bounds is None:
            return ""
        (first_row, first_column), (last_row, last_column) = bounds
        default = self.terminal.screen.default_char
        lines = []
        # Selection ends are exclusive: column zero excludes the final row.
        stop = last_row if last_column == 0 else last_row + 1
        for index, row in enumerate(self._iter_rows(first_row, stop), first_row):
            start = first_column if index == first_row else 0
            end = last_column if index == last_row else self._columns
            # Only ASCII spaces can be unoccupied terminal padding. Unicode
            # spaces (for example NBSP and ideographic space) are real glyphs.
            lines.append("".join(row.get(column, default).data
                                 for column in range(start, end)).rstrip(" "))
        return "\n".join(lines)

    def copy_selection(self, primary: bool = False) -> None:
        clipboard = QApplication.clipboard()
        if primary and not clipboard.supportsSelection():
            return
        text = self.selected_text()
        if text:
            mode = clipboard.Mode.Selection if primary else clipboard.Mode.Clipboard
            clipboard.setText(text, mode)

    def paste_clipboard(self, primary: bool = False) -> None:
        """Use the same sanitization for normal and middle-button paste."""
        clipboard = QApplication.clipboard()
        if primary and not clipboard.supportsSelection():
            return
        mode = clipboard.Mode.Selection if primary else clipboard.Mode.Clipboard
        self._write_input(encode_paste(clipboard.text(mode), self.terminal.bracketed_paste))

    def _set_drop_active(self, active: bool) -> None:
        if self._drop_active != active:
            self._drop_active = active
            self.viewport().update()

    def _accept_path_drop(self, event: QDropEvent) -> str:
        text = ""
        if not self._ended and event.possibleActions() & Qt.DropAction.CopyAction:
            text = dropped_paths(event.mimeData())
        if text:
            # Inserting a path must never tell the source to move or delete files.
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()
        return text

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        self.dragMoveEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        self._set_drop_active(bool(self._accept_path_drop(event)))

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._set_drop_active(False)
        event.accept()

    def dropEvent(self, event: QDropEvent) -> None:
        self._set_drop_active(False)
        text = self._accept_path_drop(event)
        if text:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self._write_input(encode_paste(text, self.terminal.bracketed_paste))

    def _position_at(self, position: QPointF, insertion: bool = True) -> tuple[int, int]:
        column = int((position.x() - self._padding) / self._cell_width + (0.5 if insertion else 0))
        row = math.floor((position.y() - self._padding) / self._cell_height)
        column = max(0, min(self._columns if insertion else self._columns - 1, column))
        row = max(0, min(self._rows - 1, row))
        return self.verticalScrollBar().value() + row, column

    def _mouse_reporting(self, modifiers) -> bool:
        return bool(self.terminal.mouse_tracking
                    and not (modifiers & Qt.KeyboardModifier.ShiftModifier))

    def _send_mouse(self, position: QPointF, button: int, modifiers,
                    release: bool = False, motion: bool = False) -> None:
        row, column = self._position_at(position, insertion=False)
        x, y = column + 1, row - self.verticalScrollBar().value() + 1
        code = button + (32 if motion else 0)
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            code += 4
        if modifiers & Qt.KeyboardModifier.AltModifier:
            code += 8
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            code += 16
        if self.terminal.sgr_mouse:
            suffix = "m" if release else "M"
            self._write_input(f"\x1b[<{code};{x};{y}{suffix}".encode("ascii"))
        elif x <= 223 and y <= 223:
            if release:
                code = (code & ~3) | 3
            self._write_input(b"\x1b[M" + bytes((32 + code, 32 + x, 32 + y)))

    @staticmethod
    def _mouse_button(buttons) -> int:
        if buttons & Qt.MouseButton.LeftButton:
            return 0
        if buttons & Qt.MouseButton.MiddleButton:
            return 1
        if buttons & Qt.MouseButton.RightButton:
            return 2
        return _MOUSE_NO_BUTTON

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        if self._mouse_reporting(event.modifiers()):
            self._send_mouse(event.position(), self._mouse_button(event.button()), event.modifiers())
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            point = self._position_at(event.position())
            self._selection = point, point
            self._selecting = True
            self.viewport().update()
            event.accept()
        elif event.button() == Qt.MouseButton.MiddleButton:
            self.paste_clipboard(primary=True)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        # A local Shift-drag stays local if Shift is released before the button.
        if self._mouse_reporting(event.modifiers()) and not self._selecting:
            tracking = self.terminal.mouse_tracking
            button = self._mouse_button(event.buttons())
            if (tracking == _MOUSE_ANY_MOTION
                    or (tracking == _MOUSE_BUTTON_MOTION and button != _MOUSE_NO_BUTTON)):
                self._send_mouse(event.position(), button, event.modifiers(), motion=True)
            event.accept()
        elif self._selecting:
            bar = self.verticalScrollBar()
            if event.position().y() < 0:
                bar.setValue(bar.value() - 1)
            elif event.position().y() > self.viewport().height():
                bar.setValue(bar.value() + 1)
            self._selection = self._selection[0], self._position_at(event.position())
            self.viewport().update()
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._mouse_reporting(event.modifiers()) and not self._selecting:
            self._send_mouse(event.position(), self._mouse_button(event.button()),
                             event.modifiers(), release=True)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._selecting:
            self._selection = self._selection[0], self._position_at(event.position())
            self._selecting = False
            self.copy_selection(primary=True)
            self.viewport().update()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self._mouse_reporting(event.modifiers()):
            self.mousePressEvent(event)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mouseDoubleClickEvent(event)
        row_number, column = self._position_at(event.position(), insertion=False)
        row = self._row(row_number)
        default = self.terminal.screen.default_char
        if not row.get(column, default).data and column:
            column -= 1
        def kind(index: int) -> int:
            text = row.get(index, default).data
            if not text and index:
                text = row.get(index - 1, default).data
            if text.isspace():
                return 0
            return 1 if text and (text[0].isalnum() or text[0] in "_./~:-@%+") else 2
        category = kind(column)
        start = end = column
        while start > 0 and kind(start - 1) == category:
            start -= 1
        while end < self._columns - 1 and kind(end + 1) == category:
            end += 1
        self._selection = (row_number, start), (row_number, end + 1)
        self._selecting = False
        self.copy_selection(primary=True)
        self.viewport().update()
        event.accept()

    def wheelEvent(self, event: QWheelEvent) -> None:
        # Trackpads provide pixel deltas; precision wheels provide fractions of
        # a 120-unit detent. Accumulate fractions instead of rounding every tiny
        # event up to three lines (or a full TUI wheel click).
        if event.phase() == Qt.ScrollPhase.ScrollBegin:
            self._wheel_remainder = 0
        pixels = bool(event.pixelDelta().y())
        delta = event.pixelDelta().y() if pixels else event.angleDelta().y()
        if not delta:
            if event.phase() == Qt.ScrollPhase.ScrollEnd:
                self._wheel_remainder = 0
            event.ignore()
            return
        reporting = self._mouse_reporting(event.modifiers())
        source = pixels, reporting
        if source != self._wheel_source or delta * self._wheel_remainder < 0:
            self._wheel_remainder = 0
        self._wheel_source = source
        quantum = self._cell_height if pixels else 120
        self._wheel_remainder += delta if pixels or reporting else delta * 3
        count = abs(self._wheel_remainder) // quantum
        direction = 1 if self._wheel_remainder > 0 else -1
        self._wheel_remainder -= direction * count * quantum
        if event.phase() == Qt.ScrollPhase.ScrollEnd:
            self._wheel_remainder = 0
        if reporting:
            button = _MOUSE_WHEEL_UP if direction > 0 else _MOUSE_WHEEL_DOWN
            for _ in range(min(count, 20)):
                self._send_mouse(event.position(), button, event.modifiers())
        else:
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() - direction * count)
        event.accept()

    def contextMenuEvent(self, event) -> None:
        if self._mouse_reporting(event.modifiers()):
            event.accept()
            return
        menu = QMenu(self)
        menu.aboutToHide.connect(menu.deleteLater)
        action = menu.addAction("Copy", self.copy_selection)
        action.setEnabled(self._selection_bounds() is not None)
        menu.addAction("Paste", self.paste_clipboard).setEnabled(not self._ended)
        menu.addSeparator()
        menu.addAction("Clear scrollback", self.clear_scrollback)
        menu.addAction("Increase font size", lambda: self.set_font_size(self._font_size + 1))
        menu.addAction("Decrease font size", lambda: self.set_font_size(self._font_size - 1))
        menu.exec(event.globalPos())

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self._blink_on = True
        if hasattr(self, "terminal") and self.terminal.focus_reporting:
            self.process.write(b"\x1b[I")
        self.viewport().update()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        if hasattr(self, "terminal") and self.terminal.focus_reporting:
            self.process.write(b"\x1b[O")
        self._preedit = ""
        self.viewport().update()

    def inputMethodEvent(self, event: QInputMethodEvent) -> None:
        if self._ended:
            event.ignore()
            return
        if event.commitString():
            self._write_input(event.commitString().encode("utf-8"))
        self._preedit = event.preeditString()
        self.viewport().update()
        event.accept()

    def inputMethodQuery(self, query: Qt.InputMethodQuery):
        if query == Qt.InputMethodQuery.ImEnabled:
            return not self._ended
        if query == Qt.InputMethodQuery.ImFont:
            return self._default_font
        if query == Qt.InputMethodQuery.ImCursorRectangle:
            cursor = self.terminal.screen.cursor
            column, _, width = self._cursor_cell()
            row = len(self.terminal.history) + cursor.y - self.verticalScrollBar().value()
            return QRect(self._padding + column * self._cell_width,
                         self._padding + row * self._cell_height,
                         width * self._cell_width, self._cell_height)
        if query in (Qt.InputMethodQuery.ImCursorPosition, Qt.InputMethodQuery.ImAnchorPosition):
            return 0
        if query in (Qt.InputMethodQuery.ImSurroundingText, Qt.InputMethodQuery.ImCurrentSelection):
            return ""
        return super().inputMethodQuery(query)

    def closeEvent(self, event) -> None:
        self.close_session()
        super().closeEvent(event)
