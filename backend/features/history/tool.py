"""history: the `history` action of the `artifacts` tool (the tool itself is `features/browse`). An adapter."""

from __future__ import annotations

import json
from pathlib import Path

from mcp import types

from ..tool_support import text_result
from . import handler


def run(arguments: dict, name: str, root: Path) -> types.CallToolResult:
    try:
        log = handler.artifact_history(root, name, arguments.get("limit", 20))
    except ValueError as err:
        return text_result(str(err), error=True)
    return text_result(json.dumps([v.to_dict() for v in log], ensure_ascii=False, indent=2))
