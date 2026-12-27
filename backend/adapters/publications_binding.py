"""Where the migration and its rollback reach the public/private registry: nix-publish's, through
`peers.Publications` (bound by plugin.py when the plugin starts). The registry is never opened here: nix-publish is its
only writer. Unbound (a script, a test that did not bind one) it raises OSError, which the migration reads as a
registry it cannot read: nothing is written."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

_factory: Callable[[Path], Any] | None = None


def bind(factory: Callable[[Path], Any] | None) -> None:
    """`factory(path of visibility.json)` gives the registry handle (`known`, `entries`, `drop`, `adopt_public`,
    `restore`); None unbinds."""
    global _factory
    _factory = factory


def open_publications(path: Path) -> Any:
    if _factory is None:
        raise OSError("the public/private registry is not reachable (nix-publish is not bound)")
    return _factory(Path(path))
