"""Verify test setup after an unpacked download loses executable permissions."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "posix" and shutil.which("make") and shutil.which("readlink"),
                     "requires the POSIX launcher and GNU Make")
class DownloadSetupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="advanced-terminal-download-")
        self.addCleanup(temporary.cleanup)
        self.download = Path(temporary.name) / "unpacked source with spaces"
        self.download.mkdir()
        for name in ("Makefile", "advanced_terminal", "advanced_terminal.py"):
            shutil.copyfile(ROOT / name, self.download / name)
        self.launcher = self.download / "advanced_terminal"
        self.launcher.chmod(0o644)
        (self.download / "tests").mkdir()
        self.probe = self.download / "tests/test_download_probe.py"

    def run_make(self, target="test", interpreter=None):
        executable = str(interpreter or sys.executable)
        environment = dict(os.environ, DOWNLOAD_TEST_PYTHON=executable)
        # This is an isolated fixture, not a recursive invocation of the suite.
        environment.pop("MAKEFLAGS", None)
        environment.pop("MFLAGS", None)
        return subprocess.run(
            ["make", "--no-print-directory", f"PYTHON={executable}", target],
            cwd=self.download, env=environment,
            capture_output=True, text=True, timeout=15,
        )

    def test_make_test_prepares_launcher_before_discovery_and_honors_python(self):
        self.assertFalse(os.access(self.launcher, os.X_OK))
        interpreter = self.download / "interpreter with spaces" / "python"
        interpreter.parent.mkdir()
        interpreter.symlink_to(sys.executable)
        self.probe.write_text(
            "import os, subprocess, sys, unittest\n"
            "from pathlib import Path\n"
            "class DownloadProbe(unittest.TestCase):\n"
            "    def test_prepared_download(self):\n"
            "        self.assertEqual(sys.executable, os.environ['DOWNLOAD_TEST_PYTHON'])\n"
            "        self.assertEqual(os.environ['QT_QPA_PLATFORM'], 'offscreen')\n"
            "        launcher = Path.cwd() / 'advanced_terminal'\n"
            "        self.assertTrue(os.access(launcher, os.X_OK))\n"
            "        result = subprocess.run([str(launcher), '--version'],\n"
            "                                capture_output=True, text=True, timeout=5)\n"
            "        self.assertEqual(result.returncode, 0, result.stderr)\n"
            "        self.assertTrue(result.stdout.startswith('advanced_terminal '))\n",
            encoding="utf-8",
        )
        result = self.run_make(interpreter=interpreter)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(os.access(self.launcher, os.X_OK))
        self.assertIn("test_prepared_download", result.stderr)

    def test_preparation_failure_stops_before_running_tests(self):
        self.launcher.unlink()
        self.probe.write_text(
            "from pathlib import Path\n"
            "Path('test-discovery-started').touch()\n",
            encoding="utf-8",
        )
        result = self.run_make()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.download / "test-discovery-started").exists())

    def test_failed_tests_still_fail_make_after_preparation(self):
        self.probe.write_text(
            "import unittest\n"
            "class DownloadProbe(unittest.TestCase):\n"
            "    def test_failure(self):\n"
            "        self.fail('deliberate fixture failure')\n",
            encoding="utf-8",
        )
        result = self.run_make()
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(os.access(self.launcher, os.X_OK))
        self.assertIn("deliberate fixture failure", result.stderr)


if __name__ == "__main__":
    unittest.main()
