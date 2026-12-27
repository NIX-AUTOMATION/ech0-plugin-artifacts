"""write: its MCP tool, `artifacts_write`. An adapter: it calls the handler and says the result."""

from __future__ import annotations

from pathlib import Path

from mcp import types

from ..tool_support import _SLUG_ARG, text_result
from . import handler

TOOL = types.Tool(
    name="artifacts_write",
    description=(
        "Change files of an ECH0 folder artifact as one change: one git commit per call, "
        "with `message` saying what changed. `files`: 1 to 50 items, each {path, content} "
        "to write (UTF-8, at most 1 MiB, 5 MiB in all) or {path, delete: true}. Paths are "
        "relative, with no part starting with a dot. A call that changes nothing makes no commit."
    ),
    inputSchema={
        "type": "object",
        "properties": {
            "name": _SLUG_ARG,
            "files": {
                "type": "array",
                "minItems": 1,
                "maxItems": 50,
                "items": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                        "delete": {"type": "boolean"},
                    },
                    "required": ["path"],
                },
            },
            "message": {"type": "string", "description": "What changed, 1 to 200 characters"},
        },
        "required": ["name", "files", "message"],
    },
    annotations=types.ToolAnnotations(
        title="Change an ECH0 artifact", readOnlyHint=False, destructiveHint=True,
        idempotentHint=False, openWorldHint=False,
    ),
)


def run(arguments: dict, name: str, root: Path) -> types.CallToolResult:
    try:
        sha = handler.write_files(root, name, arguments.get("files"), arguments.get("message"))
    except ValueError as err:
        return text_result(str(err), error=True)
    if sha is None:
        return text_result(f"Nothing changed in {name}: no commit.")
    return text_result(f"Committed {sha[:12]} in {name}.")
