"""write: change the files of a folder artifact as one commit."""

from __future__ import annotations

from pathlib import Path

from ...lib.unconnected import unconnected
from ...ports.repository import ArtifactRepository
from ...domain.model import Sha
repo: ArtifactRepository = unconnected("artifacts", "repo", lambda: repo)


def write_files(root: Path, name: str, files: object, message: object) -> Sha | None:
    """The commit it made, or None when nothing changed. Raises ValueError for a bad call. The agent's write
    never sets a run key: only `serve` and the migration do (store.write's `allow_run_keys`)."""
    return repo.write(root, name, files, message)


def write_one(root: Path, name: str, path: str, content: str, message: str) -> Sha:
    """One file as given, committed as `message` even when it did not change (what NIX MCP asks, byte for byte what
    it wrote itself before). Raises ValueError for a bad call."""
    return repo.write_one(root, name, path, content, message)
