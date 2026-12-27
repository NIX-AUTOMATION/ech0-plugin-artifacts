"""delete: an artifact leaves the canvas."""

from __future__ import annotations

from pathlib import Path

from ...lib.unconnected import unconnected
from ...lib.bus import bus
from ...ports.repository import ArtifactRepository
from ...domain.events import ArtifactDeleted
from ...domain.model import Located
repo: ArtifactRepository = unconnected("artifacts", "repo", lambda: repo)


def delete_artifact(folder: Path, name: str) -> Located | None:
    """The agent's delete: a folder artifact moves to the trash with its history, a loose file is unlinked
    for good. None when there is no such artifact. Nothing else knows: the artifact's public or private
    choice stays until the panel's next start sweeps it."""
    located = repo.locate(folder, name)
    if located is None:
        return None
    repo.remove(folder, located)
    return located


def delete_from_panel(folder: Path, name: str) -> bool:
    """The panel's delete: False when there is no such artifact. OSError is the caller's. What keeps something
    about the artifact is told apart, by `announce_deletion`: whatever it raises is not this delete's failure."""
    return repo.delete_named(folder, name)


def announce_deletion(name: str) -> None:
    """The artifact is gone: the bus tells whoever keeps something about it (ArtifactDeleted), now, in the order
    they subscribed. What a subscriber raises reaches the caller, as the direct calls it replaces did."""
    bus.publish(ArtifactDeleted(name))
