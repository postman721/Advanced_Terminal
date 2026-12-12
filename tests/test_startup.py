"""Wayland startup diagnostics, without relying on a host desktop session."""

import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from advanced_terminal import check_wayland_plugin, qt_platform_for_session


ROOT = Path(__file__).resolve().parents[1]


class StartupTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {}, clear=True)
        self.environment.start()
        self.platform = patch.object(sys, "platform", "linux")
        self.platform.start()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.addCleanup(self.platform.stop)
        self.addCleanup(self.environment.stop)

    def listen(self):
        path = Path(self.directory.name) / "wayland-test"
        try:
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        except PermissionError:
            self.skipTest("this environment does not permit creating Unix listening sockets")
        server.bind(str(path))
        server.listen(4)
        self.addCleanup(server.close)
        return path

    def test_missing_session_explains_wayland_requirement(self):
        with self.assertRaisesRegex(RuntimeError, "requires a Wayland desktop session"):
            qt_platform_for_session()

    def test_explicit_headless_platforms_need_no_desktop(self):
        for platform in ("offscreen", "minimal"):
            with self.subTest(platform=platform):
                os.environ["QT_QPA_PLATFORM"] = platform
                self.assertEqual(qt_platform_for_session(), platform)

    def test_xcb_only_configuration_gets_actionable_diagnostic(self):
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        with self.assertRaisesRegex(RuntimeError, "Remove QT_QPA_PLATFORM"):
            qt_platform_for_session()

    def test_relative_socket_selects_wayland_without_mutating_environment(self):
        path = Path(self.directory.name) / "wayland-test"
        os.environ.update(XDG_RUNTIME_DIR=self.directory.name, WAYLAND_DISPLAY=path.name)
        previous = dict(os.environ)
        with patch("advanced_terminal.Path.stat", return_value=Mock(st_mode=stat.S_IFSOCK)), \
                patch("advanced_terminal.socket.socket") as transport:
            self.assertEqual(qt_platform_for_session(), "wayland")
        transport.return_value.__enter__.return_value.connect.assert_called_once_with(str(path))
        self.assertEqual(dict(os.environ), previous)

    def test_absolute_socket_and_fallback_configuration_use_wayland_only(self):
        path = Path(self.directory.name) / "wayland-test"
        os.environ.update(WAYLAND_DISPLAY=str(path), QT_QPA_PLATFORM="wayland;xcb")
        with patch("advanced_terminal.Path.stat", return_value=Mock(st_mode=stat.S_IFSOCK)), \
                patch("advanced_terminal.socket.socket") as transport:
            self.assertEqual(qt_platform_for_session(), "wayland")
        transport.return_value.__enter__.return_value.connect.assert_called_once_with(str(path))

    def test_live_socket_preflight(self):
        path = self.listen()
        os.environ["WAYLAND_DISPLAY"] = str(path)
        self.assertEqual(qt_platform_for_session(), "wayland")

    def test_stale_socket_is_rejected_before_qt_initializes(self):
        path = Path(self.directory.name) / "stale"
        os.environ["WAYLAND_DISPLAY"] = str(path)
        with patch("advanced_terminal.Path.stat", return_value=Mock(st_mode=stat.S_IFSOCK)), \
                patch("advanced_terminal.socket.socket") as transport:
            transport.return_value.__enter__.return_value.connect.side_effect = ConnectionRefusedError()
            with self.assertRaisesRegex(RuntimeError, "Cannot connect to Wayland"):
                qt_platform_for_session()

    def test_regular_file_cannot_masquerade_as_a_socket(self):
        path = Path(self.directory.name) / "not-a-socket"
        path.touch()
        os.environ["WAYLAND_DISPLAY"] = str(path)
        with self.assertRaisesRegex(RuntimeError, "is not a Wayland socket"):
            qt_platform_for_session()

    def test_inherited_socket_is_validated_without_closing_it(self):
        left, right = socket.socketpair()
        with left, right:
            os.environ["WAYLAND_SOCKET"] = str(left.fileno())
            self.assertEqual(qt_platform_for_session(), "wayland")
            left.sendall(b"still open")
            self.assertEqual(right.recv(32), b"still open")

    def test_inherited_datagram_socket_is_rejected(self):
        left, right = socket.socketpair(type=socket.SOCK_DGRAM)
        with left, right:
            os.environ["WAYLAND_SOCKET"] = str(left.fileno())
            with self.assertRaisesRegex(RuntimeError, "Unix stream socket"):
                qt_platform_for_session()

    def test_legacy_egl_override_selects_generic_wayland_backend(self):
        left, right = socket.socketpair()
        with left, right:
            os.environ.update(WAYLAND_SOCKET=str(left.fileno()), QT_QPA_PLATFORM="wayland-egl")
            self.assertEqual(qt_platform_for_session(), "wayland")

    def test_invalid_inherited_descriptor_reports_error(self):
        os.environ["WAYLAND_SOCKET"] = "-1"
        with self.assertRaisesRegex(RuntimeError, "Cannot connect to Wayland"):
            qt_platform_for_session()

    def test_missing_platform_plugin_has_installation_guidance(self):
        with patch("advanced_terminal.QCoreApplication.libraryPaths", return_value=[self.directory.name]):
            with self.assertRaisesRegex(RuntimeError, "qt6-wayland"):
                check_wayland_plugin("wayland")

    def test_egl_only_plugin_cannot_satisfy_generic_wayland(self):
        plugins = Path(self.directory.name) / "platforms"
        plugins.mkdir()
        (plugins / "libqwayland-egl.so").touch()
        with patch("advanced_terminal.QCoreApplication.libraryPaths", return_value=[self.directory.name]), \
                patch("advanced_terminal.QPluginLoader") as loader:
            with self.assertRaisesRegex(RuntimeError, "Qt 6 Wayland platform plugin"):
                check_wayland_plugin("wayland")
        loader.assert_not_called()

    def test_unloadable_plugin_reports_the_library_error(self):
        plugins = Path(self.directory.name) / "platforms"
        plugins.mkdir()
        (plugins / "libqwayland-generic.so").touch()
        with patch("advanced_terminal.QCoreApplication.libraryPaths", return_value=[self.directory.name]), \
                patch("advanced_terminal.QPluginLoader") as loader:
            loader.return_value.load.return_value = False
            loader.return_value.errorString.return_value = "a required library could not be loaded"
            with self.assertRaisesRegex(RuntimeError, "a required library could not be loaded"):
                check_wayland_plugin("wayland")

    def test_help_and_version_work_without_site_packages_or_display(self):
        for option in ("--help", "--version"):
            result = subprocess.run(
                [sys.executable, "-B", "-S", str(ROOT / "advanced_terminal.py"), option],
                capture_output=True, text=True, timeout=5,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("advanced_terminal", result.stdout)

    def test_missing_session_exits_cleanly_instead_of_qt_abort(self):
        result = subprocess.run(
            [sys.executable, "-B", str(ROOT / "advanced_terminal.py"), "--shell", "/bin/sh"],
            capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("requires a Wayland", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
