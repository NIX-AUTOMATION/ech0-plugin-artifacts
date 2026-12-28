"""The artifacts' actions (2.9.0, plan-panel-ia step 4): what artifact.json `actions` lists becomes the AI's tools,
and a call goes to the chat page and back."""

from __future__ import annotations

import json
import threading
import time

import pytest

from backend.domain import actions as rules
from backend.domain import rules as manifest_rules
from backend.features.actions import handler as actions_handler


class FakeCtx:
    def __init__(self):
        self.tools = {}
        self.stops = []

        class Log:
            def warning(self, *_a):
                pass

            def exception(self, *_a):
                pass

        self.log = Log()

    def add_tool(self, name, description, schema, handler, read_only=False, annotations=None):
        assert name not in self.tools
        self.tools[name] = {"description": description, "schema": schema, "handler": handler, "read_only": read_only}
        return lambda: self.tools.pop(name, None)

    def on_stop(self, fn):
        self.stops.append(fn)


TABLE = [{"name": "add_row", "description": "Add a row",
          "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}}}},
         {"name": "count_rows", "description": "Count the rows", "readOnly": True, "needs_screen": False}]


def _artifact(root, slug, actions):
    (root / slug).mkdir()
    (root / slug / "artifact.json").write_text(json.dumps({"name": slug, "title": slug, "actions": actions}))


def test_the_manifest_takes_actions_and_refuses_bad_ones():
    assert manifest_rules.manifest_error({"name": "t", "title": "T", "actions": TABLE}, "t") is None
    assert "name" in manifest_rules.manifest_error({"name": "t", "title": "T", "actions": [{"name": "Bad", "description": "x"}]}, "t")
    assert "unknown" in manifest_rules.manifest_error({"name": "t", "title": "T", "actions": [{"name": "a", "description": "x", "run": 1}]}, "t")
    assert rules.actions_of({"actions": TABLE})[1] == {"name": "count_rows", "description": "Count the rows",
                                                       "inputSchema": rules.EMPTY_SCHEMA, "readOnly": True, "needs_screen": False}


def test_tool_names_fit_the_sdk_rule():
    assert rules.tool_name("ventas-demo", "add_row") == "ventas_demo_add_row"
    assert rules.tool_name("2024", "x") == "a_2024_x"
    assert rules.tool_name("a" * 40, "x") is None


def test_listed_actions_come_and_go_as_tools(tmp_path):
    ctx = FakeCtx()
    acts = actions_handler.Actions(ctx, lambda: tmp_path)
    _artifact(tmp_path, "ventas", TABLE)
    acts.rescan()
    assert set(ctx.tools) == {"ventas_add_row", "ventas_count_rows"}
    assert ctx.tools["ventas_count_rows"]["read_only"] is True
    _artifact(tmp_path, "otra", [{"name": "go", "description": "Go"}])
    (tmp_path / "ventas" / "artifact.json").write_text(json.dumps({"name": "ventas", "title": "v"}))
    acts.rescan()
    assert set(ctx.tools) == {"otra_go"}


def test_a_call_goes_to_the_page_and_back(tmp_path, monkeypatch):
    pushed = []
    monkeypatch.setattr(actions_handler.live, "push", lambda _ctx, contract, kind, sid: pushed.append((contract, kind, sid)))
    monkeypatch.setattr(actions_handler.door, "asked_by", lambda _ctx: {"who": "owner"})
    ctx = FakeCtx()
    acts = actions_handler.Actions(ctx, lambda: tmp_path, lambda: tmp_path / "data")
    _artifact(tmp_path, "ventas", TABLE)
    acts.rescan()
    got = {}
    t = threading.Thread(target=lambda: got.update(r=ctx.tools["ventas_add_row"]["handler"]({"name": "Juan"})))
    t.start()
    for _ in range(50):
        if pushed:
            break
        time.sleep(0.02)
    assert pushed == [("nix.artifacts", "action.call", "1")]
    p = acts.pending()
    assert p == {"seq": 1, "artifact": "ventas", "action": "add_row", "input": {"name": "Juan"}, "ask": True, "needs_screen": True}
    acts.report(seq=1, outcome="done", result="Added Juan", always=True)
    t.join(2)
    assert not got["r"]["isError"] and "Added Juan" in got["r"]["content"][0]["text"]
    # «Siempre para este artefacto»: the next change does not ask.
    assert acts.always("ventas") and acts.always_op() == {"artifacts": ["ventas"]}


def test_the_ai_cannot_answer_for_the_page(tmp_path, monkeypatch):
    monkeypatch.setattr(actions_handler.door, "asked_by", lambda _ctx: {"who": "agent"})
    acts = actions_handler.Actions(FakeCtx(), lambda: tmp_path)
    with pytest.raises(actions_handler.Refused):
        acts.report(seq=1, outcome="done")
    with pytest.raises(actions_handler.Refused):
        acts.pending()
