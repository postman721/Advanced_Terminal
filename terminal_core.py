"""Terminal screen, VT parser and asynchronous PTY transport.

Author: JJ Posti <techtimejourney.net> 2026

The three layers below have separate jobs: _Screen edits cells, TerminalScreen
interprets bytes, and PtyProcess exchanges bytes with the shell through Qt.
"""

from __future__ import annotations

import sys

# The direct PTY bootstrap and its imports never write Python cache files.
sys.dont_write_bytecode = True

import os
import signal

if os.name == "posix":
    import fcntl
    import termios


def _pty_child(error_fd: int, shell: str) -> None:
    """Acquire a controlling TTY in a fresh interpreter, then exec the shell."""
    try:
        os.set_inheritable(error_fd, False)
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)
        os.tcsetpgrp(0, os.getpgrp())
        for name in ("SIGINT", "SIGQUIT", "SIGTERM", "SIGHUP", "SIGPIPE",
                     "SIGCHLD", "SIGTSTP", "SIGTTIN", "SIGTTOU"):
            signum = getattr(signal, name, None)
            if signum is not None:
                signal.signal(signum, signal.SIG_DFL)
        os.execvpe(shell, [shell, "-i"], os.environ)
    except BaseException as exc:
        message = f"Could not start shell {shell!r}: {exc}\n".encode("utf-8", "replace")[:8192]
        try:
            os.write(error_fd, message)
        except OSError:
            pass
        os._exit(127)


# The child must never import Qt or run Python callbacks after a fork of the GUI.
if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "--pty-child":
        raise SystemExit("Run advanced_terminal.py to open the terminal.")
    _pty_child(int(sys.argv[2]), sys.argv[3])

import codecs
import errno
import re
import shutil
import struct
import subprocess
import time
import unicodedata
from bisect import bisect_right
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from PyQt6.QtCore import QObject, QSocketNotifier, QTimer, pyqtSignal


# Cell-width data is derived independently from the Unicode 18.0.0 UCD:
# https://www.unicode.org/Public/18.0.0/ucd/ — EastAsianWidth.txt,
# extracted/DerivedGeneralCategory.txt, DerivedCoreProperties.txt, PropList.txt,
# and HangulSyllableType.txt. Unicode License V3 and notice are in LICENSE.
# This terminal treats marks as zero width, ambiguous characters as narrow,
# and W/F plus regional indicators as wide. Format/default-ignorable and
# Hangul V/T ranges are zero, except visible prepends, soft hyphen and U+115F.
# Each boundary starts a changed class; bisect_right selects its value below.
# Classes 0/1/2 mean ignored/narrow/wide; class 3 is an attaching zero-width mark.
UNICODE_VERSION = "18.0.0"
_COMBINING_MARK = 3
# Decode once: a single text literal reduces source-compilation memory.
_WIDTH_BOUNDARIES = tuple(int(point, 16) for point in """
0300 0370 0483 048A 0591 05BE 05BF 05C0 05C1 05C3 05C4 05C6
05C7 05CA 0610 061B 061C 061D 064B 0660 0670 0671 06D6 06DD
06DF 06E5 06E7 06E9 06EA 06EE 0711 0712 0730 074B 07A6 07B1
07EB 07F4 07FD 07FE 0816 081A 081B 0824 0825 0828 0829 082E
0859 085C 0897 08A0 08CA 08E2 08E3 0904 093A 093D 093E 0950
0951 0958 0962 0964 0981 0984 09BC 09BD 09BE 09C5 09C7 09C9
09CB 09CE 09D7 09D8 09E2 09E4 09FE 09FF 0A01 0A04 0A3C 0A3D
0A3E 0A43 0A47 0A49 0A4B 0A4E 0A51 0A52 0A70 0A72 0A75 0A76
0A81 0A84 0ABC 0ABD 0ABE 0AC6 0AC7 0ACA 0ACB 0ACE 0AE2 0AE4
0AFA 0B00 0B01 0B04 0B3C 0B3D 0B3E 0B45 0B47 0B49 0B4B 0B4E
0B53 0B58 0B62 0B64 0B82 0B83 0BBE 0BC3 0BC6 0BC9 0BCA 0BCE
0BD7 0BD8 0C00 0C05 0C3C 0C3D 0C3E 0C45 0C46 0C49 0C4A 0C4E
0C55 0C57 0C62 0C64 0C81 0C84 0CBC 0CBD 0CBE 0CC5 0CC6 0CC9
0CCA 0CCE 0CD5 0CD7 0CE2 0CE4 0CF3 0CF4 0D00 0D04 0D3B 0D3D
0D3E 0D45 0D46 0D49 0D4A 0D4E 0D57 0D58 0D62 0D64 0D81 0D84
0DCA 0DCB 0DCF 0DD5 0DD6 0DD7 0DD8 0DE0 0DF2 0DF4 0E31 0E32
0E34 0E3B 0E47 0E4F 0EB1 0EB2 0EB4 0EBD 0EC8 0ECF 0F18 0F1A
0F35 0F36 0F37 0F38 0F39 0F3A 0F3E 0F40 0F71 0F85 0F86 0F88
0F8D 0F98 0F99 0FBD 0FC6 0FC7 102B 103F 1056 105A 105E 1061
1062 1065 1067 106E 1071 1075 1082 108E 108F 1090 109A 109E
1100 1160 1200 135D 1360 1712 1716 1732 1735 1752 1754 1772
1774 17B4 17D4 17DD 17DE 180B 180E 180F 1810 1885 1887 18A9
18AA 1920 192C 1930 193C 1A17 1A1C 1A55 1A5F 1A60 1A7D 1A7F
1A80 1AB0 1AF1 1B00 1B05 1B34 1B45 1B6B 1B74 1B80 1B83 1BA1
1BAE 1BE6 1BF4 1C24 1C38 1CD0 1CD3 1CD4 1CE9 1CED 1CEE 1CF4
1CF5 1CF7 1CFA 1DC0 1E00 200B 2010 2028 202F 2060 2070 20D0
20F1 231A 231C 2329 232B 23E9 23ED 23F0 23F1 23F3 23F4 25FD
25FF 2614 2616 2630 2638 2648 2654 267F 2680 268A 2690 2693
2694 26A1 26A2 26AA 26AC 26BD 26BF 26C4 26C6 26CE 26CF 26D4
26D5 26EA 26EB 26F2 26F4 26F5 26F6 26FA 26FB 26FD 26FE 2705
2706 270A 270C 2728 2729 274C 274D 274E 274F 2753 2756 2757
2758 2795 2798 27B0 27B1 27BF 27C0 2B1B 2B1D 2B50 2B51 2B55
2B56 2CEF 2CF2 2D7F 2D80 2DE0 2E00 2E80 2E9A 2E9B 2EF4 2F00
2FD6 2FF0 302A 3030 303F 3041 3097 3099 309B 3100 3105 3130
3131 3164 3165 318F 3190 31E6 31EF 321F 3220 3248 3250 A48D
A490 A4C7 A66F A673 A674 A67E A69E A6A0 A6F0 A6F2 A802 A803
A806 A807 A80B A80C A823 A828 A82C A82D A880 A882 A8B4 A8C6
A8E0 A8F2 A8FF A900 A926 A92E A947 A954 A960 A97D A980 A984
A9B3 A9C1 A9E5 A9E6 AA29 AA37 AA43 AA44 AA4C AA4E AA7B AA7E
AAB0 AAB1 AAB2 AAB5 AAB7 AAB9 AABE AAC0 AAC1 AAC2 AAEB AAF0
AAF5 AAF7 ABE3 ABEB ABEC ABEE AC00 D7A4 D7B0 D800 F900 FB00
FB1E FB1F FE00 FE10 FE1A FE20 FE30 FE53 FE54 FE67 FE68 FE6C
FEFF FF00 FF01 FF61 FFA0 FFA1 FFE0 FFE7 FFF0 FFFC 101FD 101FE
102E0 102E1 10376 1037B 10A01 10A04 10A05 10A07 10A0C 10A10 10A38 10A3B
10A3F 10A40 10AE5 10AE7 10D24 10D28 10D69 10D6E 10EAB 10EAD 10ECB 10ED0
10EF0 10F00 10F46 10F51 10F82 10F86 11000 11003 11038 11047 11070 11071
11073 11075 1107F 11083 110B0 110BB 110C2 110C3 11100 11103 11127 11135
11145 11147 11173 11174 11180 11183 111B3 111C1 111C9 111CD 111CE 111D0
1122C 11238 1123E 1123F 11241 11242 112DF 112EB 11300 11304 1133B 1133D
1133E 11345 11347 11349 1134B 1134E 11357 11358 11362 11364 11366 1136D
11370 11375 113B8 113C1 113C2 113C3 113C5 113C6 113C7 113CB 113CC 113D1
113D2 113D3 113E1 113E3 11435 11447 1145E 1145F 114B0 114C4 115AF 115B6
115B8 115C1 115DC 115DE 11630 11641 116AB 116B8 1171D 1172C 1182C 1183B
11930 11936 11937 11939 1193B 1193F 11940 11941 11942 11944 119D1 119D8
119DA 119E1 119E4 119E5 11A01 11A0B 11A33 11A3A 11A3B 11A3F 11A47 11A48
11A51 11A5C 11A8A 11A9A 11B60 11B68 11C2F 11C37 11C38 11C40 11C92 11CA8
11CA9 11CB7 11D31 11D37 11D3A 11D3B 11D3C 11D3E 11D3F 11D46 11D47 11D48
11D8A 11D8F 11D90 11D92 11D93 11D98 11DF0 11DF1 11EF3 11EF7 11F00 11F02
11F03 11F04 11F34 11F3B 11F3E 11F43 11F5A 11F5B 13430 13440 13441 13447
13456 1611E 16130 16AF0 16AF5 16B30 16B37 16F4F 16F50 16F51 16F88 16F8F
16F93 16FE0 16FE4 16FE5 16FF0 16FF2 16FF7 17000 18CDB 18CFF 18D21 18D80
18DF3 18E00 19192 191A0 191D3 1AFF0 1AFF4 1AFF5 1AFFC 1AFFD 1AFFF 1B000
1B129 1B132 1B133 1B150 1B153 1B155 1B156 1B164 1B169 1B170 1B2FC 1BC9D
1BC9F 1BCA0 1BCA4 1CF00 1CF2E 1CF30 1CF47 1D127 1D129 1D165 1D16A 1D16D
1D173 1D17B 1D183 1D185 1D18C 1D1AA 1D1AE 1D242 1D245 1D250 1D253 1D25B
1D25D 1D25F 1D260 1D280 1D282 1D300 1D357 1D360 1D377 1DA00 1DA37 1DA3B
1DA6D 1DA75 1DA76 1DA84 1DA85 1DA9B 1DAA0 1DAA1 1DAB0 1E000 1E007 1E008
1E019 1E01B 1E022 1E023 1E025 1E026 1E02B 1E08F 1E090 1E130 1E137 1E2AE
1E2AF 1E2EC 1E2F0 1E4EC 1E4F0 1E5EE 1E5F0 1E6E3 1E6E4 1E6E6 1E6E7 1E6EE
1E6F0 1E6F5 1E6F6 1E8D0 1E8D7 1E944 1E94B 1F004 1F005 1F0CF 1F0D0 1F18E
1F18F 1F191 1F19B 1F1AE 1F1AF 1F1E6 1F203 1F210 1F23C 1F240 1F249 1F250
1F252 1F260 1F266 1F300 1F321 1F32D 1F336 1F337 1F37D 1F37E 1F394 1F3A0
1F3CB 1F3CF 1F3D4 1F3E0 1F3F1 1F3F4 1F3F5 1F3F8 1F43F 1F440 1F441 1F442
1F4FD 1F4FF 1F53E 1F54B 1F54F 1F550 1F568 1F57A 1F57B 1F595 1F597 1F5A4
1F5A5 1F5FB 1F650 1F680 1F6C6 1F6CC 1F6CD 1F6D0 1F6D3 1F6D5 1F6DA 1F6DC
1F6E0 1F6EB 1F6ED 1F6F4 1F6FD 1F7DA 1F7DB 1F7E0 1F7EC 1F7F0 1F7F1 1F90C
1F93B 1F93C 1F946 1F947 1FA00 1FA70 1FA7D 1FA80 1FAC7 1FAC8 1FAC9 1FACC
1FADE 1FADF 1FAEC 1FAEF 1FAFB 20000 2FFFE 30000 3FFFE E0000 E0100 E01F0
E1000
""".split())
_WIDTH_KINDS = (
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x00\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x02\x00\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x00\x03\x01\x03\x01"
    b"\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01"
    b"\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x00\x01\x00\x01\x00\x01"
    b"\x03\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01"
    b"\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01"
    b"\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01"
    b"\x02\x01\x03\x01\x03\x01\x03\x01\x02\x01\x02\x01\x02\x01\x02\x03\x02\x01\x02\x01\x03\x02\x01\x02"
    b"\x01\x02\x00\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x02\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x02\x01\x00\x01\x02\x01\x03\x01\x03\x02\x01\x03\x02\x01\x02\x01\x02"
    b"\x01\x00\x01\x02\x01\x00\x01\x02\x01\x00\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03"
    b"\x01\x03\x01\x03\x01\x03\x01\x03\x01\x00\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01"
    b"\x03\x01\x02\x03\x01\x03\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01"
    b"\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x03\x01\x00\x01\x03\x01\x03\x01\x03\x01\x03\x01"
    b"\x03\x00\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x02\x01\x02\x01\x03\x01"
    b"\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01"
    b"\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x03\x01\x02\x01\x02\x01"
    b"\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01"
    b"\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01"
    b"\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01"
    b"\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x02\x01\x00\x03"
    b"\x00\x01"
)

