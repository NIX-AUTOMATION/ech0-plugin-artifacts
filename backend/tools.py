"""The artifact tools of the canvas, as the MCP catalogue lists them: `artifacts` (folder, list, history, export),
`artifacts_show`, `artifacts_delete`, `artifacts_create` and `artifacts_write`.

Each is a use case in `features/<use case>/` (its `tool.py` declares it and says its result); this is the hub:
it lists them in the catalogue's order, checks the call (`action`, `name`) and hands it to the use case.

A loose artifact is a file, and the agent already writes files (`write`): these tools tell it where to write them,
what is there and how to put one in front of the user. Publishing is not here either: the user decides it in the
panel.

`ejecutar`, `llamar`, `instruccion` and `CAMPOS` keep their names: the core's tests of these tools
(src/ech0/contexts/artifacts) read them (plan-refactor-98/KEPT-SPANISH.md).

Folder artifacts (store.py) are the exception: `artifacts_create` makes one from the ECH0 template and
`artifacts_write` changes it, one git commit per call, so `artifacts` (action history) can list what changed.
"""

from __future__ import annotations

from pathlib import Path

from mcp import types

from .features.browse import tool as browse_tool
from .features.create import tool as create_tool
from .features.delete import tool as delete_tool
from .features.export import tool as export_tool
from .features.history import tool as history_tool
from .features.show import tool as show_tool
from .features.write import tool as write_tool
from .features.tool_support import text_result

ACTIONS = ("folder", "list", "history", "export", "show", "delete", "create", "write")

# One tool per class of effect (the Claude and ChatGPT directories refuse a
# tool that both reads and deletes): `artifacts` reads, `artifacts_show`
# changes what the panel shows, `artifacts_delete` deletes, `artifacts_create`
# creates and `artifacts_write` changes files. Inside it is the same `llamar`,
# with the matching action.
# The one exception, Hector's decision, `ech0_view`, is UI's (nix-ui) since 1.2.0.
_ACTIONS_OF = {
    "artifacts": ("folder", "list", "history", "export"),
    "artifacts_show": ("show",),
    "artifacts_delete": ("delete",),
    "artifacts_create": ("create",),
    "artifacts_write": ("write",),
}

TOOLS = [
    browse_tool.TOOL,
    show_tool.TOOL,
    delete_tool.TOOL,
    create_tool.TOOL,
    write_tool.TOOL,
]

# The arguments each one declares: the server refuses any other.
CAMPOS = {t.name: frozenset(t.input_schema["properties"]) for t in TOOLS}


def instruccion() -> str:
    """The line the agent reads when it connects: without it the agent does not know the Canvas exists. The folder is
    NOT here (it would tell the user's name and the disk's layout in every conversation): it is asked with
    `artifacts` (folder)."""
    return (
        "Canvas: the files in ECH0's artifacts folder (`artifacts`, action folder) show up in ECH0's canvas; "
        "`artifacts_create` and `artifacts_write` make and change a folder artifact with its own history, "
        "`artifacts_show` puts one in front of the user and `serve` runs an app that keeps running. "
        "Publishing artifacts and apps is the user's own step in ECH0's panel, after ECH0 checks them "
        "for secrets and personal data."
    )


def instruccion_panel() -> str:
    """2.6.0: the line that tells the agent an artifact beside the chat may ask to see or use things (its own line:
    the Canvas's stays word for word as 0.35.0 said it)."""
    return (
        "Artifacts beside the chat: a folder artifact open beside the chat may ask in its artifact.json for "
        '`"panel": {"wants": ["conversation.read", "topic.read", "agent.status", "files.read"], "tools": [tool names], '
        '"hosts": [exact internet names], "suggest": true}` and talk to ECH0 with `<script src="/.ech0/panel.js">` '
        "(`await ECH0Panel.connect()`); its scripts then load only from its own files. Asking grants nothing: "
        "the user decides in the chat. A tool that does more than read asks the user each time; `chat.suggest` only "
        "fills the message box."
    )


def instruccion_graphite() -> str:
    """2.12.0: the line that tells the agent a folder artifact can use ECH0's Graphite, follow it or pin it, and carry
    it frozen when exported."""
    return (
        "Graphite in artifacts: a folder artifact's artifact.json may say "
        '`"graphite": {"use": true, "version": "latest"}` (or a version like "0.14.16" to pin it); its pages then link '
        "`/.ech0/graphite/graphite.css` (tokens and base styles in `@layer graphite`, so the page's own CSS wins) and, "
        'for gr-* components, `<script src="/.ech0/graphite/graphite.js" defer>`. latest follows ECH0\'s Graphite '
        "updates with no edit. `artifacts` (action export) makes a copy with that Graphite frozen inside, which opens "
        "without ECH0."
    )


def ejecutar(name: str, arguments: dict, root: Path, canvas: Path,
             owner: str | None = None, held=None) -> types.CallToolResult:
    """One of the artifact tools: its action, or its only one, to `llamar`.
    `owner`: the account's slug, which caps a new artifact's name
    (artifact_store.flat_cap); None without an account. `held(name)`: whether
    a deleted artifact's public or private choice still holds the name (nix-publish)."""
    actions = _ACTIONS_OF.get(name)
    if actions is None:
        return text_result(f"Unknown action: {name}", error=True)
    if len(actions) == 1:
        action = actions[0]
    else:
        action = arguments.get("action")
        if action not in actions:
            return text_result(f"action tiene que ser {' o '.join(actions)}.", error=True)
    return llamar({**arguments, "action": action}, root, canvas, owner, held)


def llamar(arguments: dict, root: Path, canvas: Path, owner: str | None = None,
           held=None) -> types.CallToolResult:
    action = arguments.get("action")
    if action not in ACTIONS:
        return text_result(f"action tiene que ser {', '.join(ACTIONS)}.", error=True)
    if action == "folder":
        return browse_tool.folder(root)
    if action == "list":
        return browse_tool.list_all(root)
    name = arguments.get("name")
    if not isinstance(name, str) or not name:
        return text_result("Falta `name`: el nombre del archivo del artifact.", error=True)
    if action in ("history", "export", "create", "write"):
        if action == "history":
            return history_tool.run(arguments, name, root)
        if action == "export":
            return export_tool.run(name, root)
        if action == "create":
            return create_tool.run(arguments, name, root, owner, held)
        return write_tool.run(arguments, name, root)
    if action == "show":
        return show_tool.run(name, root, canvas)
    return delete_tool.run(name, root)


def call(name: str, arguments: dict, folder, canvas, owner, held) -> types.CallToolResult:
    """One artifact tool, with the artifacts folder, the canvas file, the account's slug (or None) and `held`, read
    at each call."""
    return ejecutar(name, arguments, folder(), canvas(), owner=owner(), held=held)
