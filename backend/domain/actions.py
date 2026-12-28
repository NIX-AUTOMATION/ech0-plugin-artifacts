"""An artifact's actions (plan-panel-ia step 4, Hector 28-dec-2026): what a folder artifact lets the AI do inside it.

Two halves, both industry shapes, no ECH0-only API:
- its page registers each action with WebMCP (`document.modelContext.registerTool({name, description, inputSchema,
  execute, annotations: {readOnlyHint}})`; /.ech0/panel.js supplies `document.modelContext` where the browser lacks
  it), so the action runs the page's own code;
- its artifact.json lists the same actions under `actions`, so the AI finds them while the artifact is closed:
  `[{"name", "description", "inputSchema"?, "readOnly"?, "needs_screen"?}]`.

Only an action listed here runs: a name the page registers without listing it is never offered to the AI. Pure.
"""

from __future__ import annotations

import json
import re

ACTION_NAME = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
ACTIONS_MOST = 16
DESCRIPTION_MOST = 1024
SCHEMA_BYTES_MOST = 8192
KEYS = ("name", "description", "inputSchema", "readOnly", "needs_screen")
TOOL_NAME_MOST = 40  # the SDK's limit for a plugin's tool name (ech0_plugin nix.TOOL_NAME)
EMPTY_SCHEMA = {"type": "object", "properties": {}}


def actions_error(value: object) -> str | None:
    """Why a manifest's `actions` is not valid, or None. Never raises."""
    if not isinstance(value, list):
        return "actions must be a list"
    if len(value) > ACTIONS_MOST:
        return f"an artifact lists at most {ACTIONS_MOST} actions"
    seen: set[str] = set()
    for one in value:
        if not isinstance(one, dict):
            return "each action is an object"
        unknown = sorted(set(one) - set(KEYS))
        if unknown:
            return f"unknown action keys: {', '.join(str(k) for k in unknown)[:120]}"
        name = one.get("name")
        if not isinstance(name, str) or not ACTION_NAME.match(name):
            return "an action's name is a lowercase letter, then a-z 0-9 _, at most 24"
        if "__" in name:
            return "an action's name has no __"
        if name in seen:
            return f"action {name} is listed twice"
        seen.add(name)
        description = one.get("description")
        if not isinstance(description, str) or not description.strip() or len(description) > DESCRIPTION_MOST:
            return f"action {name}: a description of 1 to {DESCRIPTION_MOST} characters"
        schema = one.get("inputSchema", EMPTY_SCHEMA)
        if not isinstance(schema, dict) or schema.get("type") != "object":
            return f"action {name}: inputSchema is an object schema ({{\"type\": \"object\", ...}})"
        try:
            if len(json.dumps(schema)) > SCHEMA_BYTES_MOST:
                return f"action {name}: inputSchema is at most {SCHEMA_BYTES_MOST} bytes"
        except (TypeError, ValueError):
            return f"action {name}: inputSchema is plain JSON"
        for flag in ("readOnly", "needs_screen"):
            if flag in one and not isinstance(one[flag], bool):
                return f"action {name}: {flag} is true or false"
    return None


def actions_of(manifest: object) -> list[dict]:
    """The manifest's actions, each with every key filled in (needs_screen defaults to true: the person sees what the
    AI does); [] when there are none or they are not valid."""
    if not isinstance(manifest, dict) or actions_error(manifest.get("actions", [])) is not None:
        return []
    return [{"name": a["name"], "description": a["description"].strip(),
             "inputSchema": json.loads(json.dumps(a.get("inputSchema", EMPTY_SCHEMA))),
             "readOnly": a.get("readOnly", False), "needs_screen": a.get("needs_screen", True)}
            for a in manifest.get("actions", [])]


def tool_name(slug: str, action: str) -> str | None:
    """The AI's name for `action` of the artifact `slug` (<slug>_<action>, the door then puts the plugin's prefix
    before it), or None when it would not fit the SDK's rule (a-z first, a-z 0-9 _, at most 40, no __)."""
    base = re.sub(r"[^a-z0-9]+", "_", slug.lower()).strip("_")
    name = re.sub(r"_+", "_", f"{base}_{action}")
    if not name or not name[0].isalpha():
        name = "a_" + name
    return name if len(name) <= TOOL_NAME_MOST and "__" not in name else None