@lru_cache(maxsize=512)
def _character_kind(character: str) -> int:
    """Classify one code point without retaining unbounded terminal output."""
    codepoint = ord(character)
    if 0x20 <= codepoint < 0x7F:
        return 1
    if codepoint < 0x20 or 0x7F <= codepoint < 0xA0:
        return 0 if codepoint == 0 else -1
    return _WIDTH_KINDS[bisect_right(_WIDTH_BOUNDARIES, codepoint)]


def character_width(character: str) -> int:
    """Return -1 for a control, or 0, 1, or 2 terminal cells for one character."""
    kind = _character_kind(character)
    return 0 if kind == _COMBINING_MARK else kind


class Cell(NamedTuple):
    """Monochrome glyph/style state; an empty string marks a wide glyph's tail."""

    data: str = " "
    bold: bool = False
    italics: bool = False
    underscore: bool = False
    strikethrough: bool = False
    reverse: bool = False
    blink: bool = False


DEFAULT_CELL = Cell()
# Erasure retains reverse video, but removes every other style.
_ERASE_CELLS = (DEFAULT_CELL, Cell(reverse=True))
# Ordinary shell output needs no style-key hashing for every ASCII character.
_DEFAULT_ASCII = {chr(code): Cell(data=chr(code)) for code in range(33, 127)}
# History stores these six flags as a byte, reconstructing immutable cells only
# when a row is read. The 64 style templates are shared by every session.
_HISTORY_STYLES = tuple(
    DEFAULT_CELL if flags == 0 else Cell(
        bold=bool(flags & 1), italics=bool(flags & 2),
        underscore=bool(flags & 4), strikethrough=bool(flags & 8),
        reverse=bool(flags & 16), blink=bool(flags & 32),
    ) for flags in range(64)
)


@dataclass(slots=True)
class Cursor:
    x: int = 0
    y: int = 0
    attrs: Cell = DEFAULT_CELL
    hidden: bool = False
    wrap_pending: bool = False


class _SavedCursor(NamedTuple):
    x: int
    y: int
    attrs: Cell
    wrap_pending: bool
    origin_mode: bool
    autowrap: bool
    g0_charset: str
    g1_charset: str
    charset: int


@dataclass(frozen=True, slots=True, eq=False)
class _HistoryRow(Mapping[int, Cell]):
    """Compact read-only scrollback; None distinguishes gaps from blank cells."""

    _cells: tuple[Cell | None, ...]
    _count: int

    def __getitem__(self, column: int) -> Cell:
        cell = self.get(column)
        if cell is None:
            raise KeyError(column)
        return cell

    def get(self, column: int, default=None):
        if isinstance(column, int) and 0 <= column < len(self._cells):
            cell = self._cells[column]
            return default if cell is None else cell
        return default

    def __iter__(self):
        return (column for column, cell in enumerate(self._cells) if cell is not None)

    def __len__(self) -> int:
        return self._count


@dataclass(frozen=True, slots=True, eq=False)
class _HistoryTextRow(Mapping[int, Cell]):
    """Plain ASCII history uses one byte per column instead of cell pointers.

    Spaces represent missing default cells. Reading returns the same immutable
    ASCII cells used by the live screen, without expanding an archived row.
    """

    _text: str
    _count: int

    def __getitem__(self, column: int) -> Cell:
        cell = self.get(column)
        if cell is None:
            raise KeyError(column)
        return cell

    def get(self, column: int, default=None):
        if isinstance(column, int) and 0 <= column < len(self._text):
            return _DEFAULT_ASCII.get(self._text[column], default)
        return default

    def __iter__(self):
        return (column for column, character in enumerate(self._text)
                if character != " ")

    def __len__(self) -> int:
        return self._count


@dataclass(frozen=True, slots=True, eq=False)
class _HistoryGlyphRow(Mapping[int, Cell]):
    """Dense styled/Unicode history without a Python cell pointer per column.

    NUL marks a missing cell, SOH a wide-glyph tail; neither can be a displayed
    control character. One style ID covers uniform rows, otherwise one byte is
    stored per column. Repeated Unicode glyph/style pairs can use byte indices
    into a small row-local alphabet, avoiding a four-byte string entry for each
    ASCII column alongside an emoji. Multi-codepoint clusters retain tuples.
    """

    _text: str
    _styles: int | bytes
    _count: int
    _indices: bytes | None = None

    def __getitem__(self, column: int) -> Cell:
        cell = self.get(column)
        if cell is None:
            raise KeyError(column)
        return cell

    def get(self, column: int, default=None):
        indices = self._indices
        length = len(self._text) if indices is None else len(indices)
        if not isinstance(column, int) or not 0 <= column < length:
            return default
        if indices is not None:
            column = indices[column]
        data = self._text[column]
        if data == "\x00":
            return default
        if data == "\x01":
            data = ""
        styles = self._styles
        flags = styles if isinstance(styles, int) else styles[column]
        if not flags:
            cell = _DEFAULT_ASCII.get(data)
            if cell is not None:
                return cell
        return _glyph_cell(data, _HISTORY_STYLES[flags])

    def __iter__(self):
        if self._indices is not None:
            return (column for column, index in enumerate(self._indices) if index)
        return (column for column, character in enumerate(self._text)
                if character != "\x00")

    def __len__(self) -> int:
        return self._count


