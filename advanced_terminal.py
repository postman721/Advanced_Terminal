#!/usr/bin/env python3
"""Advanced Terminal: command line, native Qt window, tabs, and text editor.

Author: JJ Posti <techtimejourney.net> 2026
Apache-2.0; see LICENSE.
"""

from __future__ import annotations

import sys

# Apply before importing our modules or Qt, including when run directly as a script.
sys.dont_write_bytecode = True

import argparse
import os
from pathlib import Path
import shutil
import signal
import socket
import stat

__version__ = "2.5.2"
__author__ = "JJ Posti <techtimejourney.net>"
MAX_EDITOR_BYTES = 8 * 1024 * 1024
_EDITOR_SAVE_CHUNK = 32768


def qt_platform_for_session() -> str | None:
    """Select native Wayland on Linux before Qt can abort on a missing display.

    Pass the selection to QApplication, leaving the shell's environment intact.
    The explicit offscreen/minimal backends are retained for automated checks.
    """
    requested = os.environ.get("QT_QPA_PLATFORM", "").strip()
    if not sys.platform.startswith("linux"):
        return requested or None
    choices = [item.strip() for item in requested.split(";") if item.strip()]
    if len(choices) == 1 and choices[0].split(":", 1)[0] in ("offscreen", "minimal"):
        return choices[0]
    wayland = [item for item in choices if item.split(":", 1)[0] in ("wayland", "wayland-egl")]
    guidance = (
        "Advanced Terminal requires a Wayland desktop session on Linux.\n"
        "Log out and choose a Wayland session at the login screen, then launch again.\n"
        "The matching Qt 6 Wayland platform plugin must also be installed; see README.md."
    )
    if choices and not wayland:
        raise RuntimeError(f"{guidance}\nRemove QT_QPA_PLATFORM={requested!r} or set it to wayland.")
    try:
        inherited = os.environ.get("WAYLAND_SOCKET")
        if inherited is not None:
            descriptor = int(inherited)
            if descriptor < 0 or not stat.S_ISSOCK(os.fstat(descriptor).st_mode):
                raise ValueError("WAYLAND_SOCKET does not identify an open socket")
            # fromfd duplicates the descriptor, so checking it does not consume
            # the connection that libwayland will own when Qt starts.
            with socket.fromfd(descriptor, socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                if (connection.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) != socket.SOCK_STREAM
                        or connection.getsockopt(socket.SOL_SOCKET, socket.SO_DOMAIN) != socket.AF_UNIX):
                    raise ValueError("WAYLAND_SOCKET must identify a connected Unix stream socket")
                connection.getpeername()
        else:
            display = os.environ.get("WAYLAND_DISPLAY") or "wayland-0"
            display_path = Path(display)
            if not display_path.is_absolute():
                runtime = os.environ.get("XDG_RUNTIME_DIR")
                if not runtime or not Path(runtime).is_absolute():
                    raise ValueError("no absolute XDG_RUNTIME_DIR was supplied by a Wayland session")
                display_path = Path(runtime) / display_path
            if not stat.S_ISSOCK(display_path.stat().st_mode):
                raise ValueError(f"{display_path} is not a Wayland socket")
            # A stale socket path must not send Qt into its fatal startup path.
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(0.5)
                connection.connect(os.fspath(display_path))
    except (OSError, ValueError, OverflowError) as exc:
        raise RuntimeError(f"{guidance}\nCannot connect to Wayland: {exc}") from exc
    # This QWidget application uses the generic Wayland backend. Normalize the
    # old wayland-egl override rather than checking one plugin and loading
    # another on distributions that package those plugins separately.
    return next((item for item in wayland if item.split(":", 1)[0] == "wayland"), "wayland")


