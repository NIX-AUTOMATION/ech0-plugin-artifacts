"""delete: its MCP tool, `artifacts_delete`. An adapter: it calls the handler and says the result."""

from __future__ import annotations

from pathlib import Path

from mcp import types

from ..tool_support import _NAME_ARG, text_result
from . import handler

TOOL = types.Tool(
    name="artifacts_delete",
    description=(
        "Delete an artifact. A loose file goes for good and cannot be undone; an ECH0 folder "
        "artifact moves to the artifacts-trash folder with its history. If it was public, "
        "its public address stops answering. Its name stays taken until the panel's next start."
    ),
    inputSchema={"type": "object", "properties": {"name": _NAME_ARG}, "required": ["name"]},
    annotations=types.ToolAnnotations(
        title="Delete a Canvas artifact", readOnlyHint=False, destructiveHint=True,
        idempotentHint=True, openWorldHint=False,
    ),
)


def run(name: str, folder: Path) -> types.CallToolResult:
    try:
        deleted = handler.delete_artifact(folder, name)
    except ValueError as err:  # a store package: read-only to the artifact tools
        return text_result(str(err), error=True)
    if deleted is None:
        return text_result(f"No existe el artifact '{name[:120]}'. Mira los que hay con `artifacts` (action list).", error=True)
    if deleted.kind == "folder":
        return text_result(f"Moved {name} to artifacts-trash, with its history.")
    return text_result(f"Borrado: {deleted.name}.")
