"""What the artifact tools share: the arguments two or more of them take, and how they answer. Moved from the
old `canvas_tools.py`; the tools are in `features/<use case>/tool.py` and the catalogue's hub is `tools.py`."""

from __future__ import annotations

from mcp import types

_NAME_ARG = {
    "type": "string",
    "description": "The artifact's file name (e.g. report.html) or an ECH0 folder artifact's name (e.g. sales-board)",
}
_SLUG_ARG = {
    "type": "string",
    "description": ("The folder artifact's name: lowercase letters, digits and single hyphens, 1 to 63 "
                    "characters; with an account, at most 61 minus the account name's length, so that "
                    "<account>--<name> fits one web address label"),
}
# A web app's name (serve_status, serve_remove).
_APP_NAME_ARG = {"type": "string", "description": "The app's name and path: /app/<name>/"}


def text_result(message: str, error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=message)], is_error=error)
