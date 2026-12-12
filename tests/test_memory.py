"""Guard bounded parser state and practical ASCII scrollback memory use."""

import gc
import tracemalloc
import unittest

from terminal_core import TerminalScreen


class MemoryTests(unittest.TestCase):
    def test_ascii_history_stays_compact_and_clearing_releases_storage(self):
        gc.collect()
        tracemalloc.start()
        try:
            terminal = TerminalScreen(columns=80, rows=24, history=5000)
            for number in range(6000):
                line = f"{number:08d} " + "reproducible terminal memory workload " * 2
                terminal.feed(line[:79].encode("ascii") + b"\r\n")
            gc.collect()
            retained = tracemalloc.get_traced_memory()[0]
            self.assertEqual(len(terminal.history), 5000)
            # A generous budget independent of Python object layout: a common
            # 80-column row should not need a large cell-pointer/dict payload.
            self.assertLess(retained, 5000 * 512 + 150_000)
            terminal.clear_history()
            gc.collect()
            self.assertLess(tracemalloc.get_traced_memory()[0], retained // 3)
        finally:
            tracemalloc.stop()

    def test_styled_unicode_history_stays_compact_and_clears(self):
        gc.collect()
        tracemalloc.start()
        try:
            terminal = TerminalScreen(columns=80, rows=24, history=5000)
            for number in range(6000):
                line = (f"\x1b[1m{number:08d}\x1b[0m \x1b[4m"
                        + "界面 cafe\u0301 λ 🙂 " * 4 + "\x1b[0m\r\n")
                terminal.feed(line.encode("utf-8"))
            gc.collect()
            retained = tracemalloc.get_traced_memory()[0]
            self.assertEqual(len(terminal.history), 5000)
            # Keep generous room for Python builds, while catching a return to
            # a cell-pointer tuple for every dense styled/Unicode line.
            self.assertLess(retained, 5000 * 512 + 150_000)
            terminal.clear_history()
            gc.collect()
            self.assertLess(tracemalloc.get_traced_memory()[0], retained // 3)
        finally:
            tracemalloc.stop()

    def test_unterminated_control_strings_do_not_retain_payload(self):
        terminal = TerminalScreen(columns=80, rows=24, history=10)
        terminal.feed(b"\x1b]52;c;")
        for _ in range(128):
            terminal.feed(b"x" * 8192)
        self.assertEqual(len(terminal._sequence), 0)
        self.assertEqual(len(terminal.history), 0)
        self.assertEqual(terminal.screen.buffer, {})
        terminal.feed(b"\x07visible")
        self.assertEqual(terminal.screen.display[0].rstrip(), "visible")

    def test_oversized_csi_is_discarded_until_its_final_byte(self):
        terminal = TerminalScreen(columns=80, rows=24, history=10)
        terminal.feed(b"\x1b[")
        for _ in range(128):
            terminal.feed(b"9" * 8192)
        self.assertLessEqual(len(terminal._sequence), terminal._MAX_CSI)
        terminal.feed(b"mvisible")
        self.assertEqual(terminal.screen.display[0].rstrip(), "visible")
        self.assertFalse(terminal.screen.buffer[0][0].bold)


if __name__ == "__main__":
    unittest.main()
