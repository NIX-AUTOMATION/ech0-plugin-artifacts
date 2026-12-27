"""serve_status: which artifacts run and what they printed.

The listing is every app's row as the manager gives it, decorated with its addresses and its power by the caller
(`with_urls`: that is the panel's composition of publishing, artifacts and the keeper); the logs are the last lines of
its log. Both are the owner's panel and the agent's `serve_status` tool."""

from __future__ import annotations

from collections.abc import Callable

from ...domain.model import RunStatus


def listing(apps, with_urls: Callable[[dict], dict]) -> list[dict]:
    """Every app (the manager's listing, sorted by name), each row decorated by `with_urls`."""
    return [with_urls(RunStatus.from_row(row).to_row()) for row in apps.list_apps()]


def logs(apps, name, lines) -> str:
    """The last `lines` lines of the app's log (at most 400); ValueError for a name that is no app."""
    return apps.logs(name, lines)
