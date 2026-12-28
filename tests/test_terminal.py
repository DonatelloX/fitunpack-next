import io
import re
import sys

import pytest

from fitunpack import terminal
from fitunpack.progress import Progress


def plain(text):
    return re.sub(r"\x1b\[[0-9;]*[mK]", "", text)


class Screen(io.StringIO):
    encoding = "utf-8"

    def isatty(self):
        return True


@pytest.fixture
def screen(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    return Screen()


@pytest.mark.parametrize("line, shown, color", [
    ("ARCHIVE_VERIFIED 3 archive checksum checks", "✔", terminal.GREEN),
    ("ARCHIVE_UNVERIFIED CHECKSUM_MANIFEST_MISSING: none", "⚠", terminal.YELLOW),
    ("FINAL_OUTPUT_UNVERIFIED", "⚠", terminal.YELLOW),
    ("FINAL_OUTPUT_INCOMPLETE 2 missing", "⚠", terminal.YELLOW),
    ("ARCHIVE_VERIFICATION_FAILED 1 of 3 archives", "✖", terminal.RED),
    ("FINAL_OUTPUT_CORRUPTED 1 checksum mismatches", "✖", terminal.RED),
    ("error: stopped", "✖", terminal.RED),
])
def test_icon_matches_the_state(line, shown, color):
    text = terminal.decorate(line)
    assert plain(text).startswith(shown) and color in text
    assert line.split(maxsplit=1)[0].rstrip(":") in plain(text)


def test_unknown_lines_and_reports_stay_unchanged():
    for line in ("", "  fg-01.bin -> .", '  "path": "a: b",', "ARCHIVE COMPATIBILITY REPORT"):
        assert terminal.decorate(line) == line


def test_command_fits_one_row_and_stage_sizes_are_readable():
    command = plain(terminal.decorate("  $ /opt/farc/farc extract " + "x" * 200, 80))
    assert command.startswith("   $ farc extract") and len(command) < 80
    stage = plain(terminal.decorate("fg-01.bin: magic2 1048576 -> 3221225472 bytes, 2.00 s, 1536.00 MiB/s"))
    assert "1.00 MiB → 3.00 GiB" in stage


def test_streams_are_restyled_only_inside_the_scope(screen, monkeypatch):
    monkeypatch.setattr(sys, "stdout", screen)
    with terminal.decorated():
        print("warning: one\nplain")
        sys.stdout.write("prompt ")
        sys.stdout.flush()
    assert sys.stdout is screen
    assert plain(screen.getvalue()) == "   ⚠ one\nplain\nprompt "


def test_plain_text_without_color_support(screen, monkeypatch):
    monkeypatch.setattr(sys, "stdout", screen)
    monkeypatch.setenv("NO_COLOR", "1")
    with terminal.decorated():
        print("warning: one")
    assert screen.getvalue() == "warning: one\n"


@pytest.mark.parametrize("width", [40, 80, 120])
def test_live_line_never_wraps(screen, monkeypatch, width):
    monkeypatch.setattr("fitunpack.progress.columns", lambda stream: width)
    view = Progress(stream=terminal.Terminal(screen), enabled=False)
    view.plan(100)
    view.start_archive("fg-01.bin", 100, 2)
    with view.stage("a+very+long+chain+of+methods" * 4, output_size=100) as stage:
        stage.update(written=50)
        line = plain(view._live_line(stage))
    assert len(line) < width
    assert "fg-01.bin" in line and "━" in line
    if width > 40:
        assert "50.0%" in line and "total 25.0%" in line
