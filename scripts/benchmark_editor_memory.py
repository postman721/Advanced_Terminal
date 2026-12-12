#!/usr/bin/env python3
"""Measure temporary Python allocations during an atomic editor save.

Run with the application's Python/PyQt6 environment. Use --source to compare
another extracted revision in a fresh process. The document is loaded before
tracing starts; these results exclude Qt/native memory and are not whole-app RSS.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import gc
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import tracemalloc
from unittest.mock import patch


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1],
                        help="directory containing advanced_terminal.py (default: this release)")
    parser.add_argument("--lines", type=int, default=40000)
    args = parser.parse_args()
    if not 1 <= args.lines <= 60000:
        parser.error("lines must be between 1 and 60000 to stay within the editor's size limit")
    source = args.source.resolve()
    if not (source / "advanced_terminal.py").is_file():
        parser.error(f"advanced_terminal.py is missing from {source}")
    sys.path.insert(0, str(source))
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PyQt6.QtCore import PYQT_VERSION_STR, qVersion
    from PyQt6.QtWidgets import QApplication, QMessageBox
    from advanced_terminal import EditorWidget

    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    with tempfile.TemporaryDirectory(prefix="advanced-terminal-save-") as temporary:
        path = Path(temporary) / "mixed-utf8-crlf.txt"
        digest = hashlib.sha256()
        size = 0
        with path.open("wb") as output:
            for number in range(args.lines):
                # Unique lines, supplementary Unicode, and CRLF exercise both
                # the legacy whole-document conversion and bounded selections.
                row = (f"{number:06d}  mixed UTF-8 café λ 🙂 "
                       "bounded memory while saving text; "
                       "the document keeps its original line endings.\r\n").encode("utf-8")
                output.write(row)
                digest.update(row)
                size += len(row)
        expected_digest = digest.hexdigest()
        editor = EditorWidget(str(path))
        editor.text_edit.document().setModified(True)
        gc.collect()
        # A failed save must report an error instead of opening a modal dialog
        # in a headless benchmark process.
        with patch.object(QMessageBox, "warning") as warning:
            tracemalloc.start()
            started = time.perf_counter()
            succeeded = editor.save()
            seconds = time.perf_counter() - started
            current, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
        if not succeeded or warning.called:
            raise RuntimeError(f"Editor save failed: {warning.call_args}")
        digest = hashlib.sha256()
        with path.open("rb") as saved:
            while chunk := saved.read(65536):
                digest.update(chunk)
        actual_digest = digest.hexdigest()
        if actual_digest != expected_digest:
            raise AssertionError("Saved bytes do not match the original UTF-8/CRLF document")
        editor.close()
        print(json.dumps({
            "measurement": "Python allocations during save of a preloaded document; not Qt/native memory or whole-app RSS",
            "python": sys.version.split()[0],
            "pyqt": PYQT_VERSION_STR,
            "qt_runtime": qVersion(),
            "input_lines": args.lines,
            "input_bytes": size,
            "line_endings": "CRLF",
            "saved_sha256": actual_digest,
            "retained_bytes": current,
            "peak_bytes": peak,
            "save_seconds": round(seconds, 6),
        }, indent=2))


if __name__ == "__main__":
    main()
