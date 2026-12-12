"""Exercise real disposable POSIX shells and asynchronous PTY cleanup."""

import os
from pathlib import Path
import shlex
import shutil
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from terminal_core import PtyProcess


@unittest.skipUnless(os.name == "posix" and shutil.which("sh") and shutil.which("stty"),
                     "requires a POSIX shell and stty")
class PtyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # A bare QCoreApplication cannot later host the GUI suites when this
        # module runs first. Share one widget-capable application in any order.
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.output = bytearray()
        self.errors = []
        self.exit_codes = []
        # A non-login POSIX sh with ENV disabled avoids user startup files.
        self.process = PtyProcess(shell=shutil.which("sh"), cwd=self.directory.name,
                                  env={"ENV": "", "PS1": ""})
        self.process.data_received.connect(self.output.extend)
        self.process.error.connect(self.errors.append)
        self.process.finished.connect(self.exit_codes.append)

    def wait_for(self, condition, timeout=4.0):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(condition(), (self.errors, bytes(self.output[-1000:])))

    def start_ready(self, rows=24, columns=80):
        self.assertTrue(self.process.start(rows=rows, columns=columns), self.errors)
        self.assertTrue(self.process.write(
            b"stty -echo; printf '\\n%s\\n' __AT_READY__\n"))
        self.wait_for(lambda: b"\r\n__AT_READY__\r\n" in self.output)
        self.output.clear()

    def tearDown(self):
        self.process.close()
        self.wait_for(lambda: self.process.is_finished)
        self.process.deleteLater()
        self.app.processEvents()
        self.directory.cleanup()

    def test_controlling_terminal_persistent_state_and_resize(self):
        self.start_ready(rows=37, columns=111)
        self.assertTrue(self.process.write(
            b"value=kept; test -t 0 && test -t 1 && printf 'TTY_OK\\n'; stty size\n"))
        self.wait_for(lambda: b"37 111\r\n" in self.output)
        self.assertIn(b"TTY_OK\r\n", self.output)
        self.process.resize(19, 73)
        self.assertTrue(self.process.write(
            b"printf 'STATE:%s:%s\\n' \"$value\" \"$PWD\"; stty size\n"))
        self.wait_for(lambda: b"19 73\r\n" in self.output)
        self.assertIn(f"STATE:kept:{self.directory.name}\r\n".encode(), self.output)
        self.assertEqual(self.errors, [])

    def test_exit_drains_output_and_reports_status_once(self):
        self.start_ready()
        code = 'import sys; sys.stdout.write("Q" * 65536 + "\\nDONE\\n")'
        command = f"{shlex.quote(sys.executable)} -B -c {shlex.quote(code)}; exit 7\n"
        self.assertTrue(self.process.write(command.encode()))
        self.wait_for(lambda: self.process.is_finished)
        self.assertEqual(self.exit_codes, [7])
        self.assertEqual(self.output.count(b"Q"), 65536)
        self.assertIn(b"\r\nDONE\r\n", self.output)
        self.assertFalse(self.process.is_running)
        self.assertIsNone(self.process._master_fd)
        self.assertIsNone(self.process._error_fd)
        self.assertIsNone(self.process._exit_fd)
        self.assertEqual(self.errors, [])

    def test_close_escalates_when_shell_and_job_ignore_hangup(self):
        self.start_ready()
        self.assertTrue(self.process.write(
            b"trap '' HUP TERM; printf '\\n%s\\n' __AT_STUBBORN__; "
            b"while :; do sleep 1; done\n"))
        self.wait_for(lambda: b"\r\n__AT_STUBBORN__\r\n" in self.output)
        started = time.monotonic()
        self.process.close()
        self.wait_for(lambda: self.process.is_finished)
        self.assertLess(time.monotonic() - started, 3.0)
        self.assertFalse(self.process.is_running)
        self.assertEqual(len(self.exit_codes), 1)

    def test_failed_shell_exec_reports_error_and_reaps_child(self):
        executable = Path(self.directory.name, "invalid-shell")
        executable.write_bytes(b"not an executable format\n")
        executable.chmod(0o700)
        self.process._shell = str(executable)
        self.assertTrue(self.process.start())
        self.wait_for(lambda: self.process.is_finished)
        self.assertEqual(self.exit_codes, [127])
        self.assertTrue(any("Could not start shell" in error for error in self.errors))
        self.assertIsNone(self.process._master_fd)
        self.assertFalse(self.process.is_running)


if __name__ == "__main__":
    unittest.main()
