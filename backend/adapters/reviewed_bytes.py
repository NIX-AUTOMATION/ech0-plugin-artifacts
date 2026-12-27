"""The bytes a web visitor gets, read as the ECH0 review reads them, and their digest (copied from
contexts/publishing/features/review/handler.py `read_reviewed`, `digest` and adapters/review_files.py `read_file`,
which nix-publish keeps: the edge compares `digest(bytes it read)` with nix.publish `gate.clean_digest`)."""

from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

SCAN_BYTES_MAX = 64 * 1024 * 1024


def _read_file(path: Path, limit: int) -> bytes:
    """At most `limit` bytes of a regular file. OSError when it cannot be opened, is no regular file or a symlink."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise OSError(f"{path} is no regular file")
        return handle.read(limit)


def read_reviewed(path: Path) -> bytes | None:
    """The whole bytes of the regular file `path` (no symlink followed), or None when it cannot be read or holds more
    than SCAN_BYTES_MAX bytes."""
    try:
        data = _read_file(path, SCAN_BYTES_MAX + 1)
    except OSError:
        return None
    return data if len(data) <= SCAN_BYTES_MAX else None


def digest(data: bytes) -> str:
    """The SHA-256 of `data`, as the review's clean cache keeps it."""
    return hashlib.sha256(data).hexdigest()
