"""The Graphite releases ECH0 has on this computer, as the artifacts' Graphite sees them: the latest one, and each
version kept so a pinned artifact keeps its own. adapters/files/graphite_releases.py is it."""

from __future__ import annotations

from typing import Protocol

from ..domain.graphite import Release


class GraphiteReleases(Protocol):
    def latest(self) -> Release | None:
        """The newest Graphite ECH0 ships now; None when this computer has none at all."""
        ...

    def get(self, version: str) -> Release | None:
        """That exact release, if ECH0 ships it or kept it; else None."""
        ...

    def versions(self) -> list[str]:
        """Every version that `get` answers, oldest first."""
        ...
