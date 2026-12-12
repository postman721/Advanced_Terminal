# Advanced Terminal

**Version:** 2.5.2  
**Author:** JJ Posti <techtimejourney.net> · 2026

A native PyQt6 terminal for Linux, with an independent interactive shell in each tab and a UTF-8 text editor. The interface keeps a black-and-white scheme, with soft white text, charcoal surfaces, and neutral gray accents for focus and selection.

> **A Wayland desktop session and Qt 6's Wayland platform plugin are required for normal desktop use.** Log in to a Wayland session before launching. X11/XWayland is not a supported launch mode for this release. The application reports missing session requirements before opening its window; setting an environment variable alone does not start a Wayland compositor.

![Advanced Terminal with a black background and soft white text](terminal-preview.png)

## Requirements

- **Linux** with a running **Wayland** desktop session and an accessible compositor socket.
- **Python 3.10 or newer**.
- **PyQt6**, using a Qt installation with its matching **Wayland platform plugin**. PyQt5 and PySide are not substitutes.
- **Bash**, or another interactive shell that accepts `-i`.
- **GNU coreutils** (`readlink`) for the launcher; **GNU Make** and `install` for desktop installation.

PyQt6 is the only direct third-party Python dependency. The VT parser, Unicode cell-width data, and PTY transport are included; no terminal-emulation Python package is required. The application uses POSIX pseudo-terminals and does not run as a native Windows application. Other POSIX desktops have not been validated.

## Quick start after downloading the source

Extract the source and open a terminal in the directory containing `Makefile`. Keep the Python modules, launcher, tests, and `assets` directory together.

With Python, virtual-environment support, Make, and Qt's system libraries installed, prepare the launcher, install the Python dependencies, and run the complete suite:

```bash
chmod +x advanced_terminal
python3 -B -m venv .venv
.venv/bin/python -B -m pip install --no-compile --only-binary=:all: -r requirements.txt
make PYTHON=.venv/bin/python test
```

`make test` uses Qt's **offscreen** backend, so testing does not need a Wayland compositor. It also runs `make prepare`, which restores the launcher's executable permission if a download lost it. `make prepare` does not install dependencies.

To launch the terminal from a **Wayland desktop**, activate that same environment so the launcher finds the Python interpreter with PyQt6 installed:

```bash
. .venv/bin/activate
./advanced_terminal
```

## Install and launch

### Debian and Ubuntu system packages

On a release that provides Qt 6 packages:

```bash
sudo apt update
sudo apt install python3 python3-venv python3-pyqt6 qt6-wayland bash make coreutils
```

Debian's [`qt6-wayland` package](https://packages.debian.org/trixie/qt6-wayland) supplies the Qt Wayland platform plugin. Your distribution may use different package names. Installing the plugin does not change your desktop session: log out and choose a Wayland session in the login screen if necessary.

Keep the extracted source files and `assets` directory together. From the extracted directory, run:

```bash
chmod +x advanced_terminal
./advanced_terminal
```

Or use a specific Python interpreter:

```bash
python3 -B advanced_terminal.py
```

The launcher keeps your current working directory. It supports the source tree, installed layouts, and symlinks to either launcher.

### Virtual-environment dependencies

