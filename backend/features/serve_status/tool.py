"""serve_status: the `serve_status` tool, which reads the web apps ECH0 runs (`list`, `logs`)."""

from mcp import types

from ..tool_support import _APP_NAME_ARG

TOOL = types.Tool(
        name="serve_status",
        description=(
            "Read the web apps ECH0 runs on this computer. action list: every app with its "
            "state, port, path and whether the user published it. action logs: the latest lines "
            "an app printed (name, optional lines)."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "logs"]},
                "name": _APP_NAME_ARG,
                "lines": {"type": "integer", "description": "How many log lines (logs). Default 100"},
            },
            "required": ["action"],
        },
        annotations=types.ToolAnnotations(
            title="List web apps and logs", readOnlyHint=True, destructiveHint=False,
            idempotentHint=True, openWorldHint=False,
        ),
    )