_EMPTY_HISTORY_ROW = _HistoryRow((), 0)
_HISTORY_TUPLE_OVERHEAD = sys.getsizeof(_EMPTY_HISTORY_ROW) + sys.getsizeof(())
_POINTER_BYTES = struct.calcsize("P")


def _pack_history(row: dict[int, Cell], span: int, count: int) -> _HistoryGlyphRow | None:
    """Choose packed storage only when its measured container size is smaller."""
    text = []
    styles = bytearray(span)
    uniform = True
    first_style = None
    for column in range(span):
        cell = row.get(column)
        if cell is None:
            text.append("\x00")
            continue
        data = cell.data
        if len(data) > 1 or data in ("\x00", "\x01"):
            return None
        text.append(data or "\x01")
        flags = (cell.bold | (cell.italics << 1) | (cell.underscore << 2)
                 | (cell.strikethrough << 3) | (cell.reverse << 4) | (cell.blink << 5))
        styles[column] = flags
        if first_style is None:
            first_style = flags
        elif flags != first_style:
            uniform = False
    packed = _HistoryGlyphRow("".join(text), first_style if uniform else bytes(styles), count)
    size = (sys.getsizeof(packed) + sys.getsizeof(packed._text)
            + (0 if uniform else sys.getsizeof(packed._styles)))
    if not packed._text.isascii():
        alphabet = {None: 0}
        glyphs = ["\x00"]
        glyph_styles = bytearray((0,))
        indices = bytearray(span)
        # Column order makes equal rows share an encoding even if terminal
        # edits inserted their live dictionary entries in a different order.
        for column in range(span):
            cell = row.get(column)
            if cell is None:
                continue
            index = alphabet.get(cell)
            if index is None:
                index = len(alphabet)
                if index == 256:
                    break
                alphabet[cell] = index
                glyphs.append(cell.data or "\x01")
                glyph_styles.append(styles[column])
            indices[column] = index
        else:
            candidate = _HistoryGlyphRow(
                "".join(glyphs), first_style if uniform else bytes(glyph_styles),
                count, bytes(indices),
            )
            candidate_size = (sys.getsizeof(candidate) + sys.getsizeof(candidate._text)
                              + sys.getsizeof(candidate._indices)
                              + (0 if uniform else sys.getsizeof(candidate._styles)))
            if candidate_size < size:
                packed, size = candidate, candidate_size
    if size < _HISTORY_TUPLE_OVERHEAD + span * _POINTER_BYTES:
        return packed
    return None


@lru_cache(maxsize=8192)
def _glyph_cell(text: str, attrs: Cell) -> Cell:
    """Share common immutable glyphs without keeping arbitrary output forever."""
    return attrs if text == attrs.data else attrs._replace(data=text)


_DEC_GRAPHICS = str.maketrans(dict(zip(
    "_`abcdefghijklmnopqrstuvwxyz{|}~",
    " ◆▒␉␌␍␊°±␤␋┘┐┌└┼⎺⎻─⎼⎽├┤┴┬│≤≥π≠£·",
)))
_UK_CHARSET = str.maketrans({"#": "£"})
# These Unicode 18 intervals are uniformly wide, including reserved CJK
# positions but excluding plane-end noncharacters. Whole runs bypass width
# lookups without adding per-character range checks to ordinary mixed text.
_WIDE_RUN_RANGES = (
    r"\u3250-\ua48c\uac00-\ud7a3"
    r"\U00020000-\U0002fffd\U00030000-\U0003fffd"
)
_TEXT_RUNS = re.compile(
    rf"([ -~]+)|([{_WIDE_RUN_RANGES}]+)|([^ -~{_WIDE_RUN_RANGES}]+)"
)