def read_editor_file(path: Path) -> tuple[str, str]:
    """Bound input memory and reject devices/FIFOs without blocking the GUI."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as source:
        details = os.fstat(source.fileno())
        if not stat.S_ISREG(details.st_mode):
            raise ValueError("The embedded editor opens regular UTF-8 text files only.")
        if details.st_size > MAX_EDITOR_BYTES:
            raise ValueError("This file exceeds the embedded editor's 8 MiB limit. Use a dedicated editor for larger files.")
        # A file can grow after fstat; the bounded read handles that race too.
        raw = source.read(MAX_EDITOR_BYTES + 1)
        if len(raw) > MAX_EDITOR_BYTES:
            raise ValueError("This file exceeds the embedded editor's 8 MiB limit. Use a dedicated editor for larger files.")
    return raw.decode("utf-8"), "\r\n" if b"\r\n" in raw else "\n"


def parse_options(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="advanced_terminal",
        description="Native PyQt6 terminal with a persistent interactive shell per tab. "
                    "Linux desktop use requires Wayland and the Qt 6 Wayland platform plugin.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--shell", default="bash", help="shell executable (default: bash)")
    parser.add_argument("--working-directory", "-d", metavar="DIRECTORY",
                        help="initial working directory (default: current directory)")
    parser.add_argument("--history", type=int, default=10000, metavar="LINES",
                        help="maximum scrollback lines per tab (default: 10000; 0 disables history)")
    parser.add_argument("--font-size", type=int, default=12, metavar="POINTS",
                        help="terminal font size, 6–48 points (default: 12)")
    args = parser.parse_args(argv)
    if os.name != "posix":
        parser.error("a POSIX pseudo-terminal is required; on Windows run inside WSL with WSLg")
    if args.history < 0:
        parser.error("--history must be non-negative")
    if not 6 <= args.font_size <= 48:
        parser.error("--font-size must be between 6 and 48")
    shell = shutil.which(os.path.expanduser(args.shell))
    if not shell:
        parser.error(f"shell executable not found: {args.shell}")
    args.shell = os.path.abspath(shell)
    try:
        directory = Path(args.working_directory or Path.cwd()).expanduser().resolve(strict=True)
        if not directory.is_dir():
            parser.error(f"working directory is not a directory: {directory}")
        args.working_directory = str(directory)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(f"cannot open working directory: {exc}")
    return args


# Parse before loading GUI dependencies so --help and --version work anywhere.
_script_options = parse_options() if __name__ == "__main__" else None
try:
    from PyQt6 import sip
    from PyQt6.QtCore import QCoreApplication, QIODevice, QPluginLoader, QSaveFile, Qt, QTimer, pyqtSignal
    from PyQt6.QtGui import QColor, QCloseEvent, QFontDatabase, QIcon, QKeySequence, QPalette, QTextCursor
    from PyQt6.QtWidgets import (
        QApplication, QFileDialog, QHBoxLayout, QLabel,
        QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy,
        QTabWidget, QToolButton, QVBoxLayout, QWidget,
    )
    from terminal_widget import TerminalWidget
except ImportError as exc:
    if __name__ != "__main__":
        raise
    raise SystemExit(
        f"Cannot load terminal dependencies: {exc}\n"
        "Required dependency: PyQt6."
    ) from exc


def check_wayland_plugin(platform: str | None) -> None:
    """Catch missing plugin libraries before QApplication's native abort path."""
    if not platform or not platform.split(":", 1)[0].startswith("wayland"):
        return
    directories = [Path(path) / "platforms" for path in QCoreApplication.libraryPaths()]
    extra = os.environ.get("QT_QPA_PLATFORM_PLUGIN_PATH")
    if extra:
        directories.extend(Path(path) for path in extra.split(os.pathsep) if path)
    errors = []
    for directory in dict.fromkeys(directories):
        # Qt releases use either name for the generic Wayland platform plugin.
        # An EGL-only plugin cannot satisfy the backend selected above.
        for filename in ("libqwayland.so", "libqwayland-generic.so"):
            candidate = directory / filename
            if not candidate.is_file():
                continue
            loader = QPluginLoader(str(candidate))
            if loader.load():
                return
            errors.append(loader.errorString())
    detail = f"\n{errors[0]}" if errors else ""
    raise RuntimeError(
        "The Qt 6 Wayland platform plugin is missing or cannot be loaded.\n"
        "Install the Wayland plugin matching this Python interpreter's Qt version "
        "(for distribution PyQt6 on Debian/Ubuntu: qt6-wayland).\n"
        "Do not mix distribution Qt plugins with a different pip-installed Qt. See README.md."
        + detail
    )


