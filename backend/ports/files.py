"""The loose files in the artifacts folder: which file a name is, its media type, its bytes. adapters/files/loose_files.py is it."""

from __future__ import annotations

from pathlib import PurePath
from typing import Protocol


class LooseFiles(Protocol):
    def resolver(self, carpeta: PurePath, nombre: str) -> PurePath | None: ...

    def stays_inside(self, carpeta: PurePath, ruta: PurePath) -> bool: ...

    def top_folder(self, carpeta: PurePath, ruta: PurePath) -> str | None:
        """The folder directly in `carpeta` that `ruta`'s real path (every link followed) is in, or None when it is
        directly in `carpeta` or out of it: a loose file that is a link into a folder artifact names that artifact."""
        ...

    def tipo_de(self, ruta: PurePath) -> str: ...

    def read(self, carpeta: PurePath, ruta: PurePath) -> bytes: ...
