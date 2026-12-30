"""export: the `artifacts` tool's action export. An adapter: it calls the handler and says the result."""

from __future__ import annotations

from pathlib import Path

from mcp import types

from ..tool_support import text_result
from . import handler


def run(name: str, root: Path) -> types.CallToolResult:
    try:
        folder, versions = handler.export_artifact(root, name)
    except (LookupError, ValueError) as err:
        return text_result(str(err), error=True)
    except OSError as err:
        return text_result(f"Could not export '{name[:80]}': {err}", error=True)
    inside = (f" with Graphite {', '.join(versions)} frozen inside" if versions
              else " (it uses no Graphite from ECH0)")
    return text_result(
        f"Exported {name} as it was last committed to {folder}{inside}. Its index.html opens in any browser "
        "without ECH0; share or keep the whole folder."
    )
