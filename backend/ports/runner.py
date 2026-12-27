"""The runner of artifacts that run: the manager of their processes (adapters/runner/runs.py) and the owner's approvals of
what they may run (adapters/files/approvals.py), and what runs the keeper's loop (adapters/runner/keeper_thread.py). The use
cases take the first two as arguments."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, Protocol


class StorePages(Protocol):
    """Whether a store-installed artifact is served and started, and how its pages are served (docs/marketplace/
    package-format.md, «An artifact package», and the kill switch): the plugins context's, which app/ connects. The
    owner's own artifacts (no install record) are never refused and have no package policy."""

    def page_refusal(self, name: str) -> str | None:
        """Why `name` is neither served nor started now (the kill switch holds it, its record cannot be trusted, its
        grants cannot make its policy), or None."""
        ...

    def page_csp(self, name: str) -> str | None:
        """The Content-Security-Policy every page of `name` is served with, or None for the owner's own."""
        ...

    def is_store_installed(self, name: str) -> bool:
        """Whether `name` has an install record (one that cannot be trusted counts)."""
        ...


class KeeperRunner(Protocol):
    """What runs the keeper's loop: the panel's start asks for it in its own thread."""

    def start(self, run: Callable[[Any], None], stop: Any, name: str) -> None: ...


class PowerApprovals(Protocol):
    def load(self) -> dict[str, str]: ...

    def digest_of(self, name: str) -> str | None: ...

    def approve(self, name: str, digest: str) -> None: ...

    def drop(self, names: Iterable[str]) -> bool: ...