def configure_application(app: QApplication) -> None:
    """Use one monochrome theme for the window and every Qt-owned dialog."""
    app.setApplicationName("Advanced Terminal")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("JJ Posti")
    app.setOrganizationDomain("techtimejourney.net")
    app.setDesktopFileName("advanced-terminal")
    assets = Path(__file__).with_name("assets")
    app.setWindowIcon(QIcon(str(assets / "advanced-terminal.svg")))
    # Fusion honors our palette consistently, independently of the desktop theme.
    app.setStyle("Fusion")
    font = app.font()
    if 0 < font.pointSizeF() < 10:
        font.setPointSizeF(10)
        app.setFont(font)
    palette = QPalette()
    roles = QPalette.ColorRole
    for color, names in (
        ("#000000", (roles.Base, roles.Shadow)),
        ("#101010", (roles.Window, roles.AlternateBase)),
        ("#191919", (roles.Button, roles.ToolTipBase)),
        ("#eeeeee", (roles.WindowText, roles.Text, roles.ButtonText, roles.ToolTipText,
                     roles.Link, roles.LinkVisited)),
        ("#ffffff", (roles.HighlightedText, roles.BrightText)),
        ("#999999", (roles.PlaceholderText,)),
        ("#424242", (roles.Highlight,)),
        ("#333333", (roles.Mid, roles.Dark)),
        ("#707070", (roles.Light, roles.Midlight)),
    ):
        for role in names:
            palette.setColor(role, QColor(color))
    for role in (roles.WindowText, roles.Text, roles.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#808080"))
    app.setPalette(palette)
    close_icon = (assets / "tab-close.svg").as_posix().replace("\\", "\\\\").replace('"', '\\"')
    app.setStyleSheet("""
        QWidget { background-color: #101010; color: #eeeeee;
                  selection-background-color: #424242; selection-color: #ffffff; }
        QWidget:disabled { color: #808080; }
        QTabWidget::pane { background: #000000; border: 0; border-top: 1px solid #303030; }
        QTabBar::tab { background: #151515; color: #a8a8a8; min-width: 54px; padding: 9px 14px;
                       margin: 8px 4px 8px 0; border: 1px solid #303030;
                       border-bottom: 2px solid #303030; border-radius: 6px; }
        QTabBar::tab:first { margin-left: 12px; }
        QTabBar::tab:hover { color: #eeeeee; background: #202020; border-color: #555555; }
        QTabBar::tab:selected { color: #ffffff; background: #242424;
                               border-color: #555555; border-bottom-color: #eeeeee; }
        QPushButton { background: #191919; border: 1px solid #444444;
                      border-radius: 6px; padding: 6px 12px; }
        QToolButton { background: #191919; border: 1px solid #444444;
                      border-radius: 4px; padding: 2px; }
        QPushButton:default, QPushButton:focus, QPushButton:hover,
        QToolButton:focus, QToolButton:hover { border-color: #aaaaaa; background: #262626; }
        QPushButton:pressed, QToolButton:pressed { background: #333333; }
        QPushButton:disabled, QToolButton:disabled { border-color: #2a2a2a; }
        QMenuBar { background: #101010; padding: 3px 8px; border-bottom: 1px solid #282828; }
        QMenuBar::item { padding: 5px 9px; border-radius: 4px; }
        QMenu { background: #151515; border: 1px solid #444444; padding: 5px; }
        QMenu::item { padding: 7px 24px 7px 12px; border-radius: 4px; }
        QMenu::separator { height: 1px; background: #303030; margin: 5px 8px; }
        QMenu::item:selected, QMenuBar::item:selected { background: #303030; color: #ffffff; }
        QLineEdit, QPlainTextEdit, QAbstractItemView { background: #000000; }
        QLineEdit, QPlainTextEdit { border: 1px solid #333333; border-radius: 5px;
                                  padding: 7px; }
        QLineEdit:focus, QPlainTextEdit:focus { border-color: #666666; }
        QStatusBar { background: #101010; border-top: 1px solid #282828; }
        QStatusBar QLabel { color: #a8a8a8; }
        QStatusBar::item { border: 0; }
        QToolTip { background: #191919; border: 1px solid #666666; padding: 6px; }
    """ + f'QTabBar::close-button {{ image: url("{close_icon}"); width: 12px; height: 12px; margin-right: 8px; }}')


def document_utf8_chunks(document, newline: str = "\n"):
    """Serialize bounded selections, retaining literal Unicode whitespace.

    Qt uses UTF-16 positions and an implicit final paragraph separator. Avoid
    splitting a surrogate pair, and translate only actual paragraph boundaries
    into the file's line ending. No whole-document Python string is allocated.
    """
    cursor = QTextCursor(document)
    end = document.characterCount() - 1
    while cursor.position() < end:
        stop = min(end, cursor.position() + _EDITOR_SAVE_CHUNK)
        if stop < end and 0xD800 <= ord(document.characterAt(stop - 1)) <= 0xDBFF:
            stop -= 1
        cursor.setPosition(stop, QTextCursor.MoveMode.KeepAnchor)
        yield cursor.selectedText().replace("\u2029", newline).encode("utf-8")
        cursor.clearSelection()


class EditorWidget(QWidget):
    """UTF-8 editing with atomic saves and an unsaved-changes prompt."""

    title_changed = pyqtSignal(str)

    def __init__(self, path: str | None = None, parent: QWidget | None = None) -> None:
        resolved = Path(path).expanduser().resolve() if path else None
        # Fail before creating a parent-owned widget, and release the input byte
        # buffer before Qt allocates its document and undo state.
        text, newline = read_editor_file(resolved) if resolved else ("", "\n")
        super().__init__(parent)
        self.path = resolved
        self._newline = newline
        # QPlainTextEdit removes an initial UTF-8 BOM from its document. Keep
        # that encoding marker separately so a save does not silently drop it.
        self._utf8_bom = text.startswith("\ufeff")
        self.label = QLabel(self)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.text_edit = QPlainTextEdit(self)
        self.text_edit.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.text_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.text_edit.setAccessibleName("Text editor")
        self.setFocusProxy(self.text_edit)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(self.label, 1)
        for label, save_as in (("Save", False), ("Save as…", True)):
            button = QPushButton(label, self)
            if not save_as:
                self.save_button = button
                button.setToolTip("Save text file (Ctrl+Shift+S)")
            button.clicked.connect(lambda _checked=False, mode=save_as: self.save(save_as=mode))
            bar.addWidget(button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 16)
        layout.setSpacing(12)
        layout.addLayout(bar)
        layout.addWidget(self.text_edit)
        self.text_edit.setPlainText(text)
        self.text_edit.document().setModified(False)
        self.text_edit.document().modificationChanged.connect(self._update_title)
        self._update_title()

    @property
    def title(self) -> str:
        name = self.path.name if self.path else "Untitled"
        return name + (" *" if self.text_edit.document().isModified() else "")

    def _update_title(self, _modified: bool = False) -> None:
        path_text = str(self.path) if self.path else "Untitled text file"
        self.label.setToolTip(path_text)
        self.label.setText(self.label.fontMetrics().elidedText(
            path_text, Qt.TextElideMode.ElideMiddle, max(0, self.label.width())))
        self.save_button.setEnabled(self.path is None or self.text_edit.document().isModified())
        self.title_changed.emit(self.title)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "save_button"):
            self._update_title()

    def set_font_size(self, size: int) -> None:
        font = self.text_edit.font()
        font.setPointSize(max(6, min(48, int(size))))
        self.text_edit.setFont(font)

    def save(self, *, save_as: bool = False) -> bool:
        if sip.isdeleted(self):
            return False
        path = self.path
        if path is None or save_as:
            # Platform-native dialogs can ignore the application's black palette.
            selected, _ = QFileDialog.getSaveFileName(
                self, "Save text file", str(path or ""),
                options=QFileDialog.Option.DontUseNativeDialog)
            # Closing the window can delete this editor during the modal dialog.
            if not selected or sip.isdeleted(self):
                return False
            try:
                path = Path(selected).expanduser().resolve()
            except (OSError, ValueError, RuntimeError) as exc:
                QMessageBox.warning(self, "Cannot save file", str(exc))
                return False
        output = QSaveFile(str(path))
        if not output.open(QIODevice.OpenModeFlag.WriteOnly):
            QMessageBox.warning(self, "Cannot save file", output.errorString())
            return False
        try:
            if self._utf8_bom and output.write(b"\xef\xbb\xbf") != 3:
                raise OSError(output.errorString() or "Could not write the UTF-8 byte-order marker.")
            for data in document_utf8_chunks(self.text_edit.document(), self._newline):
                if output.write(data) != len(data):
                    raise OSError(output.errorString() or "Could not write the complete text file.")
        except (OSError, UnicodeError) as exc:
            output.cancelWriting()
            QMessageBox.warning(self, "Cannot save file", str(exc))
            return False
        if not output.commit():
            QMessageBox.warning(self, "Cannot save file", output.errorString())
            return False
        self.path = path
        self.text_edit.document().setModified(False)
        self._update_title()
        return True

    def request_close(self) -> bool:
        if sip.isdeleted(self) or not self.text_edit.document().isModified():
            return True
        result = QMessageBox.question(
            self, "Unsaved changes",
            f"Save changes to {self.path.name if self.path else 'Untitled'}?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if sip.isdeleted(self):
            return True
        if result == QMessageBox.StandardButton.Save:
            return self.save()
        return result == QMessageBox.StandardButton.Discard


class MainWindow(QMainWindow):
    """Own tabs until their editors are saved and their PTY children are reaped."""

    shutdown_complete = pyqtSignal()

    def __init__(self, *, shell: str | None = None, cwd: str | None = None,
                 history: int = 10000, font_size: int = 12) -> None:
        super().__init__()
        self.shell, self.initial_directory = shell, cwd or os.getcwd()
        self.history, self.font_size = history, font_size
        self._serial = 0
        self._closing = self._shutdown_emitted = False
        self._reviewing_close = False
        self._retiring: set[TerminalWidget] = set()
        self.setWindowTitle("Advanced Terminal")
        self.resize(1040, 680)
        self.tabs = QTabWidget(self)
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setDocumentMode(True)
        self.tabs.setAccessibleName("Terminal and editor tabs")
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self._current_changed)
        self.tabs.tabBarDoubleClicked.connect(self._tab_double_clicked)
        self.setCentralWidget(self.tabs)
        new_tab = QToolButton(self.tabs)
        new_tab.setText("+")
        new_tab.setStyleSheet("QToolButton { padding: 7px 12px; margin: 8px; border-radius: 6px; }")
        new_tab.setAccessibleName("New terminal tab")
        new_tab.setToolTip("New terminal tab (Ctrl+Shift+T or double-click the current tab)")
        new_tab.clicked.connect(lambda: self.new_terminal())
        self.tabs.setCornerWidget(new_tab, Qt.Corner.TopRightCorner)
        self._build_menus()
        self._status_label = QLabel(self)
        self._status_label.setTextFormat(Qt.TextFormat.PlainText)
        self._status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().setContentsMargins(12, 4, 12, 4)
        self.statusBar().addWidget(self._status_label, 1)
        self._status_timer = QTimer(self)
        self._status_timer.timeout.connect(self._update_status)
        self._status_timer.start(1000)
        self.new_terminal(cwd=self.initial_directory)

    def _action(self, menu, label, callback, shortcut=None):
        action = menu.addAction(label)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(lambda _checked=False: callback())
        return action

    def _build_menus(self):
        file_menu = self.menuBar().addMenu("File")
        self._action(file_menu, "New terminal tab", self.new_terminal, "Ctrl+Shift+T")
        self._action(file_menu, "Close tab", lambda: self.close_tab(self.tabs.currentIndex()), "Ctrl+Shift+W")
        file_menu.addSeparator()
        self._action(file_menu, "New text file", self.new_editor, "Ctrl+Shift+N")
        self._action(file_menu, "Open text file…", self.open_editor, "Ctrl+Shift+O")
        self._save_action = self._action(file_menu, "Save text file", self.save_editor, "Ctrl+Shift+S")
        self._save_action.setEnabled(False)
        file_menu.addSeparator()
        self._action(file_menu, "Quit", self.close, "Ctrl+Shift+Q")
        edit = self.menuBar().addMenu("Edit")
        self._action(edit, "Copy", lambda: self._terminal_action("copy_selection"), "Ctrl+Shift+C")
        self._action(edit, "Paste", lambda: self._terminal_action("paste_clipboard"), "Ctrl+Shift+V")
        self._action(edit, "Clear scrollback", lambda: self._terminal_action("clear_scrollback"))
        view = self.menuBar().addMenu("View")
        self._action(view, "Larger text", lambda: self.change_font_size(1), "Ctrl++")
        self._action(view, "Smaller text", lambda: self.change_font_size(-1), "Ctrl+-")
        self._action(view, "Default text size", lambda: self.change_font_size(reset=True), "Ctrl+0")
        view.addSeparator()
        self._action(view, "Next tab", lambda: self.cycle_tab(1), "Ctrl+Shift+PgDown")
        self._action(view, "Previous tab", lambda: self.cycle_tab(-1), "Ctrl+Shift+PgUp")
        self._action(self.menuBar().addMenu("Help"), "About", self.show_about)

    def active_terminal(self) -> TerminalWidget | None:
        widget = self.tabs.currentWidget()
        return widget if isinstance(widget, TerminalWidget) else None

    def _contains_tab(self, widget: QWidget) -> bool:
        """Check identity without calling Qt on a possibly deleted tab widget."""
        return any(self.tabs.widget(index) is widget for index in range(self.tabs.count()))

    def _terminal_action(self, name):
        widget = self.tabs.currentWidget()
        if isinstance(widget, TerminalWidget):
            getattr(widget, name)()
        elif isinstance(widget, EditorWidget):
            method = {"copy_selection": "copy", "paste_clipboard": "paste"}.get(name)
            if method:
                getattr(widget.text_edit, method)()

    def _update_tab_title(self, widget):
        index = self.tabs.indexOf(widget)
        if index < 0:
            return
        title = widget.title if isinstance(widget, EditorWidget) else widget.property("tab_name")
        self.tabs.setTabText(index, title.replace("&", "&&"))
        self.tabs.setTabToolTip(index, widget.property("exit_status") or title)
        if widget is self.tabs.currentWidget():
            self.setWindowTitle(f"{title} — Advanced Terminal")
            self._update_status()

    def _add_tab(self, widget):
        # Terminal labels are stable IDs; only editor filenames can change.
        if isinstance(widget, EditorWidget):
            widget.set_font_size(self.font_size)
            widget.title_changed.connect(lambda _title: self._update_tab_title(widget))
            widget.text_edit.cursorPositionChanged.connect(self._update_status)
        # Selecting the new tab refreshes its label and focus via currentChanged.
        self.tabs.setCurrentIndex(self.tabs.addTab(widget, ""))
        return widget

    def new_terminal(self, *, cwd: str | None = None) -> TerminalWidget | None:
        if self._closing or self._reviewing_close:
            return None
        active = self.active_terminal()
        directory = cwd or (active.working_directory() if active else None) or self.initial_directory
        if not os.path.isdir(directory):
            directory = os.path.expanduser("~")
        terminal = TerminalWidget(self.tabs, shell=self.shell, cwd=directory,
                                  history=self.history, font_size=self.font_size)
        self._serial += 1
        terminal.setProperty("tab_name", f"tab{self._serial}")
        terminal.session_finished.connect(lambda code: self._session_finished(terminal, code))
        terminal.session_error.connect(lambda message: self.statusBar().showMessage(message, 10000))
        self._add_tab(terminal)
        QTimer.singleShot(0, lambda: self._start_terminal(terminal))
        return terminal

    def _start_terminal(self, terminal: TerminalWidget) -> None:
        if not self._closing and self._contains_tab(terminal):
            terminal.start()

    def _session_finished(self, terminal, code):
        if terminal in self._retiring:
            self._retiring.remove(terminal)
        else:
            index = self.tabs.indexOf(terminal)
            if index >= 0:
                if code != 0 and not self._closing:
                    terminal.setProperty("exit_status", f"Shell exited with status {code}")
                    self._update_tab_title(terminal)
                    self.statusBar().showMessage(f"Shell exited with status {code}; close this tab or open a new one.")
                    return
                self.tabs.removeTab(index)
        terminal.deleteLater()
        if self.tabs.count() == 0 and not self._closing:
            self.close()
        self._finish_shutdown()

    def close_tab(self, index: int) -> None:
        if self._reviewing_close:
            return
        widget = self.tabs.widget(index)
        if widget is None:
            return
        if isinstance(widget, EditorWidget):
            self._reviewing_close = True
            try:
                if not widget.request_close():
                    return
            finally:
                self._reviewing_close = False
        # Tabs may move or disappear while the editor's save dialog is open.
        if not self._contains_tab(widget):
            return
        index = self.tabs.indexOf(widget)
        self.tabs.removeTab(index)
        self._retire_widget(widget)
        if self.tabs.count() == 0:
            self.close()

    def _retire_widget(self, widget):
        """Keep live PTYs owned until asynchronous shutdown emits completion."""
        widget.hide()
        if isinstance(widget, TerminalWidget):
            if not widget.process.is_finished:
                self._retiring.add(widget)
                widget.close_session()
                return
            widget.close_session()
        widget.deleteLater()

    def _current_changed(self, _index):
        widget = self.tabs.currentWidget()
        if widget:
            widget.setFocus(Qt.FocusReason.OtherFocusReason)
            self._update_tab_title(widget)
        else:
            self.setWindowTitle("Advanced Terminal")
        self._update_status()

    def _update_status(self) -> None:
        widget = self.tabs.currentWidget()
        is_editor = isinstance(widget, EditorWidget)
        self._save_action.setEnabled(is_editor and (
            widget.path is None or widget.text_edit.document().isModified()))
        if isinstance(widget, TerminalWidget):
            screen = widget.terminal.screen
            directory = widget.working_directory() or self.initial_directory
            saved = len(widget.terminal.history)
            text = f"{directory}    ·    {screen.columns} × {screen.lines}    ·    {saved:,} saved lines"
        elif is_editor:
            cursor = widget.text_edit.textCursor()
            ending = "CRLF" if widget._newline == "\r\n" else "LF"
            state = "Unsaved changes" if widget.text_edit.document().isModified() else "Saved"
            if widget.path is None:
                state = "Unsaved file"
            text = (f"Line {cursor.blockNumber() + 1}, column {cursor.positionInBlock() + 1}"
                    f"    ·    UTF-8 / {ending}    ·    {state}")
        else:
            text = ""
        self._status_label.setText(text)

    def _tab_double_clicked(self, index):
        # Qt emits one signal per double-click; close buttons keep their own events.
        if index < 0 or index == self.tabs.currentIndex():
            self.new_terminal()

    def cycle_tab(self, delta):
        if self.tabs.count():
            self.tabs.setCurrentIndex((self.tabs.currentIndex() + delta) % self.tabs.count())

    def change_font_size(self, delta=0, *, reset=False):
        active = self.active_terminal()
        current = active.font_size if active else self.font_size
        self.font_size = 12 if reset else max(6, min(48, current + delta))
        for index in range(self.tabs.count()):
            widget = self.tabs.widget(index)
            if isinstance(widget, (TerminalWidget, EditorWidget)):
                widget.set_font_size(self.font_size)

    def new_editor(self) -> EditorWidget | None:
        if not self._closing and not self._reviewing_close:
            return self._add_tab(EditorWidget(parent=self.tabs))

    def open_editor(self) -> None:
        if self._closing or self._reviewing_close:
            return
        terminal = self.active_terminal()
        directory = (terminal.working_directory() if terminal else None) or self.initial_directory
        path, _ = QFileDialog.getOpenFileName(
            self, "Open UTF-8 text file", directory,
            options=QFileDialog.Option.DontUseNativeDialog)
        if not path or self._closing or self._reviewing_close:
            return
        try:
            self._add_tab(EditorWidget(path, self.tabs))
        except (OSError, UnicodeError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Cannot open text file", str(exc))

    def save_editor(self):
        widget = self.tabs.currentWidget()
        if isinstance(widget, EditorWidget):
            widget.save()

    def show_about(self):
        # Plain text keeps the angle brackets in the author's attribution literal.
        dialog = QMessageBox(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle("About Advanced Terminal")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setIconPixmap(self.windowIcon().pixmap(64, 64))
        dialog.setText(
            f"Advanced Terminal {__version__}\n\n"
            "PyQt6 terminal with a real interactive shell process in each tab.\n"
            "Linux desktop use requires Wayland and the Qt 6 Wayland platform plugin.\n"
            f"\nAuthor: {__author__}\nApache License 2.0")
        dialog.exec()

    def closeEvent(self, event: QCloseEvent):
        if self._shutdown_emitted:
            event.accept()
            return
        event.ignore()
        if self._closing or self._reviewing_close:
            return
        widgets = [self.tabs.widget(i) for i in range(self.tabs.count())]
        self._reviewing_close = True
        try:
            for widget in widgets:
                if isinstance(widget, EditorWidget) and not widget.request_close():
                    return
        finally:
            self._reviewing_close = False
        # Shells can exit while an editor's modal save prompt is open.
        widgets = [self.tabs.widget(i) for i in range(self.tabs.count())]
        self._closing = True
        self._status_timer.stop()
        self.hide()
        # An unstarted session can finish synchronously inside close_session().
        # Register every live session before any completion can trigger quitting.
        self._retiring.update(widget for widget in widgets
                              if isinstance(widget, TerminalWidget) and not widget.process.is_finished)
        self.tabs.clear()
        for widget in widgets:
            self._retire_widget(widget)
        self._finish_shutdown()

    def _finish_shutdown(self):
        if self._closing and not self._retiring and not self._shutdown_emitted:
            self._shutdown_emitted = True
            self.shutdown_complete.emit()


def main(argv: list[str] | None = None) -> int:
    if argv is None and _script_options is not None:
        args = _script_options
    else:
        args = parse_options(argv)
    try:
        platform = qt_platform_for_session()
        check_wayland_plugin(platform)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    qt_arguments = [sys.argv[0]]
    if platform:
        qt_arguments.extend(("-platform", platform))
    app = QApplication(qt_arguments)
    configure_application(app)
    app.setQuitOnLastWindowClosed(False)
    window = MainWindow(shell=args.shell, cwd=args.working_directory,
                        history=args.history, font_size=args.font_size)
    window.shutdown_complete.connect(app.quit)
    window.show()
    # Return to Python while Qt is idle so SIGINT/SIGTERM can close sessions.
    pulse = QTimer(app)
    pulse.timeout.connect(lambda: None)
    pulse.start(200)
    handlers = {sig: signal.signal(sig, lambda _sig, _frame: window.close())
                for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        return app.exec()
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)


if __name__ == "__main__":
    raise SystemExit(main())
