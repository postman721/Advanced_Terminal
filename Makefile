# Advanced Terminal — Author: JJ Posti <techtimejourney.net>
# PREFIX is the runtime location; DESTDIR is only a packaging/staging root.
PREFIX ?= /usr
DESTDIR ?=
INSTALL ?= install
PYTHON ?= python3

bindir = $(DESTDIR)$(PREFIX)/bin
appdir = $(DESTDIR)$(PREFIX)/share/advanced-terminal
desktopdir = $(DESTDIR)$(PREFIX)/share/applications
icondir = $(DESTDIR)$(PREFIX)/share/icons/hicolor
sources = advanced_terminal.py terminal_core.py terminal_widget.py README.md CHANGELOG.md LICENSE terminal-preview.png editor-preview.png
assets = advanced-terminal.svg advanced-terminal.png tab-close.svg

.PHONY: all prepare install uninstall test
all:

# Browser downloads and some extractors do not preserve executable permissions.
prepare:
	chmod +x advanced_terminal

install:
	$(INSTALL) -d "$(bindir)" "$(appdir)/assets" "$(desktopdir)" \
		"$(icondir)/scalable/apps" "$(icondir)/48x48/apps"
	$(INSTALL) -m 755 advanced_terminal "$(bindir)/advanced_terminal"
	$(INSTALL) -m 644 $(sources) "$(appdir)/"
	$(INSTALL) -m 644 $(addprefix assets/,$(assets)) "$(appdir)/assets/"
	$(INSTALL) -m 644 advanced-terminal.desktop "$(desktopdir)/advanced-terminal.desktop"
	$(INSTALL) -m 644 assets/advanced-terminal.svg "$(icondir)/scalable/apps/advanced-terminal.svg"
	$(INSTALL) -m 644 assets/advanced-terminal.png "$(icondir)/48x48/apps/advanced-terminal.png"

uninstall:
	rm -f "$(bindir)/advanced_terminal" "$(desktopdir)/advanced-terminal.desktop" \
		"$(icondir)/scalable/apps/advanced-terminal.svg" "$(icondir)/48x48/apps/advanced-terminal.png"
	@for file in $(sources); do rm -f "$(appdir)/$$file"; done
	@for file in $(assets); do rm -f "$(appdir)/assets/$$file"; done
	@# Preserve unrelated files and shared directories.
	@rmdir "$(appdir)/assets" "$(appdir)" 2>/dev/null || :

test: prepare
	QT_QPA_PLATFORM=offscreen "$(PYTHON)" -B -m unittest discover -s tests -v
