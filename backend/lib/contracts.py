"""A provider's refusal with the HTTP status the panel answered before (kernel/contracts.py `refused`, copied).

A `Refused` is `ech0_plugin`'s: raised from a provided operation it answers the wire's `refused`; the `status` and
`details` it carries are what artifacts' own HTTP routes answer with."""

from __future__ import annotations

from ech0_plugin.errors import Refused

ARTIFACTS = ("nix.artifacts", 1)


def refused(message: str, status: int = 400, details: dict | None = None) -> Refused:
    """A refusal with its status and the plain data it carries (`details`, never a key named "error")."""
    err = Refused(message)
    err.status = status  # type: ignore[attr-defined]
    err.details = {k: v for k, v in (details or {}).items() if k != "error"}  # type: ignore[attr-defined]
    return err