class _Screen:
    """Sparse VT geometry, independent of byte parsing and PTY I/O.

    Missing rows/cells mean default blanks. A wide glyph occupies a head cell
    followed by an empty-string tail; edits must never leave either half alone.
    ``dirty`` records model damage; the viewport also tracks presentation changes.
    History owns rows removed by scroll.
    """

    default_char = DEFAULT_CELL
    _MAX_COMBINING = 32

    def __init__(self, columns: int, rows: int, history: int = 0):
        self.columns = max(1, int(columns))
        self.lines = max(1, int(rows))
        self.buffer: dict[int, dict[int, Cell]] = {}
        self.history = deque(maxlen=max(0, int(history)))
        self.history_dropped = 0
        self.dirty: set[int] = set()
        self.reset()

    def reset(self) -> None:
        self.buffer.clear()
        self.history_dropped += len(self.history)
        self.history.clear()
        self.cursor = Cursor()
        self.margins = None
        self.tabstops = set(range(8, self.columns, 8))
        self.origin_mode = False
        self.autowrap = True
        self.insert_mode = self.newline_mode = self.reverse_video = False
        self.g0_charset, self.g1_charset, self.charset = "B", "0", 0
        self._last_graphic = ""
        self._last_graphic_position = None
        self.dirty = set(range(self.lines))
        self._saved_cursor = self.capture_cursor()

    def _region(self) -> tuple[int, int]:
        return self.margins or (0, self.lines - 1)

    def _move(self, x: int, y: int) -> None:
        self.dirty.update((self.cursor.y, y))
        self.cursor.x, self.cursor.y = x, y
        self._cancel_wrap()

    def _cancel_wrap(self) -> None:
        self.cursor.wrap_pending = False
        self._last_graphic_position = None

    @staticmethod
    def _put(row: dict[int, Cell], column: int, cell: Cell) -> None:
        if cell == DEFAULT_CELL:
            row.pop(column, None)
        else:
            row[column] = cell

    def _clear_wide_edges(self, row: dict[int, Cell], start: int,
                          stop: int, blank: Cell) -> None:
        """Clear halves outside a replacement span before overwriting the span."""
        if start and row.get(start, DEFAULT_CELL).data == "":
            self._put(row, start - 1, blank)
        if stop < self.columns and row.get(stop, DEFAULT_CELL).data == "":
            self._put(row, stop, blank)

    def _repair_wide(self, row: dict[int, Cell], blank: Cell) -> None:
        """Structural edits can clip or split a pair at either boundary."""
        for column, cell in list(row.items()):
            if cell.data == "":
                previous = row.get(column - 1, DEFAULT_CELL).data
                if not previous or character_width(previous[0]) != 2:
                    self._put(row, column, blank)
            elif character_width(cell.data[0]) == 2:
                if (column + 1 >= self.columns
                        or row.get(column + 1, DEFAULT_CELL).data != ""):
                    self._put(row, column, blank)

    def _erase_range(self, y: int, start: int, stop: int) -> None:
        if start >= stop:
            return
        blank = _ERASE_CELLS[self.cursor.attrs.reverse]
        if start == 0 and stop == self.columns and blank == DEFAULT_CELL:
            self.buffer.pop(y, None)
            self.dirty.add(y)
            return
        row = self.buffer.get(y)
        if row is None:
            if blank == DEFAULT_CELL:
                self.dirty.add(y)
                return
            row = self.buffer[y] = {}
        self._clear_wide_edges(row, start, stop, blank)
        if blank == DEFAULT_CELL:
            for column in range(start, stop):
                row.pop(column, None)
        else:
            row.update(dict.fromkeys(range(start, stop), blank))
        if not row:
            self.buffer.pop(y, None)
        self.dirty.add(y)

    def _remember(self, row: dict[int, Cell]) -> None:
        history = self.history
        if len(history) == history.maxlen:
            self.history_dropped += 1
            if not history.maxlen:
                return
        archived: Mapping[int, Cell] = row
        count = len(row)
        if not count:
            archived = _EMPTY_HISTORY_ROW
        else:
            span = max(row) + 1
            previous = history[-1] if history else None
            if (span <= count * 8
                    and all(_DEFAULT_ASCII.get(cell.data) == cell
                            for cell in row.values())):
                text = "".join(row.get(column, DEFAULT_CELL).data
                               for column in range(span))
                if isinstance(previous, _HistoryTextRow) and previous._text == text:
                    archived = previous
                else:
                    archived = _HistoryTextRow(text, count)
            elif span <= count * 3:
                packed = _pack_history(row, span, count) if span >= 16 else None
                if packed is not None:
                    if (isinstance(previous, _HistoryGlyphRow)
                            and previous._text == packed._text
                            and previous._styles == packed._styles
                            and previous._indices == packed._indices):
                        archived = previous
                    else:
                        archived = packed
                else:
                    cells = tuple(map(row.get, range(span)))
                    if isinstance(previous, _HistoryRow) and previous._cells == cells:
                        archived = previous
                    else:
                        archived = _HistoryRow(cells, count)
        history.append(archived)

    def _scroll(self, top: int, bottom: int, count: int,
                upward: bool, record_history: bool = False) -> None:
        """Shift one inclusive region, retaining history only when requested."""
        count = min(max(1, count), bottom - top + 1)
        if upward and record_history:
            for y in range(top, top + count):
                self._remember(self.buffer.get(y, {}))
        # Rebuild the row index, not the cells: the same operation handles both
        # directions without overwriting rows that have yet to move.
        shift = -count if upward else count
        self.buffer = {
            (y + shift if top <= y <= bottom else y): row
            for y, row in self.buffer.items()
            if not top <= y <= bottom or (row and top <= y + shift <= bottom)
        }
        blank = _ERASE_CELLS[self.cursor.attrs.reverse]
        if blank != DEFAULT_CELL:
            first = bottom - count + 1 if upward else top
            for y in range(first, first + count):
                self.buffer[y] = dict.fromkeys(range(self.columns), blank)
        self.dirty.update(range(top, bottom + 1))

    def carriage_return(self) -> None:
        self._move(0, self.cursor.y)

    def index(self) -> None:
        _, bottom = self._region()
        if self.cursor.y == bottom:
            self.scroll_up()
        else:
            self._move(self.cursor.x, min(self.lines - 1, self.cursor.y + 1))

    def linefeed(self) -> None:
        self.index()
        if self.newline_mode:
            self.carriage_return()

    def reverse_index(self) -> None:
        top, _ = self._region()
        if self.cursor.y == top:
            self.scroll_down()
        else:
            self._move(self.cursor.x, max(0, self.cursor.y - 1))

    def cursor_up(self, count: int = 1) -> None:
        top, _ = self._region()
        limit = top if self.cursor.y >= top else 0
        self._move(self.cursor.x, max(limit, self.cursor.y - max(1, count)))

    def cursor_down(self, count: int = 1) -> None:
        _, bottom = self._region()
        limit = bottom if self.cursor.y <= bottom else self.lines - 1
        self._move(self.cursor.x, min(limit, self.cursor.y + max(1, count)))

    def cursor_forward(self, count: int = 1) -> None:
        self._move(min(self.columns - 1, self.cursor.x + max(1, count)),
                   self.cursor.y)

    def cursor_back(self, count: int = 1) -> None:
        self._move(max(0, self.cursor.x - max(1, count)), self.cursor.y)

    def cursor_position(self, line: int = 1, column: int = 1) -> None:
        top, bottom = self._region() if self.origin_mode else (0, self.lines - 1)
        x = min(self.columns - 1, max(1, column) - 1)
        y = min(bottom, top + max(1, line) - 1)
        self._move(x, y)

    def cursor_to_line(self, line: int = 1) -> None:
        self.cursor_position(line, self.cursor.x + 1)

    def cursor_to_column(self, column: int = 1) -> None:
        self._move(min(self.columns - 1, max(1, column) - 1), self.cursor.y)

    def tab(self, count: int = 1) -> None:
        stops = sorted(stop for stop in self.tabstops if stop > self.cursor.x)
        count = max(1, count)
        self._move(stops[count - 1] if count <= len(stops) else self.columns - 1,
                   self.cursor.y)

    def back_tab(self, count: int = 1) -> None:
        stops = sorted((stop for stop in self.tabstops if stop < self.cursor.x),
                       reverse=True)
        count = max(1, count)
        self._move(stops[count - 1] if count <= len(stops) else 0, self.cursor.y)

    def set_tab_stop(self) -> None:
        self.tabstops.add(self.cursor.x)

    def clear_tab_stop(self, how: int = 0) -> None:
        if how == 0:
            self.tabstops.discard(self.cursor.x)
        elif how == 3:
            self.tabstops.clear()

    def set_margins(self, top: int | None = None,
                    bottom: int | None = None) -> None:
        top = 1 if not top else top
        bottom = self.lines if not bottom else bottom
        if not 1 <= top < bottom <= self.lines:
            # A one-row screen still accepts the default full-screen region.
            if self.lines != 1 or (top, bottom) != (1, 1):
                return
        self.margins = None if (top, bottom) == (1, self.lines) else (top - 1, bottom - 1)
        self.cursor_position()

    def scroll_up(self, count: int = 1) -> None:
        top, bottom = self._region()
        self._scroll(top, bottom, count, True, (top, bottom) == (0, self.lines - 1))
        self._cancel_wrap()

    def scroll_down(self, count: int = 1) -> None:
        top, bottom = self._region()
        self._scroll(top, bottom, count, False)
        self._cancel_wrap()

    def insert_lines(self, count: int = 1) -> None:
        top, bottom = self._region()
        if top <= self.cursor.y <= bottom:
            self._scroll(self.cursor.y, bottom, count, False)
        self._cancel_wrap()

    def delete_lines(self, count: int = 1) -> None:
        top, bottom = self._region()
        if top <= self.cursor.y <= bottom:
            self._scroll(self.cursor.y, bottom, count, True)
        self._cancel_wrap()

    def erase_in_display(self, how: int = 0) -> None:
        if how == 0:
            self._erase_range(self.cursor.y, self.cursor.x, self.columns)
            rows = range(self.cursor.y + 1, self.lines)
        elif how == 1:
            rows = range(self.cursor.y)
            self._erase_range(self.cursor.y, 0, self.cursor.x + 1)
        elif how == 2:
            rows = range(self.lines)
        else:
            return
        for y in rows:
            self._erase_range(y, 0, self.columns)
        self._cancel_wrap()

    def erase_in_line(self, how: int = 0) -> None:
        if how == 0:
            start, stop = self.cursor.x, self.columns
        elif how == 1:
            start, stop = 0, self.cursor.x + 1
        elif how == 2:
            start, stop = 0, self.columns
        else:
            return
        self._erase_range(self.cursor.y, start, stop)
        self._cancel_wrap()

    def erase_characters(self, count: int = 1) -> None:
        self._erase_range(self.cursor.y, self.cursor.x,
                          min(self.columns, self.cursor.x + max(1, count)))
        self._cancel_wrap()

    def _edit_characters(self, count: int, insert: bool) -> None:
        x, y = self.cursor.x, self.cursor.y
        count = min(max(1, count), self.columns - x)
        old = self.buffer.get(y, {})
        row = {column: cell for column, cell in old.items() if column < x}
        if insert:
            row.update((column + count, cell) for column, cell in old.items()
                       if x <= column < self.columns - count)
            start, stop = x, x + count
        else:
            row.update((column - count, cell) for column, cell in old.items()
                       if column >= x + count)
            start, stop = self.columns - count, self.columns
        blank = _ERASE_CELLS[self.cursor.attrs.reverse]
        if blank != DEFAULT_CELL:
            row.update(dict.fromkeys(range(start, stop), blank))
        self._repair_wide(row, blank)
        if row:
            self.buffer[y] = row
        else:
            self.buffer.pop(y, None)
        self.dirty.add(y)
        self._cancel_wrap()

    def insert_characters(self, count: int = 1) -> None:
        self._edit_characters(count, True)

    def delete_characters(self, count: int = 1) -> None:
        self._edit_characters(count, False)

    def _wrap(self) -> None:
        # VT wrapping is deferred: filling the last column does not move to the
        # next line until another printable character arrives.
        if self.cursor.wrap_pending:
            self.cursor.wrap_pending = False
            if self.autowrap:
                self.carriage_return()
                self.index()

    def _advance(self, width: int) -> None:
        end = self.cursor.x + width
        self.cursor.x = min(end, self.columns - 1)
        self.cursor.wrap_pending = end >= self.columns and self.autowrap

    def _draw_ascii(self, text: str) -> None:
        """Write a printable ASCII run a row at a time, sharing cached cells."""
        offset = 0
        attrs = self.cursor.attrs
        default_style = attrs == DEFAULT_CELL
        blank = _ERASE_CELLS[attrs.reverse]
        while offset < len(text):
            self._wrap()
            x, y = self.cursor.x, self.cursor.y
            count = min(len(text) - offset, self.columns - x)
            if self.insert_mode:
                self.insert_characters(count)
            row = self.buffer.setdefault(y, {})
            self._clear_wide_edges(row, x, x + count, blank)
            if default_style:
                for column, character in enumerate(text[offset:offset + count], x):
                    if character == " ":
                        row.pop(column, None)
                    else:
                        row[column] = _DEFAULT_ASCII[character]
            else:
                for column, character in enumerate(text[offset:offset + count], x):
                    row[column] = _glyph_cell(character, attrs)
            if not row:
                self.buffer.pop(y, None)
            self.dirty.add(y)
            self._last_graphic = text[offset + count - 1]
            self._last_graphic_position = (x + count - 1, y)
            self._advance(count)
            offset += count
            if not self.autowrap and offset < len(text):
                # With wrapping disabled, subsequent ASCII replaces the last cell.
                offset = len(text) - 1

    def _combine(self, character: str) -> None:
        if self._last_graphic_position is not None:
            x, y = self._last_graphic_position
        else:
            x = self.cursor.x if self.cursor.wrap_pending else self.cursor.x - 1
            y = self.cursor.y
        if x < 0:
            if not y:
                return
            x, y = self.columns - 1, y - 1
        row = self.buffer.setdefault(y, {})
        cell = row.get(x, DEFAULT_CELL)
        if cell.data == "":
            x -= 1
            cell = row.get(x, DEFAULT_CELL)
        if x < 0 or not cell.data or len(cell.data) >= self._MAX_COMBINING:
            return
        text = unicodedata.normalize("NFC", cell.data + character)[:self._MAX_COMBINING]
        row[x] = _glyph_cell(text, cell)
        self._last_graphic = text
        self._last_graphic_position = (x, y)
        self.dirty.add(y)

    def _draw_character(self, character: str, width: int) -> None:
        self._wrap()
        if width == 2 and self.cursor.x == self.columns - 1:
            if self.autowrap and self.columns > 1:
                self._erase_range(self.cursor.y, self.cursor.x, self.columns)
                self.carriage_return()
                self.index()
            else:
                # A one-cell grid, or disabled wrapping, cannot hold a wide pair.
                character, width = "\ufffd", 1
        if self.insert_mode:
            self.insert_characters(width)
        x, y = self.cursor.x, self.cursor.y
        row = self.buffer.setdefault(y, {})
        attrs = self.cursor.attrs
        self._clear_wide_edges(row, x, x + width, _ERASE_CELLS[attrs.reverse])
        self._put(row, x, _glyph_cell(character, attrs))
        if width == 2:
            row[x + 1] = _glyph_cell("", attrs)
        if not row:
            self.buffer.pop(y, None)
        self.dirty.add(y)
        self._last_graphic = character
        self._last_graphic_position = (x, y)
        self._advance(width)

    def draw(self, text: str) -> None:
        charset = self.g1_charset if self.charset else self.g0_charset
        if charset == "0":
            text = text.translate(_DEC_GRAPHICS)
        elif charset == "A":
            text = text.translate(_UK_CHARSET)
        if text.isascii() and text.isprintable():
            self._draw_ascii(text)
            return
        # A Unicode glyph should not force the surrounding ASCII log text
        # through the per-character geometry path.
        for match in _TEXT_RUNS.finditer(text):
            run = match[0]
            if match.lastindex == 1:
                self._draw_ascii(run)
            elif match.lastindex == 2:
                for character in run:
                    self._draw_character(character, 2)
            else:
                for character in run:
                    kind = _character_kind(character)
                    if kind == _COMBINING_MARK:
                        self._combine(character)
                    elif kind > 0:
                        self._draw_character(character, kind)

    def repeat(self, count: int = 1) -> None:
        """REP uses the last translated graphic under the current rendition."""
        text = self._last_graphic
        if not text:
            return
        # Terminfo uses REP for runs within a row. Bound the repetition count
        # by the column count so compressed output cannot monopolize the GUI.
        count = min(max(1, count), self.columns)
        if len(text) == 1 and text.isascii():
            self._draw_ascii(text * count)
            return
        width = character_width(text[0])
        # Reuse ordinary glyph insertion for Unicode, including composed marks,
        # wide tails, insert mode and edge wrapping. Keep the ASCII fast path.
        for _ in range(count):
            self._draw_character(text, width)

    def capture_cursor(self) -> _SavedCursor:
        return _SavedCursor(self.cursor.x, self.cursor.y, self.cursor.attrs,
                            self.cursor.wrap_pending, self.origin_mode,
                            self.autowrap, self.g0_charset, self.g1_charset,
                            self.charset)

    def restore_snapshot(self, snapshot: _SavedCursor) -> None:
        self.origin_mode, self.autowrap = snapshot.origin_mode, snapshot.autowrap
        self.g0_charset, self.g1_charset = snapshot.g0_charset, snapshot.g1_charset
        self.charset = snapshot.charset
        top, bottom = self._region() if self.origin_mode else (0, self.lines - 1)
        x = min(self.columns - 1, snapshot.x)
        y = min(bottom, max(top, snapshot.y))
        self._move(x, y)
        self.cursor.attrs = snapshot.attrs
        self.cursor.wrap_pending = (snapshot.wrap_pending and self.autowrap
                                    and snapshot.x == self.columns - 1)

    def save_cursor(self) -> None:
        self._saved_cursor = self.capture_cursor()

    def restore_cursor(self) -> None:
        self.restore_snapshot(self._saved_cursor)

    def resize(self, columns: int, rows: int) -> None:
        columns, rows = max(1, int(columns)), max(1, int(rows))
        if (columns, rows) == (self.columns, self.lines):
            return
        previous_columns = self.columns
        # A smaller window must keep the active prompt, not discard it and put
        # the cursor on unrelated earlier output. Remove unused bottom rows
        # first; archive only the top rows needed to keep the cursor visible.
        removed = max(0, self.cursor.y - rows + 1)
        if removed:
            for y in range(removed):
                self._remember(self.buffer.get(y, {}))
            self.buffer = {y - removed: row for y, row in self.buffer.items()
                           if y >= removed}
            self.cursor.y -= removed
            self._saved_cursor = self._saved_cursor._replace(
                y=max(0, self._saved_cursor.y - removed))
        self.columns, self.lines = columns, rows
        for y, old in list(self.buffer.items()):
            if y >= rows:
                del self.buffer[y]
            elif columns < previous_columns:
                row = {column: cell for column, cell in old.items() if column < columns}
                self._repair_wide(row, DEFAULT_CELL)
                if row:
                    self.buffer[y] = row
                else:
                    self.buffer.pop(y, None)
        self.margins = None
        self.tabstops.intersection_update(range(columns))
        if columns > previous_columns:
            self.tabstops.update(stop for stop in range(8, columns, 8)
                                 if stop >= previous_columns)
        self.cursor.x = min(self.cursor.x, columns - 1)
        self.cursor.y = min(self.cursor.y, rows - 1)
        self._cancel_wrap()
        self.dirty = set(range(rows))

    def alignment_display(self) -> None:
        cell = _glyph_cell("E", DEFAULT_CELL)
        self.buffer = {y: dict.fromkeys(range(self.columns), cell)
                       for y in range(self.lines)}
        self.dirty.update(range(self.lines))
        self._cancel_wrap()

    @property
    def display(self) -> list[str]:
        return ["".join(self.buffer.get(y, {}).get(x, DEFAULT_CELL).data
                        for x in range(self.columns))
                for y in range(self.lines)]

