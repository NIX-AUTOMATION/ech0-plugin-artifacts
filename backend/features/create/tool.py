"""create: its MCP tool, `artifacts_create`. An adapter: it calls the handler and says the result."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from mcp import types

from ...domain.model import NameHeld
from ..tool_support import _SLUG_ARG, text_result
from . import handler

TOOL = types.Tool(
    name="artifacts_create",
    description=(
        "Create an ECH0 folder artifact: a folder in the artifacts folder, born from the ECH0 "
        "template, with its manifest (artifact.json) and its own git history (one first "
        "commit); its first page is in `language` (es or en). `artifacts_write` changes it. "
        "A name a deleted artifact still holds (until the panel's next start) is refused."
    ),
    inputSchema={
        "type": "object",
        "properties": {
            "name": _SLUG_ARG,
            "title": {"type": "string", "description": "What the page is called, 1 to 80 characters"},
            "language": {"type": "string", "enum": ["es", "en"],
                         "description": "The user's language, for the page's first words: es or en (default es)"},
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
        made = handler.create_artifact(root, name, arguments.get("title"), owner, held,
                                       lang="en" if arguments.get("language") == "en" else "es")
    except NameHeld:
        return text_result(
            f"The name '{name[:80]}' is still held by a deleted artifact's public or private "
            "choice (until the panel's next start): pick another name.",
            error=True,
        )
    except ValueError as err:
        return text_result(str(err), error=True)
    return text_result(
        f"Created {made.name} from the ECH0 template (commit {made.sha[:12]}). "
        f"Change it with `artifacts_write` and show it with `artifacts_show`."
    )
