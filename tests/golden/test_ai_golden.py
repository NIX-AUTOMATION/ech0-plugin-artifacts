"""The AI's artifact tools against 0.35.0's golden (tests/golden/artifacts_ai.json at f34e5974, copied here as
artifacts_ai_0350.json): names, descriptions, schemas, annotations and the canvas instruction as the plugin gives
them through `nix.tools` v1, and the same sixteen calls with their answers.

What may differ, and why (written, never silent):
- the shape on the wire: 0.35.0's MCP server listed `title` (null) and annotations in snake_case; `nix.tools` v1
  carries the same fields under its own names. Name, description, input schema and the five annotation values are
  compared one by one.
- a call's answer is compared as its text and whether it is an error (`nix.tools` v1 `call`: `{"text", "is_error"}`),
  0.35.0's content blocks joined the same way.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from ech0_plugin.testing import Harness

from golden.test_contract_golden import _peers, home  # noqa: F401  (0.35.0's panel_home, pre-migrated)

PLUGIN = Path(__file__).resolve().parents[2]
GOLDEN = json.loads((Path(__file__).parent / "artifacts_ai_0350.json").read_text(encoding="utf-8"))
_HEX40 = re.compile(r"\b[0-9a-f]{40}\b|\b[0-9a-f]{12}\b")
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?")
_CLOCK = re.compile(r'("(?:modified|time|at)": )[0-9]+(?:\.[0-9]+)?')
_ANNOTATIONS = {"title": "title", "readOnlyHint": "read_only_hint", "destructiveHint": "destructive_hint",
                "idempotentHint": "idempotent_hint", "openWorldHint": "open_world_hint"}


def _snake(annotations: dict | None) -> dict:
    found = dict(annotations or {})
    return {_ANNOTATIONS.get(k, k): v for k, v in found.items()}


@pytest.fixture
def started(home):  # noqa: F811
    with Harness(PLUGIN, peers=_peers(), home=home, mode="thread", start_timeout=90.0).start() as h:
        yield h, home


def test_the_tools_are_described_as_0350_did(started):
    h, _home = started
    listed = {t["name"]: t for t in h.tools()}
    assert sorted(listed) == sorted(GOLDEN["order"])
    moved = []
    for was in GOLDEN["tools"]:
        now = listed[was["name"]]
        got = {"description": now.get("description"), "inputSchema": now.get("inputSchema") or now.get("input_schema"),
               "annotations": _snake(now.get("annotations"))}
        want = {"description": was["description"], "inputSchema": was["inputSchema"],
                "annotations": {k: v for k, v in (was.get("annotations") or {}).items() if v is not None}}
        got["annotations"] = {k: v for k, v in got["annotations"].items() if v is not None}
        for key in want:
            if got[key] != want[key]:
                moved.append(f"{was['name']}.{key}: {json.dumps(got[key], ensure_ascii=False)[:300]}\n   0.35.0 "
                             f"{json.dumps(want[key], ensure_ascii=False)[:300]}")
    assert not moved, "\n".join(moved)
    assert GOLDEN["canvas_instruction"] in h.instructions()


def _plain(text: str, home: Path) -> str:
    text = text.replace(str(home.resolve()), "<home>").replace(str(home), "<home>")
    text = _HEX40.sub("<commit>", text)
    text = _CLOCK.sub(lambda m: m.group(1) + '"<clock>"', text)
    return _TIME.sub("<time>", text)


def test_the_tools_answer_as_0350_did(started):
    h, home = started
    moved = []
    for call in GOLDEN["calls"]:
        answer = h.call_tool(call["tool"], call["arguments"])
        text = _plain(answer.get("text") or "", home)
        want = "".join(block.get("text", "") for block in call["content"] if block.get("type") == "text")
        want_error = bool(call.get("is_error") or call.get("isError"))
        if (text, bool(answer.get("is_error"))) != (want, want_error):
            moved.append(f"{call['tool']} {json.dumps(call['arguments'])[:120]}: {bool(answer.get('is_error'))} "
                         f"{text[:300]!r}\n   0.35.0 {want_error} {want[:300]!r}")
    assert not moved, "\n".join(moved)
