"""A stand-in for the text layer of a file object on Windows, beside `tests/windows_os.py` (which stands in for `os`).

There is no Windows here. On Windows a file opened as text differs from this Mac's in two ways, both Python's own and
documented (`open`, «newline» and «encoding»), and `windows_text(monkeypatch)` makes this process do both:

- a text file opened for writing with no `newline` writes every `"\\n"` as `"\\r\\n"`;
- a text file opened with no `encoding` uses the system's old code page, not UTF-8. A plugin's Python runs there with
  no UTF-8 mode, so the code page is the system's:
  cp1252 on a Windows in Spanish or English, which is what this stand-in takes.

`Path.read_text`, `Path.write_text`, `Path.open`, `os.fdopen` and `open` all come through `io.open`, so one patch
covers them. A binary file is untouched. Each text file ECH0's own code (this repository's `src` and `plugins`) opened
without an encoding, or for writing without a `newline`, is noted in the list returned: `<file's name> (<mode>, what)
at <caller>`; one a library opened that way (dulwich's own empty probe file) goes to the list's `outside`.

What it does not stand in for: a Windows whose code page is another one (cp1250, cp932…), where the same code fails in
other letters, and one switched to UTF-8 system-wide, where only the line ends change.
"""

from __future__ import annotations

import builtins
import io
import os
import sys


CODE_PAGE = "cp1252"
# Frames of the standard library that only pass the call on: the caller named is the first one outside them.
_PASS_ON = (os.sep + "pathlib.py", os.sep + "os.py", os.sep + "tempfile.py", os.sep + "shutil.py", "<frozen os>")


REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OURS = (os.path.join(REPO, "src") + os.sep, os.path.join(REPO, "plugins") + os.sep)


class Seen(list):
    """What ECH0's own code opened as text the Windows way; `outside`: what a library did."""

    def __init__(self) -> None:
        super().__init__()
        self.outside: list[str] = []


def windows_text(monkeypatch) -> Seen:
    real = io.open
    seen = Seen()

    def note(line: str) -> None:
        where, ours = _caller_of_open()
        (seen if ours else seen.outside).append(f"{line} at {where}")

    def _caller_of_open() -> tuple[str, bool]:
        frame = sys._getframe(3)
        while frame is not None and frame.f_code.co_filename.endswith(_PASS_ON):
            frame = frame.f_back
        if frame is None:
            return "?", False
        path = os.path.abspath(frame.f_code.co_filename)
        return f"{os.path.basename(path)}:{frame.f_lineno}", path.startswith(OURS)

    def open_(file, mode="r", buffering=-1, encoding=None, errors=None, newline=None, closefd=True, opener=None):
        if "b" not in mode:
            writes = any(c in mode for c in "wax")
            name = "a descriptor" if isinstance(file, int) else os.path.basename(os.fspath(file))
            if encoding in (None, "locale"):
                encoding = CODE_PAGE
                note(f"{name} ({mode}, no encoding)")
            if newline is None and writes:
                newline = "\r\n"
                note(f"{name} ({mode}, line ends)")
        return real(file, mode, buffering, encoding, errors, newline, closefd, opener)

    monkeypatch.setattr(io, "open", open_)
    monkeypatch.setattr(builtins, "open", open_)
    return seen
