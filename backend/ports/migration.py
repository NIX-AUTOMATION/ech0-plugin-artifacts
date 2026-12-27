"""The migration of loose files into folder artifacts, as the panel's fold route asks it. adapters/migration.py is it."""

from __future__ import annotations

from pathlib import PurePath
from typing import Any, Protocol


class Migration(Protocol):
    def is_loose_file(self, folder: PurePath, name: str) -> bool: ...

    def fold_loose(self, raiz: PurePath, name: str, owner: str | None = None, visibility: Any = None) -> dict: ...
