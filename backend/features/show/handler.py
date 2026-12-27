"""show: put an artifact in front of the user.

In the canvas: `show` does not touch the panel directly (it is another process): it leaves the request in
`canvas.json`, and the panel, which asks every few seconds, changes the canvas. Or in the file manager, on
this computer (the `reveal` route).
"""

from __future__ import annotations

from pathlib import Path

from ...lib.unconnected import unconnected
from ...ports.canvas import CanvasFile
from ...ports.files import LooseFiles
from ...ports.repository import ArtifactRepository
from ...domain import rules
from ...domain.model import Located, NotShowable
canvas_file: CanvasFile = unconnected("artifacts", "canvas_file", lambda: canvas_file)
loose_files: LooseFiles = unconnected("artifacts", "loose_files", lambda: loose_files)
repo: ArtifactRepository = unconnected("artifacts", "repo", lambda: repo)


def pedir_mostrar(path: Path, name: str) -> None:
    canvas_file.pedir_mostrar(path, name)


def leer_mostrar(path: Path) -> dict:
    """What the agent last asked the canvas to show, or {}."""
    return canvas_file.leer_mostrar(path)


def show_in_canvas(folder: Path, canvas: Path, name: str) -> Located | None:
    """Asks the panel to show it, and says what it is; None when there is no such artifact. Raises
    NotShowable: a folder artifact with no entry page and no file the built-in viewer shows, or a loose file
    of a type the canvas does not take."""
    located = repo.locate(folder, name)
    if located is None:
        return None
    if located.kind == "folder":
        if not repo.has_entry_page(folder, name) and not repo.has_viewer_file(folder, name):
            raise NotShowable("no_entry_page", name)
    else:
        suffix = Path(located.name).suffix
        if not rules.loose_file_showable(suffix, rules.VISIBLES):
            raise NotShowable("suffix", located.name, suffix)
    pedir_mostrar(canvas, located.name)
    return located


def reveal_target(folder: Path, name: str) -> Path | None:
    """Where an artifact is on this computer, for the file manager: a folder artifact's folder, or the loose file."""
    if repo.is_folder(folder, name):
        return folder / name
    return loose_files.resolver(folder, name)
