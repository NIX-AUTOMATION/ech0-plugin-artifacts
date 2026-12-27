"""Clean exports of a folder artifact handed to another plugin as a folder on disk (`store.committed_files`), never as
bytes inside JSON. Each export is a fresh folder under the plugin's data folder; the caller reads it and deletes it,
and what is left is swept after `MAX_AGE_S`."""

from __future__ import annotations

import os
import secrets
import shutil
import time
from pathlib import Path

from ech0_plugin.platform import portable

MAX_AGE_S = 3600.0


def write(base: Path, files: dict[str, bytes]) -> Path:
    """A new folder under `base` holding `files` ({relative path: bytes}), 0700. ValueError for a path that would
    leave the folder."""
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    sweep(base)
    folder = base / f"export-{int(time.time())}-{secrets.token_hex(8)}"
    folder.mkdir(mode=0o700)
    try:
        root = folder.resolve()
        for rel, data in files.items():
            path = folder / rel
            if not path.resolve().is_relative_to(root) or rel.startswith("/") or ".." in Path(rel).parts:
                raise ValueError(f"{rel} is not a plain path inside the artifact")
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | portable.O_NOFOLLOW, 0o644)
            with os.fdopen(fd, "wb") as out:
                out.write(data)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder


def sweep(base: Path, now: float | None = None) -> None:
    """Remove the exports older than MAX_AGE_S (their caller is done with them or gone)."""
    now = time.time() if now is None else now
    try:
        entries = list(Path(base).iterdir())
    except OSError:
        return
    for entry in entries:
        if not entry.name.startswith("export-") or entry.is_symlink():
            continue
        try:
            if now - entry.stat().st_mtime > MAX_AGE_S:
                shutil.rmtree(entry, ignore_errors=True)
        except OSError:
            continue
