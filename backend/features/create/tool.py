"""create: its MCP tool, `artifacts_create`. An adapter: it calls the handler and says the result."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from mcp import types

from ...domain import graphite
from ...domain.model import NameHeld
from ..tool_support import _SLUG_ARG, text_result
from . import handler

# latest, off or a version (domain/graphite.py VERSION).
GRAPHITE_PATTERN = rf"^(?:{graphite.LATEST}|{graphite.OFF}|{graphite.VERSION.pattern})$"

TOOL = types.Tool(
    name="artifacts_create",
    description=(
        "Create an ECH0 folder artifact: a folder with its manifest (artifact.json) and its own "
        "git history (one first commit). Its index.html is a blank "
        "Graphite base: ECH0's colours, type and measures for day and night, a clear background "
        "beside the chat and an empty <main> to fill with `artifacts_write` (keep its <head>). "
        "`graphite` (default latest) is its switch, kept in artifact.json as "
        '`"graphite": {"use": true, "version": "latest"}`: the page links '
        "/.ech0/graphite/graphite.css, Graphite's tokens and base styles served by ECH0 in "
        "`@layer graphite`, so your own CSS always wins. latest follows ECH0's Graphite; a "
        "version like 0.14.16 stays pinned (edit artifact.json, not the link). For gr-* "
        'components add `<script src="/.ech0/graphite/graphite.js" defer>`. off: the page '
        "carries its own styles, needing nothing from ECH0. `artifacts` action export freezes "
        "the Graphite in use inside the copy. `language`: es or en. "
        "A name a deleted artifact still holds (until the panel's next start) is refused."
    ),
    inputSchema={
        "type": "object",
        "properties": {
            "name": _SLUG_ARG,
            "title": {"type": "string", "description": "What the page is called, 1 to 80 characters"},
            "language": {"type": "string", "enum": ["es", "en"],
                         "description": "The user's language, for the page's lang: es or en (default es)"},
            "graphite": {"type": "string", "pattern": GRAPHITE_PATTERN,
                         "description": "ECH0's Graphite: latest (default), a pinned version like 0.14.16, or off"},
        },
        "required": ["name", "title"],
    },
    annotations=types.ToolAnnotations(
        title="Create an ECH0 artifact", readOnlyHint=False, destructiveHint=False,
        idempotentHint=False, openWorldHint=False,
    ),
)


def run(arguments: dict, name: str, root: Path, owner: str | None,
        held: Callable[[str], bool] | None) -> types.CallToolResult:
    try:
        choice = graphite.choice_from_word(arguments.get("graphite"))
        made = handler.create_artifact(root, name, arguments.get("title"), owner, held,
                                       lang="en" if arguments.get("language") == "en" else "es", graphite=choice)
    except NameHeld:
        return text_result(
            f"The name '{name[:80]}' is still held by a deleted artifact's public or private "
            "choice (until the panel's next start): pick another name.",
            error=True,
        )
    except ValueError as err:
        return text_result(str(err), error=True)
    if not choice.use:
        how = "its styles inline (Graphite off)"
    elif choice.pinned:
        how = f"ECH0's Graphite pinned to {choice.version}"
    else:
        how = "ECH0's Graphite, following its updates"
    return text_result(
        f"Created {made.name}, a blank Graphite page with {how} (commit {made.sha[:12]}). "
        f"Fill its <main> with `artifacts_write` and show it with `artifacts_show`."
    )
