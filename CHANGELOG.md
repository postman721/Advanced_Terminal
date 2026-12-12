# Changelog

## 2.5.2 — 2026-12-06

### Memory

- Pack dense styled/Unicode scrollback into glyph text and compact style identifiers; repeated Unicode glyphs use a small row-local alphabet. Use packing only when its container is smaller than the existing row representation.
- Preserve sparse rows, short rows, wide-character tails, and multi-codepoint clusters with the appropriate fallback representation.
- In the recorded 80×24 / 10,000 saved-row benchmark, reduce retained Python model allocations for styled ASCII from 7.01 MiB to 2.97 MiB (57.65%) and mixed styled Unicode from 7.02 MiB to 3.44 MiB (50.97%). Plain ASCII remains 1.73 MiB. Glyph/style checksums match the 2.5.1 baseline.
- Packed cells require extra decoding: the measured model page-access/checksum scan rises from roughly 0.65–0.68 ms to 1.05–1.20 ms. These diagnostic timings exclude Qt painting; memory measurements exclude total application RSS.

### Rendering and interaction

- Release rebuildable glyph and font caches when a terminal tab is hidden; rebuild them when the tab becomes visible.
- Avoid repainting a scrolled-up view when new output does not change the retained rows on screen. History eviction, selection changes, reset, and reverse-video changes still redraw correctly.
- Apply global reverse video consistently to saved history as well as the live screen.
- Preserve meaningful Unicode whitespace when copying selected text, while trimming only ASCII blank-grid padding.
- Show the saved scrollback line count in the terminal status bar.

### Text editor

- Stream atomic saves in bounded, UTF-16-safe chunks instead of allocating complete intermediate copies of the document.
- Reduce the measured Python allocation peak during saving a preloaded 4,600,000-byte Unicode/CRLF document from 33.62 MiB to 0.36 MiB (about 99%), with identical saved bytes. This excludes Qt/native document memory and total process RSS.
- Preserve literal nonbreaking spaces and U+2028 line separators during saves, along with CRLF line endings and final newlines.
- Preserve an existing UTF-8 byte order mark, including BOM-only files and a BOM followed by literal U+FEFF content.
- Show line/column position and UTF-8 / LF or CRLF status, and make Save controls reflect new or changed documents.
- Support editor font zoom and show long filenames compactly with the complete path in a tooltip.

### Local source setup

- Provide `requirements.txt` for local installation and regression testing.
- Preserve explicit `chmod +x advanced_terminal` setup and automatic launcher preparation through `make test`.


## 2.5.1 — 2026-12-06

This maintenance release updates Advanced Terminal 2.5.0 for a Linux Wayland desktop, refines its monochrome appearance, and addresses terminal reliability and memory use.

### Startup and desktop integration

- Require a Wayland desktop and a matching Qt 6 Wayland platform plugin for normal interactive launch, with actionable startup diagnostics.
- Keep `--help` and `--version` usable without GUI dependencies or a display; keep explicit offscreen/minimal backends available for automated checks.
- Validate absolute/relative Wayland sockets and connected inherited `WAYLAND_SOCKET` descriptors; detect stale sockets and missing/unloadable Qt Wayland libraries before GUI startup.
- Reject inherited sockets with the wrong domain or transport type; select and check the generic `wayland` backend consistently, normalizing legacy `wayland-egl` overrides.
- Select the GUI backend without rewriting the environment inherited by shell programs.
- Report an incomplete installation or missing Python interpreter clearly in the launcher.
- Install the changelog and preview with the README so installed documentation is complete.
- Describe Wayland in the desktop entry.

### Documentation and verification

- Replace outdated PyQt5/Python 3.6 setup and obsolete `text <filename>` editor instructions with current PyQt6/Python 3.10+ requirements, menus, shortcuts, and CLI options.
- Add Wayland setup and troubleshooting, system-package and virtual-environment instructions, and practical scrollback memory controls.
- Add isolated staged-installation and launcher regression checks.
- Document the boundary between automated offscreen validation and native compositor testing.
- Include a reproducible screen/history memory benchmark and recorded results; report the restricted-environment live listening-socket skip separately from deterministic startup tests.

### Local source setup

- Add `make prepare` and run it automatically before `make test` to restore the launcher's executable permission with `chmod +x advanced_terminal` after extraction.
- Include pinned Python dependencies, LF line-ending rules, and downloaded-source setup instructions.
- Use a widget-capable Qt application in the PTY test fixture so GUI and PTY suites work in either execution order.

### Terminal correctness and memory

- Store plain ASCII scrollback as compact text, compact short dense rows, and share empty history rows while preserving styled/Unicode cells. A controlled 80×24-screen/10,000-history-row benchmark reduced retained Python-traced allocations from 6.93 MiB to 1.73 MiB (about 75%); this is not total GUI process RSS.
- Preserve the active prompt when reducing terminal height, archiving displaced top rows into bounded scrollback. Width changes still clip rows without reflow.
- Correct precision-wheel and trackpad scroll amplification and keep selection drags from leaking mouse events to terminal applications when Shift is released.
- Draw the cursor over the full wide character when its position falls on a continuation cell.
- Update input-method candidate anchors as the cursor or viewport moves and clear composition when the shell exits.

### Text editor reliability

- Limit file opening to regular UTF-8 files of at most 8 MiB; reject devices and named pipes without blocking, and bound reads when a file grows during loading.
- Report invalid save paths and symlink loops instead of letting exceptions escape the save action.
- Guard both tab-close and window-close unsaved-change prompts against reentrant closing requests.

### Monochrome appearance

- Keep the terminal background black with soft white text and a bright white cursor.
- Refine neutral gray selection, reverse video, and scrollbar states for clear visual hierarchy.
- Preserve ANSI style emphasis without introducing colored terminal output.

