#!/usr/bin/env python3
"""Measure Python screen/history allocations; does not launch a GUI or shell.

Run with the application's Python/PyQt6 environment. Use --source to compare
another extracted revision in a fresh process. Results are not whole-app RSS.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import gc
from itertools import islice
import json
from pathlib import Path
import time
import tracemalloc


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1],
                        help="directory containing terminal_core.py (default: this release)")
    parser.add_argument("--lines", type=int, default=12000)
    parser.add_argument("--history", type=int, default=10000)
    parser.add_argument("--columns", type=int, default=80)
    parser.add_argument("--rows", type=int, default=24)
    parser.add_argument("--workload", choices=("ascii", "styled_ascii", "styled_unicode"),
                        default="ascii", help="plain or styled scrollback content")
    args = parser.parse_args()
    if args.lines < 1 or args.history < 0 or args.columns < 10 or args.rows < 1:
        parser.error("lines/rows must be positive, history nonnegative, columns at least 10")
    source = args.source.resolve()
    if not (source / "terminal_core.py").is_file():
        parser.error(f"terminal_core.py is missing from {source}")
    sys.path.insert(0, str(source))
    from terminal_core import TerminalScreen, character_width
    from PyQt6.QtCore import PYQT_VERSION_STR, qVersion

    width = args.columns - 1
    if args.workload == "styled_unicode":
        used = 0
        content = []
        for character in ("界面 cafe\u0301 λ 🙂 " * args.columns):
            cells = max(0, character_width(character))
            if used + cells > width - 9:
                break
            content.append(character)
            used += cells
        body = "".join(content) + " " * (width - 9 - used)
    else:
        body = "a quick brown fox records this reproducible terminal memory workload. "
        body = body[:width - 9].ljust(width - 9)

    gc.collect()
    tracemalloc.start()
    screen = TerminalScreen(args.columns, args.rows, history=args.history)
    started = time.perf_counter()
    for number in range(args.lines):
        if args.workload == "ascii":
            row = f"{number:08d} " + body
        else:
            row = f"\x1b[1m{number:08d}\x1b[0m \x1b[4m{body}\x1b[0m"
        screen.feed(row.encode("utf-8") + b"\r\n")
    feed_seconds = time.perf_counter() - started
    gc.collect()
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    # Exercise the same per-column access a viewport uses, outside tracing.
    # The checksum makes an accidental loss of styles/glyphs visible in a
    # baseline comparison; elapsed time is diagnostic, never a test gate.
    default = screen.screen.default_char
    def scan_rows(rows):
        checksum = 0
        for history_row in rows:
            for column in range(args.columns):
                cell = history_row.get(column, default)
                checksum += sum(map(ord, cell.data)) + cell.bold + cell.underscore
        return checksum

    started = time.perf_counter()
    checksum = scan_rows(screen.history)
    scan_seconds = time.perf_counter() - started
    page = tuple(islice(reversed(screen.history), args.rows))
    started = time.perf_counter()
    for _ in range(100):
        scan_rows(page)
    page_scan_ms = (time.perf_counter() - started) * 1000 / 100
    print(json.dumps({
        "measurement": "Python screen/history allocations after imports; not whole-app RSS",
        "python": sys.version.split()[0],
        "pyqt": PYQT_VERSION_STR,
        "qt_runtime": qVersion(),
        "workload": args.workload,
        "columns": args.columns,
        "rows": args.rows,
        "input_lines": args.lines,
        "history_limit": args.history,
        "retained_history_rows": len(screen.history),
        "retained_bytes": current,
        "peak_bytes": peak,
        "traced_feed_seconds": round(feed_seconds, 6),
        "history_scan_seconds": round(scan_seconds, 6),
        "page_scan_ms": round(page_scan_ms, 6),
        "scan_measurement": "model get plus glyph/style checksum; no Qt painting",
        "history_checksum": checksum,
    }, indent=2))


if __name__ == "__main__":
    main()
