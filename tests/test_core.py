"""Visible style and geometry regressions for the monochrome VT screen.

Author: JJ Posti <techtimejourney.net> 2026
"""

import unittest

from terminal_core import TerminalScreen, character_width


class ScreenStyleTests(unittest.TestCase):
    def screen_for(self, parameters):
        terminal = TerminalScreen(columns=8, rows=2, history=0)
        terminal.feed(b"\x1b[" + parameters.encode("ascii") + b"mX")
        self.assertEqual(terminal.screen.display[0], "X       ")
        self.assertEqual((terminal.screen.cursor.x, terminal.screen.cursor.y), (1, 0))
        return terminal

    def assert_styles(self, cell, **enabled):
        for name in ("bold", "italics", "underscore", "strikethrough", "reverse", "blink"):
            self.assertEqual(getattr(cell, name), enabled.get(name, False), name)

    def test_color_components_do_not_enable_styles(self):
        for selector in (38, 48, 58):
            for operands in ("5;1", "5;4", "5;7", "2;1;4;7", "2;3;5;9"):
                with self.subTest(selector=selector, operands=operands):
                    screen = self.screen_for(f"{selector};{operands}").screen
                    self.assert_styles(screen.buffer[0][0])

    def test_styles_after_color_groups_are_applied(self):
        for parameters, flags in (
            ("38;2;1;4;7;3", {"italics": True}),
            ("48;5;1;4", {"underscore": True}),
            ("58;5;7;5", {"blink": True}),
            ("1;48:2::0:4:7;38:5:1;58:2::3:5:9;3", {"bold": True, "italics": True}),
        ):
            with self.subTest(parameters=parameters):
                screen = self.screen_for(parameters).screen
                self.assert_styles(screen.buffer[0][0], **flags)

    def test_reset_order_survives_ignored_colors(self):
        terminal = self.screen_for("1;3;4;9;7;5")
        self.assert_styles(terminal.screen.buffer[0][0], bold=True, italics=True,
                           underscore=True, strikethrough=True, reverse=True, blink=True)
        terminal.feed(b"\x1b[1;0;38;2;1;4;7;3mY\x1b[0;58;5;4;7mZ")
        self.assert_styles(terminal.screen.buffer[0][1], italics=True)
        self.assert_styles(terminal.screen.buffer[0][2], reverse=True)

    def test_incomplete_color_groups_do_not_leak_component_styles(self):
        for parameters in ("38;2;1;4", "48;5", "58;2;7;9", "38:2::1:4", "48:5:"):
            with self.subTest(parameters=parameters):
                screen = self.screen_for(parameters).screen
                self.assert_styles(screen.buffer[0][0])

    def test_split_color_sequences_preserve_wide_and_combining_text(self):
        terminal = TerminalScreen(columns=8, rows=2, history=0)
        data = "\x1b[4;38;2;1;5;7m界e\u0301\x1b[58:5:1mX".encode("utf-8")
        for value in data:
            terminal.feed(bytes((value,)))
        row = terminal.screen.buffer[0]
        self.assertEqual([row[index].data for index in range(4)], ["界", "", "é", "X"])
        self.assertEqual(terminal.screen.cursor.x, 4)
        for cell in row.values():
            self.assert_styles(cell, underscore=True)

    def test_erasure_preserves_reverse_but_removes_decoration(self):
        terminal = self.screen_for("1;3;4;9;7;5;48;2;1;4;7")
        terminal.feed(b"\r\x1b[2K")
        self.assertEqual(terminal.screen.display[0], " " * 8)
        for column in range(8):
            self.assert_styles(terminal.screen.buffer[0][column], reverse=True)


class ScreenResizeTests(unittest.TestCase):
    def test_shrinking_keeps_the_prompt_and_archives_displaced_output(self):
        terminal = TerminalScreen(columns=16, rows=5, history=10)
        terminal.feed(b"one\r\ntwo\r\nthree\r\nfour\r\n$ prompt")
        terminal.resize(16, 3)
        self.assertEqual([line.rstrip() for line in terminal.screen.display],
                         ["three", "four", "$ prompt"])
        self.assertEqual((terminal.screen.cursor.x, terminal.screen.cursor.y), (8, 2))
        self.assertEqual(["".join(row.get(x, terminal.screen.default_char).data
                                  for x in range(16)).rstrip()
                          for row in terminal.history], ["one", "two"])
        terminal.feed(b"!")
        self.assertEqual(terminal.screen.display[2].rstrip(), "$ prompt!")

    def test_shrinking_unused_bottom_rows_does_not_scroll(self):
        terminal = TerminalScreen(columns=16, rows=6, history=10)
        terminal.feed(b"$ prompt")
        terminal.resize(16, 2)
        self.assertEqual(terminal.screen.display[0].rstrip(), "$ prompt")
        self.assertEqual(terminal.screen.cursor.y, 0)
        self.assertEqual(len(terminal.history), 0)

    def test_resize_obeys_history_limit_and_does_not_mix_alternate_output(self):
        terminal = TerminalScreen(columns=8, rows=5, history=1)
        terminal.feed(b"one\r\ntwo\r\nthree\r\nfour\r\nprompt")
        terminal.resize(8, 2)
        self.assertEqual(len(terminal.history), 1)
        self.assertEqual(terminal.history_dropped, 2)
        self.assertEqual(terminal.screen.display[-1].rstrip(), "prompt")
        terminal.resize(8, 5)
        terminal.feed(b"\x1b[?1049hA\r\nB\r\nC\r\nD\r\nE")
        terminal.resize(8, 2)
        self.assertEqual([line.rstrip() for line in terminal.screen.display], ["D", "E"])
        terminal.feed(b"\x1b[?1049l")
        self.assertEqual(len(terminal.history), 1)
        self.assertEqual(terminal.screen.display[-1].rstrip(), "prompt")

    def test_width_shrink_repairs_clipped_wide_characters(self):
        terminal = TerminalScreen(columns=8, rows=2, history=10)
        terminal.feed("abcd界".encode("utf-8"))
        terminal.resize(5, 2)
        self.assertEqual(terminal.screen.display[0], "abcd ")
        self.assertEqual(terminal.screen.cursor.x, 4)


