"""show: its MCP tool, `artifacts_show`. An adapter: it calls the handler and says the result."""

from __future__ import annotations

from pathlib import Path

from mcp import types

from ...domain.model import NotShowable
from ..tool_support import _NAME_ARG, text_result
from . import handler

TOOL = types.Tool(
    name="artifacts_show",
    description="Put an artifact in front of the user in the ECH0 canvas.",
    inputSchema={"type": "object", "properties": {"name": _NAME_ARG}, "required": ["name"]},
    annotations=types.ToolAnnotations(
        title="Show an artifact in the Canvas", readOnlyHint=False, destructiveHint=False,
        idempotentHint=True, openWorldHint=False,
    ),
)


def run(name: str, folder: Path, canvas: Path) -> types.CallToolResult:
    try:
        shown = handler.show_in_canvas(folder, canvas, name)
    except NotShowable as err:
        if err.reason == "no_entry_page":
            return text_result(
                f"The canvas cannot show '{name}' yet: it has no entry page (index.html) and no file the "
                "built-in viewer shows (an image, Markdown, a PDF, a video or a text file).",
                error=True,
            )
        return text_result(f"The canvas does not show {err.suffix} files; they open apart from the panel.", error=True)
    if shown is None:
        return text_result(f"No existe el artifact '{name[:120]}'. Mira los que hay con `artifacts` (action list).", error=True)
    if shown.kind == "folder":
        return text_result(f"Done: {name} is in the canvas.")
    return text_result(f"Done: {shown.name} is in the canvas.")