class TerminalScreen:
    """Small UTF-8 VT engine with primary/alternate buffers and bounded parsing.

    Control bytes are recognized before decoding text, so UTF-8 encoded C1
    characters cannot accidentally become terminal commands. Unsupported control
    strings are consumed without retaining their payload. Resizing clips cells;
    it does not reflow earlier output.
    """

    _MAX_CSI = 256
    _TEXT_CONTROL = re.compile(rb"[\x00-\x1f\x7f]")
    _STRING_CONTROL = re.compile(rb"[\x07\x18\x1a\x1b]")
    _COMPLETE_CSI = re.compile(rb"\[([\x30-\x3f]*[\x20-\x2f]*)([\x40-\x7e])")
    _INPUT_MODES = frozenset((1, 1000, 1002, 1003, 1004, 1006, 2004))
    # SGR pairs share one update path; color payloads are consumed but not stored.
    _STYLE_FLAGS = {
        1: ("bold", True), 22: ("bold", False),
        3: ("italics", True), 23: ("italics", False),
        4: ("underscore", True), 21: ("underscore", True), 24: ("underscore", False),
        5: ("blink", True), 6: ("blink", True), 25: ("blink", False),
        7: ("reverse", True), 27: ("reverse", False),
        9: ("strikethrough", True), 29: ("strikethrough", False),
    }

    def __init__(self, columns: int = 80, rows: int = 24, history: int = 10000,
                 write_callback: Callable[[bytes], None] | None = None,
                 bell_callback: Callable[[], None] | None = None) -> None:
        self._validate_size(columns, rows)
        if not isinstance(history, int) or history < 0:
            raise ValueError("history must be a nonnegative integer")
        self._write_callback = write_callback
        self._bell_callback = bell_callback
        self._main = _Screen(columns, rows, history)
        self._alternate = _Screen(columns, rows)
        self._active = self._main
        self._private_modes = {25}
        self._saved_1049 = None
        self.application_keypad = False
        self.history_generation = 0
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._state = "ground"
        self._sequence = bytearray()
        self._osc_string = False

    @staticmethod
    def _validate_size(columns: int, rows: int) -> None:
        if (not isinstance(columns, int) or not isinstance(rows, int)
                or columns < 1 or rows < 1):
            raise ValueError("terminal columns and rows must be positive integers")

    @property
    def screen(self) -> _Screen:
        return self._active

    @property
    def history(self) -> Sequence[Mapping[int, Cell]]:
        return () if self.alternate_active else self._main.history

    @property
    def history_dropped(self) -> int:
        return self._main.history_dropped

    @property
    def alternate_active(self) -> bool:
        return self._active is self._alternate

    @property
    def application_cursor(self) -> bool:
        return 1 in self._private_modes

    @property
    def bracketed_paste(self) -> bool:
        return 2004 in self._private_modes

    @property
    def mouse_tracking(self) -> int:
        return next((mode for mode in (1003, 1002, 1000)
                     if mode in self._private_modes), 0)

    @property
    def sgr_mouse(self) -> bool:
        return 1006 in self._private_modes

    @property
    def focus_reporting(self) -> bool:
        return 1004 in self._private_modes

    def feed(self, data: bytes) -> None:
        """Consume arbitrary PTY chunks, preserving incomplete UTF-8 and escapes."""
        offset = 0
        while offset < len(data):
            if self._state == "ground":
                match = self._TEXT_CONTROL.search(data, offset)
                end = match.start() if match else len(data)
                if end > offset:
                    self.screen.draw(self._decoder.decode(data[offset:end]))
                    offset = end
                if match is None:
                    break
                # An ASCII control cannot continue an unfinished UTF-8 character.
                if self._decoder.getstate()[0]:
                    self.screen.draw(self._decoder.decode(b"", final=True))
                    self._decoder.reset()
            elif self._state == "string":
                # Fixed tab labels need no OSC payload; skip all control strings
                # directly to a terminator/cancel byte without buffering them.
                match = self._STRING_CONTROL.search(data, offset)
                if match is None:
                    break
                offset = match.start()
            value = data[offset]
            offset += 1
            if self._state == "ground":
                if value == 27:
                    # Common complete sequences avoid a Python call per byte.
                    # Split, overlong, or embedded-control sequences retain the
                    # state-machine path, including its cancellation behavior.
                    complete = self._COMPLETE_CSI.match(
                        data, offset, offset + self._MAX_CSI + 2)
                    if complete is not None:
                        offset = complete.end()
                        self._dispatch_csi(complete[1].decode("ascii"), chr(complete[2][0]))
                    else:
                        self._state = "escape"
                        self._sequence.clear()
                else:
                    self._control(value)
            elif self._state in ("escape", "escape_discard"):
                self._consume_escape(value)
            elif self._state in ("csi", "csi_discard"):
                self._consume_csi(value)
            else:
                self._consume_string(value)

    def _control(self, value: int) -> None:
        screen = self.screen
        if value == 7:
            if self._bell_callback:
                self._bell_callback()
        elif value == 8:
            screen.cursor_back()
        elif value == 9:
            screen.tab()
        elif value in (10, 11, 12):
            screen.linefeed()
        elif value == 13:
            screen.carriage_return()
        elif value in (14, 15):
            screen.charset = 1 if value == 14 else 0

    def _sequence_control(self, value: int) -> bool:
        """Execute embedded C0 controls without treating them as parameters."""
        if value == 27:
            self._state = "escape"
            self._sequence.clear()
        elif value in (24, 26):
            self._state = "ground"
            self._sequence.clear()
        elif value < 32:
            self._control(value)
        elif value != 127:
            return False
        return True

    def _consume_escape(self, value: int) -> None:
        if self._sequence_control(value):
            return
        if 0x20 <= value <= 0x2f:
            if len(self._sequence) < self._MAX_CSI and self._state == "escape":
                self._sequence.append(value)
            else:
                self._state = "escape_discard"
            return
        intermediates = bytes(self._sequence)
        discard = self._state == "escape_discard"
        self._state = "ground"
        self._sequence.clear()
        if discard or not 0x30 <= value <= 0x7e:
            return
        screen = self.screen
        if intermediates:
            if intermediates in (b"(", b")") and value in (ord("A"), ord("B"), ord("0")):
                if intermediates == b"(":
                    screen.g0_charset = chr(value)
                else:
                    screen.g1_charset = chr(value)
            elif intermediates == b"#" and value == ord("8"):
                screen.alignment_display()
            return
        match chr(value):
            case "[":
                self._state = "csi"
            case "]" | "P" | "X" | "^" | "_":
                self._state = "string"
                self._osc_string = value == ord("]")
            case "7":
                screen.save_cursor()
            case "8":
                screen.restore_cursor()
            case "D":
                screen.index()
            case "E":
                screen.carriage_return()
                screen.index()
            case "H":
                screen.set_tab_stop()
            case "M":
                screen.reverse_index()
            case "c":
                self.reset()
            case "=" | ">":
                self.application_keypad = value == ord("=")
            case "Z":
                self._write(b"\x1b[?6c")

    def _consume_csi(self, value: int) -> None:
        if self._sequence_control(value):
            return
        if 0x40 <= value <= 0x7e:
            sequence = bytes(self._sequence)
            discard = self._state == "csi_discard"
            self._state = "ground"
            self._sequence.clear()
            if not discard:
                self._dispatch_csi(sequence.decode("ascii"), chr(value))
        elif (0x20 <= value <= 0x3f and self._state == "csi"
              and len(self._sequence) < self._MAX_CSI):
            self._sequence.append(value)
        else:
            self._state = "csi_discard"
            self._sequence.clear()

    def _consume_string(self, value: int) -> None:
        # OSC accepts BEL as well as ST; other strings accept ST or cancellation.
        if (value in (24, 26) or (value == 7 and self._osc_string)
                or (self._state == "string_escape" and value == ord("\\"))):
            self._state = "ground"
            self._osc_string = False
        else:
            # A stray ESC does not expose an unsupported string's payload.
            self._state = "string_escape" if value == 27 else "string"

    @staticmethod
    def _number(value: str, default: int = 0) -> int:
        # CSI length is bounded; cap numeric work passed to geometry methods too.
        return min(int(value), 65535) if value else default

    def _dispatch_csi(self, parameters: str, final: str) -> None:
        if parameters == "!" and final == "p":
            self._soft_reset()
            return
        prefix = parameters[:1] if parameters[:1] in ("?", ">", "<", "=") else ""
        if prefix:
            parameters = parameters[1:]
        if final == "m" and not prefix:
            if all(char in "0123456789;:" for char in parameters):
                self._select_graphics(parameters)
            return
        if any(char not in "0123456789;" for char in parameters):
            return  # Unsupported intermediates and malformed parameter groups.
        values = [self._number(value) for value in parameters.split(";")]
        first = values[0]
        if final in ("h", "l") and prefix in ("", "?"):
            self._set_modes(values, final == "h", prefix == "?")
            return
        if final == "c" and first == 0:
            if prefix == "":
                self._write(b"\x1b[?6c")
            elif prefix == ">":
                self._write(b"\x1b[>0;0;0c")
            return
        if final == "n" and prefix in ("", "?"):
            self._report_status(first, prefix)
            return
        if prefix:
            return
        screen = self.screen
        count = first or 1
        match final:
            case "A": screen.cursor_up(count)
            case "B" | "e": screen.cursor_down(count)
            case "C" | "a": screen.cursor_forward(count)
            case "D": screen.cursor_back(count)
            case "b": screen.repeat(count)
            case "E":
                screen.cursor_down(count)
                screen.carriage_return()
            case "F":
                screen.cursor_up(count)
                screen.carriage_return()
            case "G" | "`": screen.cursor_to_column(count)
            case "d": screen.cursor_to_line(count)
            case "H" | "f": screen.cursor_position(count, (values[1] or 1) if len(values) > 1 else 1)
            case "I": screen.tab(count)
            case "Z": screen.back_tab(count)
            case "g": screen.clear_tab_stop(first)
            case "@": screen.insert_characters(count)
            case "P": screen.delete_characters(count)
            case "X": screen.erase_characters(count)
            case "L": screen.insert_lines(count)
            case "M": screen.delete_lines(count)
            case "S": screen.scroll_up(count)
            case "T": screen.scroll_down(count)
            case "J":
                if first == 3:
                    self.clear_history()
                else:
                    screen.erase_in_display(first)
            case "K": screen.erase_in_line(first)
            case "r": screen.set_margins(first or None, (values[1] or None) if len(values) > 1 else None)
            case "s": screen.save_cursor()
            case "u": screen.restore_cursor()

    def _report_status(self, mode: int, prefix: str) -> None:
        if mode == 5 and not prefix:
            self._write(b"\x1b[0n")
        elif mode == 6:
            screen = self.screen
            row = screen.cursor.y + 1
            if screen.origin_mode and screen.margins:
                row -= screen.margins[0]
            self._write(f"\x1b[{prefix}{row};{screen.cursor.x + 1}R".encode("ascii"))

    def _select_graphics(self, parameters: str) -> None:
        cursor = self.screen.cursor
        if not parameters or parameters == "0":
            cursor.attrs = DEFAULT_CELL
        else:
            attrs = DEFAULT_CELL if parameters.startswith("0;") else cursor.attrs
            cursor.attrs = self._rendition(attrs, parameters)

    @classmethod
    @lru_cache(maxsize=256)
    def _rendition(cls, attrs: Cell, parameters: str) -> Cell:
        """Apply one cached style update, ignoring complete color parameter groups."""
        groups = parameters.split(";")
        changes = {}
        index = 0
        while index < len(groups):
            group = groups[index]
            code = cls._number(group.split(":", 1)[0])
            if code in (38, 48, 58):
                # Consume indexed/RGB operands even in monochrome: values such
                # as 1, 4 or 7 must not accidentally enable visible styles.
                if ":" not in group and index + 1 < len(groups) and ":" not in groups[index + 1]:
                    kind = cls._number(groups[index + 1], -1)
                    index += 3 if kind == 5 else 5 if kind == 2 else 2
                else:
                    index += 1
                continue
            index += 1
            if ":" in group:
                if group.startswith("4:") and group[2:] in ("0", "1", "2", "3", "4", "5"):
                    changes["underscore"] = group[2:] != "0"
                continue
            if code == 0:
                attrs = DEFAULT_CELL
                changes.clear()
            elif code in cls._STYLE_FLAGS:
                name, enabled = cls._STYLE_FLAGS[code]
                changes[name] = enabled
        return attrs._replace(**changes) if changes else attrs

    def _set_modes(self, values: list[int], enabled: bool, private: bool) -> None:
        for mode in values:
            screen = self.screen
            if not private:
                if mode == 4:
                    screen.insert_mode = enabled
                elif mode == 20:
                    screen.newline_mode = enabled
            elif mode in (47, 1047, 1049):
                self._switch_buffer(enabled, mode)
            elif mode == 1048:
                screen.save_cursor() if enabled else screen.restore_cursor()
            elif mode == 6:
                screen.origin_mode = enabled
                screen.cursor_position()
            elif mode == 7:
                screen.autowrap = enabled
                if not enabled:
                    screen.cursor.wrap_pending = False
            elif mode in (5, 25) or mode in self._INPUT_MODES:
                if enabled:
                    if mode in (1000, 1002, 1003):
                        self._private_modes.difference_update((1000, 1002, 1003))
                    self._private_modes.add(mode)
                else:
                    self._private_modes.discard(mode)
                if mode in (5, 25):
                    for buffer in (self._main, self._alternate):
                        self._apply_terminal_state(buffer)
                        buffer.dirty.update(range(buffer.lines))

    def _apply_terminal_state(self, screen: _Screen) -> None:
        screen.cursor.hidden = 25 not in self._private_modes
        screen.reverse_video = 5 in self._private_modes

    def _switch_buffer(self, enabled: bool, mode: int) -> None:
        was_alternate = self.alternate_active
        if enabled:
            if mode == 1049 and self._saved_1049 is None:
                self._saved_1049 = self._main.capture_cursor()
                self._alternate.reset()
                self._apply_terminal_state(self._alternate)
                if was_alternate:
                    # Entering 1049 from 47 still replaces the selected content.
                    self.history_generation += 1
            self._active = self._alternate
        else:
            self._active = self._main
            if was_alternate and mode in (1047, 1049):
                self._alternate.reset()
                self._apply_terminal_state(self._alternate)
            if self._saved_1049 is not None:
                self._main.restore_snapshot(self._saved_1049)
                self._saved_1049 = None
        if was_alternate != enabled:
            self.screen.dirty.update(range(self.screen.lines))
            self.history_generation += 1

    def _write(self, data: bytes) -> None:
        if self._write_callback:
            self._write_callback(data)

    def _soft_reset(self) -> None:
        """Reset drawing and input modes without erasing text or moving the cursor."""
        self.application_keypad = False
        self._private_modes.discard(1)
        self._private_modes.add(25)
        for buffer in (self._main, self._alternate):
            buffer.cursor.hidden = False
        screen = self.screen
        screen.origin_mode = screen.insert_mode = screen.newline_mode = False
        screen.autowrap = True
        screen.margins = None
        screen.g0_charset, screen.g1_charset, screen.charset = "B", "0", 0
        screen.cursor.attrs = DEFAULT_CELL
        screen.cursor.wrap_pending = False
        screen._saved_cursor = screen.capture_cursor()._replace(x=0, y=0)

    def resize(self, columns: int, rows: int) -> None:
        self._validate_size(columns, rows)
        self._main.resize(columns, rows)
        self._alternate.resize(columns, rows)

    def clear_history(self) -> None:
        self._main.history_dropped += len(self._main.history)
        self._main.history.clear()
        self.history_generation += 1

    def reset(self) -> None:
        self._main.reset()
        self._alternate.reset()
        self._active = self._main
        self._private_modes = {25}
        self._saved_1049 = None
        self.application_keypad = False
        self.history_generation += 1
        self._decoder.reset()
        self._state = "ground"
        self._sequence.clear()
        self._osc_string = False

