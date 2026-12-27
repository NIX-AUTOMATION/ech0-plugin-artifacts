"""serve: an artifact that runs is started, stopped or restarted.

The agent asks through the `serve` tool (the panel runs it: `POST /apps/agent`, `agent_request`), the owner from the
panel (`POST /apps/<name>/{start,stop,remove}`, `panel_action`). Publishing it is not here: only the owner does that,
in the panel. The journal says what was done, in the words the owner reads; a failure is the caller's to say
(ValueError: the name or the keys, OSError: the system)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from ...domain import rules
from ...domain.model import RunStatus
from . import remove as remove_handler
from . import status as status_handler

Journal = Callable[[str, str], None]


@dataclass(frozen=True)
class Removed:
    """The panel removed the app."""


@dataclass(frozen=True)
class Unknown:
    """The panel was asked an action it does not know."""


def start(apps, name, body: Mapping, journal: Journal) -> RunStatus:
    """Start (or start again) `name` with what the body says; without a command, the one it had."""
    status = RunStatus.from_row(apps.start(name, body.get("command"), body.get("cwd"), body.get("port"), body.get("strip_prefix")))
    journal("apps", f"{name} arrancada: {status.spec.command[:160]}")
    return status


def stop(apps, name, journal: Journal, by_panel: bool = False) -> RunStatus:
    """Stop `name` and hold it: no power mode starts it until someone starts it again."""
    status = RunStatus.from_row(apps.stop(name))
    journal("apps", f"{name} parada" + (" desde el panel" if by_panel else ""))
    return status


def restart(apps, name, journal: Journal) -> RunStatus:
    status = RunStatus.from_row(apps.restart(name))
    journal("apps", f"{name} reiniciada")
    return status


def start_from_panel(apps, name, journal: Journal) -> RunStatus:
    """The panel's Start: the app starts again as it was recorded."""
    status = RunStatus.from_row(apps.restart(name))
    journal("apps", f"{name} arrancada desde el panel")
    return status


def agent_request(apps, approvals, body: Mapping, list_all: Callable[[], list], with_urls: Callable[[dict], dict],
                  journal: Journal) -> dict:
    """What the agent's three tools ask (`serve`, `serve_status`, `serve_remove`), by `action`; publishing is not among them.
    Answers `{"apps": [...]}`, `{"app": row}`, `{"removed": name}`, `{"name", "logs"}` or `{"error": ...}`."""
    action = body.get("action")
    name = body.get("name")
    try:
        if action == "list":
            return {"apps": list_all()}
        if action == "start":
            status = start(apps, name, body, journal)
        elif action == "stop":
            status = stop(apps, name, journal)
        elif action == "restart":
            status = restart(apps, name, journal)
        elif action == "remove":
            remove_handler.remove(apps, approvals, name, journal)
            return {"removed": name}
        elif action == "logs":
            return {"name": name, "logs": status_handler.logs(apps, name, body.get("lines") or 100)}
        else:
            return {"error": "action tiene que ser start, stop, restart, remove, list o logs"}
    except (ValueError, TypeError) as err:
        return {"error": str(err)}
    except OSError as err:
        return {"error": f"no pude: {err}"}
    return {"app": with_urls(status.to_row())}


def panel_action(apps, approvals, name, action, journal: Journal) -> RunStatus | Removed | Unknown:
    """What the owner decides in the panel for an app: `start`, `stop` or `remove`. ValueError and OSError are the caller's to say."""
    if action == "start":
        return start_from_panel(apps, name, journal)
    if action == "stop":
        return stop(apps, name, journal, by_panel=True)
    if action == "remove":
        remove_handler.remove(apps, approvals, name, journal, by_panel=True)
        return Removed()
    return Unknown()


def folder_of(name, folder: Callable[[str], object]):
    """The folder the owner's "show in the file manager" opens for an app: the review's folder for `name`, or None for a name that is no app's."""
    return folder(name) if rules.NOMBRE.match(name) else None
