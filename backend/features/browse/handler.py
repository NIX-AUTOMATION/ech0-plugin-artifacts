"""browse: what is in the artifacts folder, and what the canvas takes."""

from __future__ import annotations

from pathlib import Path

from ...lib.unconnected import unconnected
from ...domain import rules
from ...ports.repository import ArtifactRepository
from ...domain.model import Artifact
repo: ArtifactRepository = unconnected("artifacts", "repo", lambda: repo)


def list_artifacts(folder: Path) -> list[Artifact]:
    """Every artifact, the most recent first: loose files (`kind: "file"`) and folder artifacts."""
    return repo.list_all(folder)


def canvas_types() -> tuple[list[str], list[str]]:
    """(the file types the folder takes, the ones the canvas shows), sorted."""
    return sorted(rules.TIPOS), sorted(rules.VISIBLES)
