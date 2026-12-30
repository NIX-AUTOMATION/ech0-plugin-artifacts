"""The typed face of the folder store and the loose files: what the handlers read and write the canvas through.

`store` (folder artifacts: a git repository each) and `loose_files` (the files beside them) speak rows as
dicts, the wire format. Each function here is one call whose rows come back as the domain model
(domain/model.py): the handlers work with entities, and only the tool and route adapters turn them back
into the same dicts, at the edge. The calls look their module up when they run, so a test that patches
`store.write` or `loose_files.borrar` is heard.
"""

from __future__ import annotations

from pathlib import Path

from .files import loose_files
from .git import store
from ..domain.graphite import Choice
from ..domain.model import Artifact, Located, NewArtifact, Sha, Version


# ── listing ───────────────────────────────────────────────────────────────
def list_all(folder: Path) -> list[Artifact]:
    """Every artifact, the most recent first: loose files and folder artifacts."""
    return [Artifact.from_dict(row) for row in loose_files.listar(folder)]


# ── folder artifacts ──────────────────────────────────────────────────────
def create(root: Path, slug: object, title: object, owner: str | None = None, lang: str = "es",
           page: str | None = None, graphite: Choice | None = None) -> NewArtifact:
    return NewArtifact.from_dict(store.create(root, slug, title, owner=owner, lang=lang, page=page, graphite=graphite))


def write(root: Path, slug: object, files: object, message: object) -> Sha | None:
    return store.write(root, slug, files, message)


def write_one(root: Path, slug: object, path: str, content: str, message: str) -> Sha:
    return store.write_one(root, slug, path, content, message)


def history(root: Path, slug: object, limit: object = 20) -> list[Version]:
    return [Version.from_dict(row) for row in store.history(root, slug, limit)]


def is_folder(root: Path, slug: object) -> bool:
    return store.is_folder(root, slug)


def has_entry_page(root: Path, slug: object) -> bool:
    return store.entry_file(root, slug) is not None


def has_viewer_file(root: Path, slug: object) -> bool:
    return store.viewer_file(root, slug) is not None


def entry_file(root: Path, slug: object) -> Path | None:
    return store.entry_file(root, slug)


# ── where a name lives, and taking it away ────────────────────────────────
def locate(folder: Path, name: str) -> Located | None:
    """A folder artifact called `name`, else the loose file that name resolves to, else None."""
    if store.is_folder(folder, name):
        return Located("folder", name)
    found = loose_files.resolver(folder, name)
    return Located("file", found.name) if found is not None else None


def remove(folder: Path, located: Located) -> bool:
    """Deletes it: a folder artifact moves to the trash with its history, a loose file is unlinked."""
    return loose_files.borrar(folder, located.name)


def delete_named(folder: Path, name: str) -> bool:
    """The panel's delete, by the name as it came: False when there is none."""
    return loose_files.borrar(folder, name)
