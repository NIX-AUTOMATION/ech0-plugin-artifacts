"""The canvas request: what the agent asked the panel to show, left in a file (`canvas.json`) the panel reads every few
seconds, because the panel is another process. adapters/files/canvas.py is it."""

from __future__ import annotations

from pathlib import PurePath
from typing import Protocol


class CanvasFile(Protocol):
    def pedir_mostrar(self, path: PurePath, name: str) -> None: ...

    def leer_mostrar(self, path: PurePath) -> dict: ...
