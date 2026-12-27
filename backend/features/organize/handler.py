"""organize: the owner's own order of the artifacts. Some are pinned on top; some sit in a group, like a folder.

Metadata only: no file moves, and an artifact's name, address and history stay as they are. The rules are
domain/organization.py's; the registry (`store`: snapshot, change, forget) is what app/ opened
(api.open_organization, adapters/files/organization.py). Every use case is told which artifacts exist now (`names`),
so a name that is gone is never pinned or grouped and drops out at the next write. Who may change it is the contract
route's business (the owner, as every artifacts write).
"""

from __future__ import annotations

import secrets
from collections.abc import Iterable
from typing import Any

from ...domain import organization as rules

decorate = rules.decorate


def _known(names: Iterable[str], name: str) -> set[str]:
    existing = set(names)
    if name not in existing:
        raise LookupError("no existe ese artifact")
    return existing


def snapshot(store: Any, names: Iterable[str]) -> dict:
    return store.snapshot(names)


def groups(store: Any, names: Iterable[str]) -> list[dict]:
    return rules.listing(store.snapshot(names))


def pin(store: Any, names: Iterable[str], name: str, on: bool) -> None:
    existing = _known(names, name)
    store.change(existing, lambda data: rules.pin(data, name, on))


def set_group(store: Any, names: Iterable[str], name: str, group_id: str | None) -> None:
    existing = _known(names, name)
    store.change(existing, lambda data: rules.set_group(data, name, group_id))


def create_group(store: Any, names: Iterable[str], raw_name: object) -> dict:
    rules.group_name(raw_name)  # a bad name is refused before the registry is read
    group_id = "g" + secrets.token_hex(6)
    return store.change(names, lambda data: rules.create_group(data, raw_name, group_id))


def rename_group(store: Any, names: Iterable[str], group_id: object, raw_name: object) -> dict:
    rules.group_name(raw_name)
    return store.change(names, lambda data: rules.rename_group(data, group_id, raw_name))


def delete_group(store: Any, names: Iterable[str], group_id: object) -> None:
    store.change(names, lambda data: rules.delete_group(data, group_id))
