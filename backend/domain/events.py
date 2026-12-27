"""Artifacts' domain events: what happens to an artifact that another context reacts to. Frozen, no I/O."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ArtifactDeleted:
    """The panel deleted an artifact (`delete.handler.delete_from_panel`). Its public or private choice and
    its power mode go with it: publishing and apps react, so that a new artifact of this name starts private
    and manual. The agent's `artifacts_delete` does not raise it: it never dropped them, and the panel's next
    start sweeps what is left (the name stays taken until then)."""

    name: str
