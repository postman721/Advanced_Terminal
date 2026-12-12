"""Exercise install/launch boundaries without writing to system directories."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "posix" and shutil.which("readlink"), "POSIX launcher required")
class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="advanced-terminal-launch-")
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.caller = self.base / "caller with spaces"
        self.caller.mkdir()
        self.bin = self.base / "capture-bin"
        self.bin.mkdir()
        self.capture = self.base / "invocation.json"
        python = self.bin / "python3"
        python.write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "with open(os.environ['TERMINAL_TEST_CAPTURE'], 'w') as stream:\n"
            "    json.dump({'argv': sys.argv[1:], 'cwd': os.getcwd()}, stream)\n",
            encoding="utf-8",
        )
        python.chmod(0o755)
        self.environment = dict(
            os.environ,
            PATH=str(self.bin) + os.pathsep + os.environ.get("PATH", os.defpath),
            TERMINAL_TEST_CAPTURE=str(self.capture),
        )

    def launch(self, path, *arguments):
        return subprocess.run(
            [str(path), *arguments], cwd=self.caller, env=self.environment,
            text=True, capture_output=True, timeout=10,
        )

    def test_source_symlink_preserves_arguments_and_working_directory(self):
        launcher = self.base / "linked terminal"
        launcher.symlink_to(ROOT / "advanced_terminal")
        arguments = ["--working-directory", "folder with spaces", "literal;$(untouched)"]
        result = self.launch(launcher, *arguments)
        self.assertEqual(result.returncode, 0, result.stderr)
        invocation = json.loads(self.capture.read_text(encoding="utf-8"))
        self.assertEqual(invocation["cwd"], str(self.caller))
        self.assertEqual(invocation["argv"], ["-B", str(ROOT / "advanced_terminal.py"), *arguments])

    def test_incomplete_installation_has_actionable_error(self):
        launcher = self.base / "advanced_terminal"
        shutil.copy2(ROOT / "advanced_terminal", launcher)
        result = self.launch(launcher)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Cannot find advanced_terminal.py", result.stderr)
        self.assertIn("reinstall", result.stderr)
        self.assertFalse(self.capture.exists())

    def test_missing_python_has_actionable_error(self):
        launcher = self.base / "advanced_terminal"
        shutil.copy2(ROOT / "advanced_terminal", launcher)
        (self.base / "advanced_terminal.py").write_text("", encoding="utf-8")
        (self.bin / "python3").unlink()
        (self.bin / "readlink").symlink_to(shutil.which("readlink"))
        self.environment["PATH"] = str(self.bin)
        result = self.launch(launcher)
        self.assertEqual(result.returncode, 127)
        self.assertIn("Python 3.10 or newer and PyQt6", result.stderr)


@unittest.skipUnless(os.name == "posix" and shutil.which("make"), "GNU Make installation required")
class PackagingTests(unittest.TestCase):
    def test_staged_install_launch_and_uninstall_preserve_unrelated_files(self):
        with tempfile.TemporaryDirectory(prefix="advanced-terminal-package-") as temporary:
            base = Path(temporary)
            stage = base / "stage with spaces"
            prefix = "/opt/advanced terminal"
            command = ["make", "--no-print-directory", f"DESTDIR={stage}", f"PREFIX={prefix}"]
            installed = subprocess.run(
                [*command, "install"], cwd=ROOT, text=True, capture_output=True, timeout=20,
            )
            self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
            installed_prefix = stage / prefix.lstrip("/")
            launcher = installed_prefix / "bin/advanced_terminal"
            application = installed_prefix / "share/advanced-terminal"
            desktop = installed_prefix / "share/applications/advanced-terminal.desktop"
            icon_root = installed_prefix / "share/icons/hicolor"
            for name in (
                "advanced_terminal.py", "terminal_core.py", "terminal_widget.py",
                "README.md", "CHANGELOG.md", "LICENSE", "terminal-preview.png",
                "assets/advanced-terminal.svg", "assets/advanced-terminal.png", "assets/tab-close.svg",
            ):
                self.assertEqual((application / name).read_bytes(), (ROOT / name).read_bytes(), name)
            self.assertTrue(os.access(launcher, os.X_OK))
            self.assertTrue(desktop.is_file())
            self.assertTrue((icon_root / "scalable/apps/advanced-terminal.svg").is_file())
            self.assertTrue((icon_root / "48x48/apps/advanced-terminal.png").is_file())
            environment = dict(os.environ)
            for name in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "QT_QPA_PLATFORM"):
                environment.pop(name, None)
            result = subprocess.run(
                [str(launcher), "--version"], cwd=base, env=environment,
                text=True, capture_output=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertRegex(result.stdout, r"^advanced_terminal \d+\.\d+\.\d+\s*$")
            self.assertFalse(list(application.rglob("*.pyc")))
            self.assertFalse(list(application.rglob("__pycache__")))
            if shutil.which("desktop-file-validate"):
                validated = subprocess.run(
                    ["desktop-file-validate", str(desktop)], text=True,
                    capture_output=True, timeout=10,
                )
                self.assertEqual(validated.returncode, 0, validated.stdout + validated.stderr)
            unrelated = application / "user-notes.txt"
            unrelated.write_text("preserve me", encoding="utf-8")
            unrelated_asset = application / "assets/custom.svg"
            unrelated_asset.write_text("custom artwork", encoding="utf-8")
            removed = subprocess.run(
                [*command, "uninstall"], cwd=ROOT, text=True, capture_output=True, timeout=20,
            )
            self.assertEqual(removed.returncode, 0, removed.stdout + removed.stderr)
            self.assertFalse(launcher.exists())
            self.assertFalse(desktop.exists())
            self.assertFalse((application / "advanced_terminal.py").exists())
            self.assertFalse((icon_root / "scalable/apps/advanced-terminal.svg").exists())
            self.assertFalse((icon_root / "48x48/apps/advanced-terminal.png").exists())
            self.assertEqual(unrelated.read_text(encoding="utf-8"), "preserve me")
            self.assertEqual(unrelated_asset.read_text(encoding="utf-8"), "custom artwork")


if __name__ == "__main__":
    unittest.main()
