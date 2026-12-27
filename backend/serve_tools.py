"""The tools `serve`, `serve_status` and `serve_remove`: the agent starts a web app and the Canvas shows it.

Three and not one because the Claude and ChatGPT directories ask for one class of effect per tool: `serve_status`
only reads (the list and the logs), `serve` starts, stops and restarts, and `serve_remove` takes the app off the list
with its log.

Artefactos runs the apps in its own process (the runner, adapters/runner/runs.py), so they survive the MCP server being
turned off and on; these tools hand the request to it directly (engine.Engine._apps_agente).
"""

from __future__ import annotations

import json

from mcp import types

from collections.abc import Callable
from .features.serve.tool import DESCRIPCION, ESQUEMA, TOOL as _SERVE  # noqa: F401 - the core's tests read them here
from .features.serve_remove.tool import TOOL as _REMOVE
from .features.serve_status.tool import TOOL as _STATUS
from .features.tool_support import text_result

TOOLS = [_SERVE, _STATUS, _REMOVE]


# What each one accepts, and the actions that are its own.
FIELDS = {t.name: frozenset(t.input_schema["properties"]) for t in TOOLS}
_ACTIONS = {"serve": ("start", "stop", "restart"), "serve_status": ("list", "logs"), "serve_remove": ("remove",)}
# What the panel reads in the body (apps.py), of the three together.
_BODY_FIELDS = frozenset().union(*FIELDS.values()) | {"action"}


def llamar(arguments: dict, ask: Callable[[dict], dict], nombre: str = "serve") -> types.CallToolResult:
    """Hands the request to the runner (`ask(body)`, what `nix.artifacts` apps.agent answers) and returns what it
    says, as JSON. `nombre` is the tool that was called: it sets which actions count (`serve_remove` has no
    `action`: it is `remove`)."""
    actions = _ACTIONS.get(nombre)
    if actions is None:
        return text_result(f"Unknown action: {nombre}", error=True)
    body = {k: v for k, v in arguments.items() if k in _BODY_FIELDS}
    if len(actions) == 1:
        body["action"] = actions[0]
    if body.get("action") not in actions:
        return text_result(f"action tiene que ser {', '.join(actions[:-1])} o {actions[-1]}.", error=True)
    try:
        answer = ask(body)
    except (OSError, ValueError) as err:
        return text_result(str(err), error=True)
    if "error" in answer:
        return text_result(str(answer["error"]), error=True)
    if body["action"] == "logs":
        return text_result(answer.get("logs") or "(no output yet)")
    return text_result(json.dumps(answer, ensure_ascii=False, indent=2))