The quick start creates an isolated environment using `requirements.txt`. Some distributions package `venv` separately as `python3-venv`. [Riverbank's PyQt6 wheels include their corresponding Qt libraries](https://www.riverbankcomputing.com/software/pyqt/download). A wheel's Qt may differ from the system Qt; use the Wayland plugin belonging to the Qt installation that PyQt6 actually loads. See [Qt's plugin deployment guidance](https://doc.qt.io/qt-6/deployment-plugins.html) if a plugin cannot load.

### Command-line options

`--help` and `--version` work without PyQt6 or a graphical session.

```bash
./advanced_terminal --working-directory ~/projects --font-size 14
./advanced_terminal --shell /bin/bash --history 2000
```

| Option | Default | Meaning |
| --- | --- | --- |
| `--shell EXECUTABLE` | `bash` | Start this shell with `-i`. |
| `--working-directory DIRECTORY`, `-d DIRECTORY` | Current directory | Initial shell directory. |
| `--history LINES` | `10000` | Saved scrollback rows per terminal tab; `0` disables scrollback. |
| `--font-size POINTS` | `12` | Terminal text size, from 6 to 48 points. |
| `--help` / `--version` | — | Show usage / version and exit. |

## Wayland setup and troubleshooting

Run from a terminal inside the same Wayland desktop session as the application. Check the environment with:

```bash
printf 'Session: %s\nWayland display: %s\nRuntime directory: %s\n' \
    "$XDG_SESSION_TYPE" "$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR"
```

The desktop normally sets these values. A relative `WAYLAND_DISPLAY`, such as `wayland-0`, names a socket in `XDG_RUNTIME_DIR`; an absolute value identifies the socket directly. If `WAYLAND_DISPLAY` is unset, the default is `wayland-0`. A valid connected file descriptor in `WAYLAND_SOCKET` may also provide a compositor connection. Startup checks the connection and the Qt Wayland plugin and reports missing, stale, or unusable resources.

| Problem | What to do |
| --- | --- |
| Wayland session or socket is missing | Log in to a Wayland desktop and launch as that desktop user. A text console, an ordinary SSH session, or `sudo` does not provide the user's compositor connection. |
| `QT_QPA_PLATFORM=xcb` is set | Remove the override with `unset QT_QPA_PLATFORM`, then launch inside Wayland. This release selects the Wayland backend for desktop use. |
| Qt cannot find or load its Wayland plugin | Install the matching Qt 6 Wayland package for your PyQt6 installation. Check whether you are using system Python or a virtual environment. |
| PyQt6 cannot be imported | Install PyQt6 for the exact `python3` used by the launcher, or launch directly with the intended virtual-environment interpreter. |
| Shell executable or working directory is invalid | Correct `--shell` or `--working-directory`; the command line reports the invalid value. |

For Qt plugin diagnostics:

```bash
QT_DEBUG_PLUGINS=1 ./advanced_terminal
```

Qt documents Wayland client setup in [Wayland and Qt](https://doc.qt.io/qt-6/wayland-and-qt.html), backend selection in [Qt Platform Abstraction](https://doc.qt.io/qt-6/qpa.html), and plugin diagnostics in [Deploying Plugins](https://doc.qt.io/qt-6/deployment-plugins.html).

`QT_QPA_PLATFORM=offscreen` and `QT_QPA_PLATFORM=minimal` are allowed for automated tests. These backends do not open a usable desktop window and do not replace Wayland for everyday use.

The application uses Qt's generic `wayland` backend and checks that this specific plugin can load. If `QT_QPA_PLATFORM` contains multiple choices separated by semicolons, it selects the generic Wayland choice; a legacy `wayland-egl` override is normalized to `wayland`. It does not silently fall back to X11. Backend selection is local to the GUI and does not rewrite the environment inherited by shell programs.

## Desktop installation

From the extracted source directory:

```bash
sudo make install
```

The default prefix is `/usr`. Launch **Advanced Terminal** from the application menu or run `advanced_terminal`.

| Default installed path | Purpose |
| --- | --- |
| `/usr/bin/advanced_terminal` | Launcher; preserves working directory and forwards arguments. |
| `/usr/share/advanced-terminal/` | Python modules, README, changelog, license, preview, and application assets. |
| `/usr/share/applications/advanced-terminal.desktop` | Application-menu entry. |
| `/usr/share/icons/hicolor/` | Scalable SVG icon and 48-pixel PNG fallback. |

The launcher uses `python3` from the desktop session's `PATH`. That interpreter must have PyQt6 installed. Activating a virtual environment in one terminal does not change the interpreter used by the desktop application menu.

To uninstall:

```bash
sudo make uninstall
```

Alternative prefixes and packaging staging directories are supported:

```bash
sudo make PREFIX=/usr/local install
make DESTDIR="$PWD/stage" install
```

`DESTDIR` prepends a packaging root, so the second command writes to `stage/usr/bin` and `stage/usr/share`. Use the same `PREFIX` and `DESTDIR` when uninstalling a custom or staged installation. A nonstandard prefix needs its `bin` directory on the desktop session's `PATH` and its `share` directory in the desktop's data search path. Uninstall removes this application's listed files and preserves unrelated files.

## Everyday use

Click **+**, double-click the current tab header or unused tab-bar space, or press **Ctrl+Shift+T** to open a terminal. Drag tabs to reorder them. Terminal tabs are named **tab1**, **tab2**, and so on. Their names stay with their sessions, closed numbers are not reused, and shell titles do not replace the labels. Editor tabs show their filenames and an unsaved-change marker.

Each terminal uses a real pseudo-terminal (PTY) and a persistent interactive shell. Bash reads its normal configuration, including `~/.bashrc`. Directory changes, variables, aliases, functions, and jobs stay local to that session. New terminal tabs inherit the active shell's directory when Linux `/proc` information is available. The GUI passes input to the shell; it does not interpret shell commands.

A successful shell exit closes its tab. A nonzero exit leaves the output visible and reports the status. Closing a tab stops its shell and attached jobs asynchronously. Closing the final tab closes the window.

Drag to select text, double-click to select a word or path, and right-click for clipboard and scrollback actions. Middle-click pastes the primary selection where the compositor supports it. Hold **Shift** to select text or open the context menu while a terminal program has enabled mouse reporting. Paste normalizes line endings and strips control characters; bracketed paste is honored when the foreground program enables it.

Drag local files or folders from your file manager onto the terminal to insert their absolute paths. Paths are separated by spaces and quoted for Bash/POSIX shells. A drop inserts text only; press **Enter** when the command is ready. Remote URLs, malformed UTF-8 paths, and filenames containing control characters are rejected as a complete batch.

ANSI color requests are consumed without changing the monochrome palette. Bold, italic, underline, blink, strike-through, selection, and reverse-video emphasis remain available. Open/save dialogs use themed Qt widgets.

## Shortcuts

| Shortcut | Action |
| --- | --- |
| Ctrl+Shift+T / Ctrl+Shift+W | New terminal / close current tab |
| Ctrl+Shift+PageDown / PageUp | Next / previous tab |
| Ctrl+Shift+C / V | Copy selection / paste clipboard |
| Shift+Insert | Paste clipboard |
| Shift+PageUp / PageDown | Scroll through saved output |
| Ctrl++ / Ctrl+- / Ctrl+0 | Larger text / smaller text / reset to 12 points |
| Ctrl+Shift+N / O / S | New text file / open text file / save editor file |
| Ctrl+Shift+Q | Close the window and its sessions |

Ordinary terminal keys, including Tab, arrows, Ctrl+R, Ctrl+C, Ctrl+Z, and Ctrl+D, go to the shell or foreground program.

## Text editor

Use **File → New text file** or **File → Open text file**. The editor reads UTF-8, preserves CRLF line endings when detected, provides Save and Save as, and prompts before closing unsaved work. It opens in its own tab.

The editor shows the current line and column, UTF-8 encoding, and LF/CRLF line endings. Save controls are available for new or changed documents. Long filenames are shortened visually with the full path in a tooltip, and the text-size shortcuts work in the editor too.

![Advanced Terminal text editor with line position, UTF-8/CRLF status, and save controls](editor-preview.png)

Saving uses atomic file replacement and bounded chunks to avoid allocating whole-document intermediate copies. Literal nonbreaking spaces, U+2028 line separators, final newlines, and an existing UTF-8 byte order mark (BOM) are preserved.

Opening is limited to regular UTF-8 files of **8 MiB or less**. Devices, named pipes, and larger files are rejected with an explanation so they cannot block the window or unexpectedly load a large document into memory. For larger files, run an appropriate external editor in a terminal tab. The open-file limit is not a cap on text created or pasted into an existing editor document.

## Memory use

Scrollback is bounded per terminal tab, and the status bar shows its saved line count. Use a smaller history when opening many tabs or processing large streams:

```bash
./advanced_terminal --history 2000
./advanced_terminal --history 0
```

The **Edit → Clear scrollback** action releases saved rows in the current terminal. Closing a tab releases its terminal state after its child processes finish. Hidden tabs release rebuildable font/glyph caches, and new output avoids repainting a scrolled-up view whose saved rows have not changed. Parser state and pending PTY input have limits; unused ANSI colors are not retained.

Plain ASCII history uses compact text and shared empty rows. Version 2.5.2 also packs dense styled and Unicode history into glyph text and compact style identifiers when that uses less memory. Sparse rows and complex character clusters keep their existing representations.

Reproduce a comparison in fresh processes using the Python interpreter with PyQt6 installed:

```bash
python3 -B scripts/benchmark_memory.py --workload styled_unicode
python3 -B scripts/benchmark_memory.py --workload styled_unicode --source /path/to/extracted/2.5.2
```

Use `--workload ascii` or `--workload styled_ascii` for the other cases. The source includes `scripts/benchmark_memory_results.json` with exact byte counts, timings, checksums, and measurement limits.

Saving a preloaded **4,600,000-byte**, 40,000-line Unicode/CRLF document in 2.5.2 reduced the measured Python allocation peak during the save from **33.62 MiB to 0.36 MiB** compared with 2.5.1, about **99%**. Both versions produced the same SHA-256 output hash. This measurement excludes imports, document loading, Qt/native document storage, and total application RSS.

```bash
python3 -B scripts/benchmark_editor_memory.py
python3 -B scripts/benchmark_editor_memory.py --source /path/to/extracted/2.5.1
```

The saved measurements and workload are in `scripts/benchmark_editor_memory_results.json`. Both benchmarks use the Python interpreter with PyQt6 installed.

The history limit counts rows rather than bytes. Row width and content, active screens, editor documents, Qt allocations, and programs running inside terminals also use memory. `--history 0` disables saved scrollback while keeping the live terminal screen. This setting does not cap the memory used by shell commands.

## Compatibility

The custom ANSI/VT engine supports main and alternate screens, scroll regions, saved cursors, application cursor/keypad modes, bracketed paste, focus reporting, and mouse reporting. UTF-8, combining accents, wide characters, and DEC line drawing are supported.

This is a subset of VT/xterm behavior. Complex emoji/grapheme shaping, image protocols, legacy non-UTF-8 encodings, OSC clipboard access, and extended keyboard protocols are outside its scope. Resizing clips existing rows instead of reflowing wrapped text. Programs that depend on unsupported extensions may need compatibility work.

## Development and verification

| File | Responsibility |
| --- | --- |
| `advanced_terminal.py` | CLI, Wayland startup checks, theme, window/tabs, menus, and editor. |
| `terminal_core.py` | Unicode cell widths, VT parser/screen, scrollback, PTY I/O, resize, and process shutdown. |
| `terminal_widget.py` | Monochrome painting, selection, scrolling, keyboard/mouse input, and clipboard handling. |
| `Makefile`, `advanced_terminal`, `advanced-terminal.desktop` | Installation, launching, and desktop integration. |
| `tests/` | Application, terminal, startup, and packaging regression checks. |
| `scripts/benchmark_memory.py`, `scripts/benchmark_editor_memory.py` | Reproducible terminal-history and editor-save memory benchmarks, with results recorded alongside them. |
| `requirements.txt` | Python packages for local installation and tests. |
| `CHANGELOG.md` | Changes in this maintenance release. |

Run the regression suite from the source directory:

```bash
make test
```

For a virtual environment:

```bash
make PYTHON=.venv/bin/python test
```

The test target first prepares the launcher with `chmod +x advanced_terminal`, then uses Qt's offscreen backend and Python's `-B` option. GUI and rendering checks can run without a compositor. PTY integration checks start disposable local shells and test process cleanup. Installation checks stage files in temporary directories without changing system installation paths. A live Unix listening-socket preflight check skips in restricted environments that deny creating such sockets; deterministic startup checks and inherited socket-pair tests still run. A listening test socket exercises connection checks, not the Wayland protocol or an actual compositor.

## License

Advanced Terminal's source is licensed under Apache License 2.0. The full license and separate Unicode data notice are included in `LICENSE`. Qt and PyQt6 are separately supplied dependencies with their own licenses.
