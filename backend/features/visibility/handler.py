"""visibility: which artifacts the panel may publish."""

from __future__ import annotations

from pathlib import Path

from ...lib.unconnected import unconnected
from ...ports.repository import ArtifactRepository
from ...domain import rules

repo: ArtifactRepository = unconnected("artifacts", "repo", lambda: repo)


def is_publishable(folder: Path, slug: str) -> bool:
    """A valid name that is a folder artifact: a loose file has no public address until it is folded into one."""
    return rules.addressable(slug, lambda: repo.is_folder(folder, slug))
