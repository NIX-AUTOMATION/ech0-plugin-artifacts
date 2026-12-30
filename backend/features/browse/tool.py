"""browse: its MCP tool, `artifacts`, with its actions folder and list (history is `features/history`, export
`features/export`). An adapter: it calls the handler and says the result."""

from __future__ import annotations

import json
from pathlib import Path

from mcp import types

from ..tool_support import _SLUG_ARG, text_result
from . import handler

TOOL = types.Tool(
    name="artifacts",
    description=(
        "Reads the ECH0 canvas, which shows the files in the artifacts folder (self-contained HTML "
        "pages, SVG, images, PDF). action folder: the folder's path, the file types it takes and "
        "the naming rules. action list: the artifacts there, with their public link if the user "
        "published one. action history (with `name`, optional `limit` 1-100): the commits of an "
        "ECH0 folder artifact, newest first. action export (with `name`): a standalone copy of a "
        "folder artifact as last committed, in the artifacts-exports folder, with the Graphite it "
        "uses frozen inside, so it opens in any browser without ECH0."
    ),
    inputSchema={
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["folder", "list", "history", "export"]},
            "name": _SLUG_ARG,
            "limit": {"type": "integer", "minimum": 1, "maximum": 100},
        },
        "required": ["action"],
    },
    annotations=types.ToolAnnotations(
        title="List Canvas artifacts", readOnlyHint=True, destructiveHint=False,
        idempotentHint=True, openWorldHint=False,
    ),
)


def folder(root: Path) -> types.CallToolResult:
    """action folder: where to write, the types and the naming rules."""
    tipos, visibles = handler.canvas_types()
    return text_result(json.dumps({
        "folder": str(root),
        "types": tipos,
        "shown_in_canvas": visibles,
        "names": (
            "loose files: letters, digits, dot, dash and underscore, no subfolders; "
            "ECH0 folder artifacts (artifacts_create): lowercase letters, digits and single "
            "hyphens, 1 to 63 characters (with an account, at most 61 minus the account name's "
            "length, so that <account>--<name> fits one web address label), one subfolder each"
        ),
    }, indent=2))


def list_all(root: Path) -> types.CallToolResult:
    """action list: the artifacts there."""
    found = handler.list_artifacts(root)
    return text_result(json.dumps([a.to_dict() for a in found], ensure_ascii=False, indent=2) if found else "No artifacts yet.")