class HistoryTests(unittest.TestCase):
    def archive(self, data, columns=80):
        terminal = TerminalScreen(columns=columns, rows=1, history=4)
        terminal.feed(data)
        expected = dict(terminal.screen.buffer.get(0, {}))
        terminal.feed(b"\r\n")
        return terminal, expected, terminal.history[-1]

    def test_history_preserves_mapping_gaps_and_character_styles(self):
        cases = (
            b"plain text with spaces",
            b"\x1b[1mshort styled",
            "\x1b[4m界 e\u0301\x1b[0m z".encode("utf-8"),
            b"\x1b[75GX",
            b"",
        )
        for data in cases:
            with self.subTest(data=data):
                terminal, expected, row = self.archive(data)
                self.assertEqual(dict(row), expected)
                self.assertEqual(len(row), len(expected))
                for column in range(-1, 81):
                    sentinel = object()
                    self.assertEqual(row.get(column, sentinel), expected.get(column, sentinel))
                terminal.feed(b"replacement output\r\n")
                self.assertEqual(dict(row), expected)

    def test_far_right_sparse_cells_keep_their_column_numbers(self):
        _, expected, row = self.archive(b"\x1b[300Gx", columns=320)
        self.assertEqual(list(row), [299])
        self.assertEqual(dict(row), expected)

    def test_dense_unicode_history_preserves_all_style_combinations(self):
        codes = (1, 3, 4, 9, 7, 5)
        for flags in range(64):
            with self.subTest(flags=flags):
                sequence = ";".join(str(code) for bit, code in enumerate(codes)
                                    if flags & (1 << bit)) or "0"
                data = (f"\x1b[{sequence}m" + "A界é🙂 " * 8).encode("utf-8")
                terminal, expected, row = self.archive(data)
                self.assertEqual(dict(row), expected)
                self.assertEqual(len(row), len(expected))
                self.assertIn("", [cell.data for cell in row.values()])
                # Changing global reverse video cannot mutate an archived row.
                terminal.feed(b"\x1b[?5hnew output\r\n\x1b[?5l")
                self.assertEqual(dict(row), expected)

    def test_dense_mixed_styles_keep_gaps_and_styled_blank_cells_distinct(self):
        for data in (
            ("\x1b[1mheader\x1b[0m\x1b[17Gnormal "
             "\x1b[4m界🙂 underline    \x1b[0m tail").encode("utf-8"),
            b"\x1b[7m\x1b[2K",
            b"\x1b[1m" + b"style " * 10,
        ):
            with self.subTest(data=data):
                _, expected, row = self.archive(data)
                self.assertEqual(dict(row), expected)
                sentinel = object()
                for column in range(-1, 81):
                    self.assertEqual(row.get(column, sentinel), expected.get(column, sentinel))

    def test_short_sparse_and_uncomposed_cluster_history_remains_exact(self):
        for data in (
            "\x1b[1m界é".encode("utf-8"),
            "\x1b[75G🙂".encode("utf-8"),
            ("\x1b[4m" + "a\u0338 b\u0301 " * 10).encode("utf-8"),
        ):
            with self.subTest(data=data):
                _, expected, row = self.archive(data)
                self.assertEqual(dict(row), expected)

    def test_history_with_more_than_255_unique_unicode_glyphs_remains_exact(self):
        characters = [chr(code) for code in range(0x100, 0x800)
                      if character_width(chr(code)) == 1][:300]
        self.assertEqual(len(characters), 300)
        _, expected, row = self.archive(
            ("\x1b[4m" + "".join(characters)).encode("utf-8"), columns=320,
        )
        self.assertEqual(dict(row), expected)
        self.assertEqual(len(row), 300)

    def test_history_limit_zero_and_clear(self):
        terminal = TerminalScreen(columns=20, rows=1, history=3)
        for i in range(8):
            terminal.feed(f"line {i}\r\n".encode("ascii"))
        self.assertEqual(len(terminal.history), 3)
        self.assertEqual(terminal.history_dropped, 5)
        terminal.clear_history()
        self.assertEqual(len(terminal.history), 0)
        self.assertEqual(terminal.history_dropped, 8)
        terminal = TerminalScreen(columns=20, rows=1, history=0)
        terminal.feed(b"never retained\r\n" * 100)
        self.assertEqual(len(terminal.history), 0)


if __name__ == "__main__":
    unittest.main()
