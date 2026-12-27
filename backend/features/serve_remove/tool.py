"""serve_remove: the `serve_remove` tool, which stops a web app and removes it from ECH0 with its log."""

from mcp import types

from ..tool_support import _APP_NAME_ARG

TOOL = types.Tool(
        name="serve_remove",
        description=(
            "Stop a web app and remove it from ECH0 with its log. Its files on disk stay; "
            "if it was published, its link stops working."
        ),
        inputSchema={"type": "object", "properties": {"name": _APP_NAME_ARG}, "required": ["name"]},
        annotations=types.ToolAnnotations(
            title="Remove a web app", readOnlyHint=False, destructiveHint=True,
            idempotentHint=True, openWorldHint=False,
        ),
    )
