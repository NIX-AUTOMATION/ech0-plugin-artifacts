"""history: the commits of a folder artifact, newest first."""

from __future__ import annotations

from pathlib import Path

from ...lib.unconnected import unconnected
from ...ports.repository import ArtifactRepository
from ...domain.model import Version
repo: ArtifactRepository = unconnected("artifacts", "repo", lambda: repo)


def artifact_history(root: Path, name: str, limit: object = 20) -> list[Version]:
    """Raises ValueError for an unknown artifact or a limit outside 1 to 100."""
    return repo.history(root, name, limit)
