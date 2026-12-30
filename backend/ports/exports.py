"""Where a standalone copy of an artifact is kept for the person: adapters/exports.py is it."""

from __future__ import annotations

from pathlib import PurePath
from typing import Protocol


class ExportFolders(Protocol):
    def keep(self, base: PurePath, name: str, files: dict[str, bytes]) -> PurePath:
        """A new folder under `base` named after `name` and the time, holding `files` ({relative path: bytes});
        kept, never swept. ValueError for a path that would leave it."""
        ...