class PtyProcess(QObject):
    """One persistent interactive shell connected to a real controlling TTY.

    Call from the Qt thread; retain it until asynchronous ``finished`` delivery.
    """

    data_received = pyqtSignal(bytes)
    finished = pyqtSignal(int)
    error = pyqtSignal(str)

    # Parsing and painting share the GUI thread. Small batches also bound the
    # screen parser's work when a producer writes continuously (e.g. `yes`).
    _IO_BUDGET = 16 * 1024
    _MAX_PENDING_INPUT = 8 * 1024 * 1024
    # Seconds from the beginning of asynchronous session shutdown.
    _TERMINATE_AFTER = 0.25
    _KILL_AFTER = 0.75
    _DRAIN_DEADLINE = 1.0

    def __init__(self, shell: str | None = None, cwd: str | None = None,
                 env: Mapping[str, str] | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._shell = shell
        self._cwd = os.fspath(cwd) if cwd is not None else os.getcwd()
        self._env_overrides = dict(env or {})
        self._process: subprocess.Popen[bytes] | None = None
        self._master_fd: int | None = None
        self._error_fd: int | None = None
        self._exit_fd: int | None = None
        self._read_notifier: QSocketNotifier | None = None
        self._write_notifier: QSocketNotifier | None = None
        self._error_notifier: QSocketNotifier | None = None
        self._exit_notifier: QSocketNotifier | None = None
        self._pending_input = bytearray()
        self._startup_error = bytearray()
        self._started = False
        self._startup_failed = False
        self._closing = False
        self._finished = False
        self._exit_code: int | None = None
        self._shutdown_started: float | None = None
        self._shutdown_stage = 0
        self._observed_groups: set[int] = set()
        self._rows = 24
        self._columns = 80
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(30)
        self._poll_timer.timeout.connect(self._poll)

    @property
    def pid(self) -> int | None:
        return self._process.pid if self._process is not None else None

    @property
    def is_running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    @property
    def is_finished(self) -> bool:
        """Whether shell reaping, output draining and session cleanup completed."""
        return self._finished

    def working_directory(self) -> str | None:
        """Return the shell's actual cwd on Linux, otherwise its initial cwd."""
        if self.pid is not None and sys.platform.startswith("linux"):
            try:
                return os.readlink(f"/proc/{self.pid}/cwd")
            except OSError:
                pass
        return self._cwd

    def start(self, rows: int = 24, columns: int = 80) -> bool:
        """Start interactive Bash (or the explicitly selected shell)."""
        if self._started or self._finished:
            self.error.emit("This terminal session has already been started or closed.")
            return False
        self._started = True
        slave_fd: int | None = None
        error_write: int | None = None
        try:
            if os.name != "posix":
                raise RuntimeError("The PTY backend requires a POSIX system (Linux or macOS).")
            self._rows, self._columns = self._validate_size(rows, columns)
            shell = self._resolve_shell()
            environment = os.environ.copy()
            environment.update(self._env_overrides)
            environment.update(
                TERM="xterm-256color",
                COLORTERM="truecolor",
                TERM_PROGRAM="Advanced_Terminal",
                SHELL=shell,
            )
            # Old size hints override TIOCGWINSZ in some programs.
            environment.pop("LINES", None)
            environment.pop("COLUMNS", None)
            self._master_fd, slave_fd = os.openpty()
            fcntl.ioctl(slave_fd, termios.TIOCSWINSZ,
                        struct.pack("HHHH", self._rows, self._columns, 0, 0))
            os.set_blocking(self._master_fd, False)
            self._error_fd, error_write = os.pipe()
            os.set_blocking(self._error_fd, False)
            helper = str(Path(__file__).resolve())
            self._process = subprocess.Popen(
                [sys.executable, "-B", helper, "--pty-child", str(error_write), shell],
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                cwd=self._cwd,
                env=environment,
                close_fds=True,
                pass_fds=(error_write,),
                start_new_session=True,
            )
            self._read_notifier = QSocketNotifier(
                self._master_fd, QSocketNotifier.Type.Read, self
            )
            self._read_notifier.activated.connect(self._read_ready)
            self._write_notifier = QSocketNotifier(
                self._master_fd, QSocketNotifier.Type.Write, self
            )
            self._write_notifier.setEnabled(False)
            self._write_notifier.activated.connect(self._write_ready)
            self._error_notifier = QSocketNotifier(
                self._error_fd, QSocketNotifier.Type.Read, self
            )
            self._error_notifier.activated.connect(self._read_startup_error)
            self._poll_timer.start()
            self._watch_exit()
            return True
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            if self._process is None:
                self._exit_code = 127
            else:
                self._startup_failed = True
            # A connected error handler may close this session synchronously.
            self.error.emit(f"Unable to start terminal: {exc}")
            if self._process is None:
                self._finish()
            elif not self._finished:
                # Notifier setup can fail after Popen. Reap the child before finishing.
                self._poll_timer.start()
                self.close()
            return False
        finally:
            for descriptor in (slave_fd, error_write):
                if descriptor is not None:
                    try:
                        os.close(descriptor)
                    except OSError:
                        pass

    def _watch_exit(self) -> None:
        """Use pollable process exit on Linux, retaining the timer as fallback."""
        if self._finished:
            self._poll_timer.stop()
            return
        try:
            self._exit_fd = os.pidfd_open(self._process.pid, 0)
            if self._finished:
                self._close_io("exit")
                return
            self._exit_notifier = QSocketNotifier(
                self._exit_fd, QSocketNotifier.Type.Read, self
            )
            self._exit_notifier.activated.connect(self._exit_ready)
        except (AttributeError, OSError, ValueError, TypeError, RuntimeError):
            self._close_io("exit")
        else:
            if self._shutdown_started is None and not self._closing:
                self._poll_timer.stop()

    def _exit_ready(self, *_: object) -> None:
        # A pidfd stays readable after exit; disable it before handling cleanup.
        self._close_io("exit")
        if not self._finished:
            self._poll_timer.start()
            self._poll()

    def _resolve_shell(self) -> str:
        selected = self._shell or "bash"
        if not isinstance(selected, str) or not selected or "\x00" in selected:
            raise ValueError("The shell must be an executable path or command name.")
        selected = os.path.expanduser(selected)
        if os.path.dirname(selected):
            resolved = os.path.abspath(selected)
        else:
            resolved = shutil.which(selected)
        if not resolved or not os.path.isfile(resolved) or not os.access(resolved, os.X_OK):
            raise FileNotFoundError(f"Shell executable not found: {selected}")
        return resolved

    @staticmethod
    def _validate_size(rows: int, columns: int) -> tuple[int, int]:
        if not isinstance(rows, int) or not isinstance(columns, int):
            raise TypeError("Terminal dimensions must be integers.")
        if not 1 <= rows <= 65535 or not 1 <= columns <= 65535:
            raise ValueError("Terminal dimensions must be between 1 and 65535.")
        return rows, columns

    def resize(self, rows: int, columns: int) -> None:
        rows, columns = self._validate_size(rows, columns)
        if (rows, columns) == (self._rows, self._columns):
            return
        self._rows, self._columns = rows, columns
        if self._master_fd is None:
            return
        try:
            # The kernel sends SIGWINCH to the current foreground process group.
            fcntl.ioctl(self._master_fd, termios.TIOCSWINSZ,
                        struct.pack("HHHH", rows, columns, 0, 0))
        except OSError as exc:
            if exc.errno not in (errno.EBADF, errno.EIO, errno.ENOTTY):
                self.error.emit(f"Unable to resize terminal: {exc}")

    def write(self, data: bytes) -> bool:
        """Queue input without blocking; report backpressure instead of dropping it."""
        if self._closing or self._finished or self._master_fd is None:
            return False
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("PTY input must be bytes.")
        if len(self._pending_input) + len(data) > self._MAX_PENDING_INPUT:
            self.error.emit("Terminal input queue is full; this input was not sent.")
            return False
        self._pending_input.extend(data)
        self._write_ready()
        return True

    def _write_ready(self, *_: object) -> None:
        if self._master_fd is None:
            return
        remaining = self._IO_BUDGET
        while self._pending_input and remaining > 0:
            try:
                # Release the view before consuming queued bytes.
                with memoryview(self._pending_input)[:remaining] as chunk:
                    count = os.write(self._master_fd, chunk)
            except BlockingIOError:
                break
            except InterruptedError:
                continue
            except OSError as exc:
                if exc.errno not in (errno.EIO, errno.EBADF):
                    self.error.emit(f"Unable to write to terminal: {exc}")
                self._pending_input.clear()
                break
            if count <= 0:
                break
            del self._pending_input[:count]
            remaining -= count
        if self._write_notifier is not None:
            self._write_notifier.setEnabled(bool(self._pending_input))

    def _read_ready(self, *_: object) -> bool:
        """Read one bounded event-loop batch. Return true once currently drained."""
        if self._master_fd is None:
            return True
        chunks: list[bytes] = []
        remaining = self._IO_BUDGET
        drained = False
        eof = False
        while remaining > 0:
            try:
                chunk = os.read(self._master_fd, remaining)
            except BlockingIOError:
                drained = True
                break
            except InterruptedError:
                continue
            except OSError as exc:
                if exc.errno not in (errno.EIO, errno.EBADF):
                    self.error.emit(f"Unable to read terminal output: {exc}")
                drained = eof = True
                break
            if not chunk:
                drained = eof = True
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        if chunks:
            self.data_received.emit(b"".join(chunks))
        if eof:
            self._close_io("master")
        return drained

    def _read_startup_error(self, *_: object) -> None:
        if self._error_fd is None:
            return
        while True:
            try:
                chunk = os.read(self._error_fd, 8192)
            except BlockingIOError:
                return
            except InterruptedError:
                continue
            except OSError:
                chunk = b""
            if not chunk:
                if self._startup_error:
                    self.error.emit(self._startup_error.decode("utf-8", errors="replace").strip())
                    self._startup_error.clear()
                self._close_io("error")
                return
            self._startup_error.extend(chunk[:max(0, 8192 - len(self._startup_error))])

    def close(self) -> None:
        """Hang up this session, escalating asynchronously if programs resist."""
        if self._finished or self._closing:
            return
        self._closing = True
        # A Python signal handler can close the session during os.write().
        self._pending_input = bytearray()
        if self._write_notifier is not None:
            self._write_notifier.setEnabled(False)
        if self._process is None:
            if self._exit_code is None:
                self._exit_code = 0
            self._finish()
            return
        self._begin_shutdown()
        self._poll()

    def _begin_shutdown(self) -> None:
        if self._shutdown_started is not None:
            return
        self._shutdown_started = time.monotonic()
        self._poll_timer.start()
        # Resume stopped jobs so the hangup can take effect; enumerate only once.
        self._signal_session(signal.SIGHUP, signal.SIGCONT)

    def _session_groups(self) -> set[int]:
        """Find process groups belonging to this session, never the GUI's group."""
        if self.pid is None:
            return set()
        groups: set[int] = set()
        if sys.platform.startswith("linux"):
            try:
                entries = os.scandir("/proc")
            except OSError:
                entries = None
            if entries is not None:
                with entries:
                    for entry in entries:
                        if not entry.name.isdecimal():
                            continue
                        try:
                            stat = Path(entry.path, "stat").read_text(errors="replace")
                            fields = stat[stat.rfind(")") + 2:].split()
                            if int(fields[3]) == self.pid and fields[0] not in ("Z", "X"):
                                groups.add(int(fields[2]))
                        except (OSError, ValueError, IndexError):
                            continue
                return {group for group in groups if group > 0 and group != os.getpgrp()}
        # POSIX fallback: the shell and foreground group are always known.
        # Portable POSIX offers no API to enumerate background session groups.
        if self._master_fd is not None:
            try:
                self._observed_groups.add(os.tcgetpgrp(self._master_fd))
            except OSError:
                pass
        self._observed_groups.add(self.pid)
        for group in self._observed_groups:
            if group <= 0 or group == os.getpgrp():
                continue
            try:
                os.killpg(group, 0)
                groups.add(group)
            except (ProcessLookupError, PermissionError):
                pass
        return groups

    def _signal_session(self, *signals: int) -> None:
        for group in self._session_groups():
            for signum in signals:
                try:
                    os.killpg(group, signum)
                except (ProcessLookupError, PermissionError):
                    pass

    def _poll(self) -> None:
        if self._finished or self._process is None:
            return
        status = self._process.poll()
        if status is not None:
            self._exit_code = 127 if self._startup_failed else status
            # A descendant may still be writing after the shell has exited.
            # Start hangup/escalation immediately; waiting for an empty PTY
            # first would let an always-readable producer keep the tab alive.
            self._begin_shutdown()
            self._read_startup_error()
            if self._read_ready():
                self._close_io("master")
        if self._shutdown_started is not None:
            elapsed = time.monotonic() - self._shutdown_started
            if elapsed >= self._KILL_AFTER and self._shutdown_stage < 2:
                self._signal_session(signal.SIGKILL)
                self._shutdown_stage = 2
            elif elapsed >= self._TERMINATE_AFTER and self._shutdown_stage < 1:
                self._signal_session(signal.SIGTERM)
                self._shutdown_stage = 1
            deadline_reached = elapsed >= self._DRAIN_DEADLINE
            if self._exit_code is not None and deadline_reached:
                # Normal final output is drained above. Bound the exceptional
                # case where a surviving descendant keeps this PTY readable
                # even after all discoverable session groups received SIGKILL.
                self._close_io("master")
            if (self._exit_code is not None and self._master_fd is None
                    and (deadline_reached or not self._session_groups())):
                # A terminated orphan can remain a zombie until its new parent
                # reaps it. POSIX killpg(group, 0) still sees that group; it must
                # not keep a closed tab alive forever after SIGKILL was sent.
                self._finish()

    def _close_io(self, channel: str | None = None) -> None:
        for name in ("master", "error", "exit") if channel is None else (channel,):
            kinds = ("read", "write") if name == "master" else (name,)
            for kind in kinds:
                attribute = f"_{kind}_notifier"
                notifier = getattr(self, attribute)
                if notifier is not None:
                    notifier.setEnabled(False)
                    notifier.deleteLater()
                    setattr(self, attribute, None)
            attribute = f"_{name}_fd"
            descriptor = getattr(self, attribute)
            if descriptor is not None:
                try:
                    os.close(descriptor)
                except OSError:
                    pass
                setattr(self, attribute, None)
        if channel in (None, "master"):
            self._pending_input = bytearray()

    def _finish(self) -> None:
        if self._finished:
            return
        self._finished = True
        self._poll_timer.stop()
        self._close_io()
        self.finished.emit(self._exit_code if self._exit_code is not None else 0)
