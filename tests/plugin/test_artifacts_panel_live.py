"""The panel beside the chat (2.6.0) in the running plugin: an artifact asks in its artifact.json `panel` (the AI's
tools may write it: it grants nothing); only the person's own click grants (`panel.grant`, `panel.revoke`), never an
agent, a plugin or Orbit; `panel.call` answers only within what applies, reading with a requester lowered to the
artifact's; the permissions go with the artifact; a page with any permission is served with the package CSP and its
named hosts; the helper `/.ech0/panel.js` is public on both roads."""

from __future__ import annotations

import base64
import json
import os
import stat
import urllib.request

import pytest

from ech0_plugin import Refused
from ech0_plugin.testing import Harness

from test_artifacts_plugin_live import DOOR, OWNER, Publish, _forwarded, _start, edge_port, own_home  # noqa: F401

ASKS = {"wants": ["conversation.read", "topic.read"], "tools": ["odoo__sale_orders_search"],
        "hosts": ["api.example.com"], "suggest": True}
CLICKED = {**OWNER}
NO_CLICK = {**OWNER, "click": False}


def _manifest(panel=None) -> str:
    data = {"name": "ventas", "title": "Ventas Odoo", "runtime": "static", "entry": "index.html"}
    if panel is not None:
        data["panel"] = panel
    return json.dumps(data, indent=2)


def _ask(h: Harness, panel) -> None:
    """The AI writes the request, as any artifact.json change."""
    answer = h.call_tool("artifacts_write", {"name": "ventas", "message": "Ask for the panel",
                                             "files": [{"path": "artifact.json", "content": _manifest(panel)}]})
    assert answer["is_error"] is False, answer


def _made(h: Harness, panel=ASKS) -> None:
    h.call("nix.artifacts", 1, "artifacts.create", {"name": "ventas", "title": "Ventas Odoo"})
    _ask(h, panel)


def _person(h: Harness, op: str, args: dict, requester=CLICKED):
    return h.call("nix.artifacts", 1, op, args, requester=requester, caller=DOOR)


class Memory:
    def __init__(self) -> None:
        self.events = [
            {"id": "e1", "pos": 1, "at": "2026-12-19T10:00:00Z", "actor": "user", "kind": "message", "text": "Hola"},
            {"id": "e2", "pos": 2, "at": "2026-12-19T10:00:05Z", "actor": "tool", "kind": "tool", "text": "ran"},
            {"id": "e3", "pos": 3, "at": "2026-12-19T10:00:09Z", "actor": "agent", "kind": "message", "text": "Hola, Hector"},
        ]

    def table(self) -> dict:
        return {
            "events.list": lambda subject=None, before=None, limit=None: {"events": self.events, "paused": False},
            "subjects.list": lambda limit=None: [{"slug": "ventas", "title": "Ventas"}],
            "chapters.list": lambda subject=None, limit=None: [{"id": "c1", "title": "Cotización", "started_at": "2026-12-19"}],
        }


def test_writing_the_request_grants_nothing(tmp_path, edge_port):
    with _start(tmp_path, Publish()) as h:
        _made(h)
        found = _person(h, "panel.grants.get", {"name": "ventas"}, requester=NO_CLICK)
        assert found["asks"] == {"hosts": ["api.example.com"], "suggest": True,
                                 "tools": ["odoo__sale_orders_search"], "wants": ["conversation.read", "topic.read"]}
        assert found["answered"] is False and found["granted"] is None
        assert found["effective"] == {"wants": [], "tools": [], "hosts": [], "suggest": False}
        assert not (tmp_path / "artifact-panel.json").exists()
        # A request outside the closed list is refused by the write itself.
        bad = h.call_tool("artifacts_write", {"name": "ventas", "message": "x", "files": [
            {"path": "artifact.json", "content": _manifest({"wants": ["everything"]})}]})
        assert bad["is_error"] is True


@pytest.mark.parametrize("who, caller", [
    ({"who": "agent", "via": "mcp"}, None),                       # the AI
    ({"who": "plugin"}, None),                                     # a plugin
    (CLICKED, None),                                               # the owner's word from a plugin that is not the door
    (NO_CLICK, DOOR),                                              # the owner without the click
    ({**CLICKED, "via": "orbit"}, DOOR),                           # through Orbit
    ({"who": "outside", "via": "tunnel", "click": True}, DOOR),    # a visitor
])
def test_only_the_persons_own_click_grants_or_revokes(tmp_path, edge_port, who, caller):
    with _start(tmp_path, Publish()) as h:
        _made(h)
        kw = {"requester": who, **({"caller": caller} if caller else {})}
        with pytest.raises(Refused):
            h.call("nix.artifacts", 1, "panel.grant", {"name": "ventas", "granted": ASKS}, **kw)
        with pytest.raises(Refused):
            h.call("nix.artifacts", 1, "panel.revoke", {"name": "ventas"}, **kw)
        assert not (tmp_path / "artifact-panel.json").exists()


def test_the_person_grants_within_the_request_and_the_file_is_private(tmp_path, edge_port):
    with _start(tmp_path, Publish()) as h:
        pushed: list[dict] = []
        h.add_peer("live", {"nix.live@1": {"push": lambda contract="", kind="", id=None: pushed.append(
            {"contract": contract, "kind": kind, "id": id})}})
        _made(h)
        with pytest.raises(Exception):
            _person(h, "panel.grant", {"name": "ventas", "granted": {"wants": ["files.read"]}})
        found = _person(h, "panel.grant", {"name": "ventas", "granted": {"wants": ["conversation.read"]}})
        assert found["answered"] is True and found["effective"]["wants"] == ["conversation.read"]
        assert found["more"] is None
        path = tmp_path / "artifact-panel.json"
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
        saved = json.loads(path.read_text())
        assert saved["version"] == 1 and set(saved["grants"]["ventas"]) == {"digest", "granted", "at"}
        h.wait_until(lambda: {"contract": "nix.artifacts", "kind": "panel.changed", "id": "ventas"} in pushed,
                     timeout=15)
        listed = _person(h, "panel.grants.get", {}, requester=NO_CLICK)
        assert listed["grants"]["ventas"]["effective"]["wants"] == ["conversation.read"]


def test_a_narrower_request_applies_at_once_and_a_wider_one_waits(tmp_path, edge_port):
    with _start(tmp_path, Publish()) as h:
        _made(h)
        _person(h, "panel.grant", {"name": "ventas", "granted": ASKS})
        _ask(h, {"wants": ["conversation.read"]})
        found = _person(h, "panel.grants.get", {"name": "ventas"}, requester=NO_CLICK)
        assert found["effective"] == {"wants": ["conversation.read"], "tools": [], "hosts": [], "suggest": False}
        assert found["more"] is None
        _ask(h, {**ASKS, "wants": ["conversation.read", "topic.read", "files.read"]})
        found = _person(h, "panel.grants.get", {"name": "ventas"}, requester=NO_CLICK)
        assert "files.read" not in found["effective"]["wants"]
        assert found["more"]["wants"] == ["files.read"]
        # «Abrir sin permisos» for a request never asks it again; «Quitar todos» keeps the answer.
        found = _person(h, "panel.revoke", {"name": "ventas", "scope": "all"})
        assert found["effective"]["wants"] == [] and found["answered"] is True


def test_a_call_answers_only_within_what_applies_and_reads_as_the_artifact(tmp_path, edge_port):
    with _start(tmp_path, Publish()) as h:
        memory = Memory()
        h.add_peer("memory", {"nix.memory@1": memory.table()})
        _made(h)
        call = {"name": "ventas", "subject": "ventas", "method": "conversation.messages", "arguments": {"limit": 10}}
        assert _person(h, "panel.call", call) == {"kind": "not_granted"}
        assert h.calls_to("nix.memory", "events.list") == []
        _person(h, "panel.grant", {"name": "ventas", "granted": {"wants": ["conversation.read"]}})
        answer = _person(h, "panel.call", call)
        assert answer == {"result": [{"who": "person", "text": "Hola", "at": "2026-12-19T10:00:00Z"},
                                     {"who": "agent", "text": "Hola, Hector", "at": "2026-12-19T10:00:09Z"}]}
        asked = h.calls_to("nix.memory", "events.list")[-1]
        assert asked.requester == {"who": "agent", "via": "artifact", "artifact": "ventas"}
        assert asked.arguments["subject"] == "ventas"
        # Not granted: the topic. Never another artifact's grant: the name is the call's own.
        assert _person(h, "panel.call", {**call, "method": "topic.get"}) == {"kind": "not_granted"}
        # Only the person's screen relays a tab's call: never the AI or a plugin.
        with pytest.raises(Refused):
            h.call("nix.artifacts", 1, "panel.call", call, requester={"who": "agent", "via": "mcp"})
        with pytest.raises(Refused):
            h.call("nix.artifacts", 1, "panel.call", call, requester={**OWNER, "via": "orbit"}, caller=DOOR)
        assert all(c.requester.get("who") != "owner" for c in h.calls_to("nix.memory"))


def test_the_topic_and_a_missing_memory(tmp_path, edge_port):
    with _start(tmp_path, Publish()) as h:
        _made(h)
        _person(h, "panel.grant", {"name": "ventas", "granted": {"wants": ["conversation.read", "topic.read"]}})
        call = {"name": "ventas", "subject": "ventas", "method": "conversation.messages", "arguments": {}}
        assert _person(h, "panel.call", call) == {"kind": "unavailable"}
        h.add_peer("memory", {"nix.memory@1": Memory().table()})
        assert _person(h, "panel.call", {**call, "method": "topic.get"}) == {
            "result": {"title": "Ventas", "chapters": [{"title": "Cotización", "at": "2026-12-19"}]}}


def test_the_permissions_go_with_the_artifact(tmp_path, edge_port):
    with _start(tmp_path, Publish()) as h:
        _made(h)
        _person(h, "panel.grant", {"name": "ventas", "granted": ASKS})
        assert "ventas" in json.loads((tmp_path / "artifact-panel.json").read_text())["grants"]
        assert h.call("nix.artifacts", 1, "artifacts.delete", {"name": "ventas"}) == {"ok": True}
        h.wait_until(lambda: "ventas" not in json.loads((tmp_path / "artifact-panel.json").read_text())["grants"],
                     timeout=15)


def _edge(port: int, label: str, path: str = "/") -> tuple[int, dict, bytes]:
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"Host": f"{label}.localhost:{port}"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=20) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), err.read()


def test_a_page_with_any_permission_gets_the_package_csp_with_its_hosts(tmp_path, edge_port):
    with _start(tmp_path, Publish()) as h:
        _made(h)
        status, headers, body = _edge(edge_port, "ventas")
        assert status == 200
        assert "connect-src 'self' https://api.example.com" not in headers.get("Content-Security-Policy", "")
        _person(h, "panel.grant", {"name": "ventas", "granted": {"wants": ["conversation.read"], "hosts": ["api.example.com"]}})
        status, headers, body = _edge(edge_port, "ventas")
        policy = headers.get("Content-Security-Policy", "")
        assert status == 200 and "default-src 'none'" in policy and "script-src 'self';" in policy
        assert "connect-src 'self' https://api.example.com;" in policy
        assert "frame-ancestors http://127.0.0.1:8766" in policy
        assert b"/.ech0/vcp.js" not in body  # no layer on a page with permissions
        # The path road (/artifacts/<name>/) says the same.
        status, headers, _ = h.request("GET", "/artifacts/ventas/", headers=_forwarded(h, OWNER))
        assert status == 200 and "connect-src 'self' https://api.example.com;" in headers["Content-Security-Policy"]
        # «Abrir sin permisos»: served as before.
        _person(h, "panel.revoke", {"name": "ventas", "scope": "all"})
        _status, headers, _ = _edge(edge_port, "ventas")
        assert "https://api.example.com" not in headers.get("Content-Security-Policy", "")


def test_the_helper_is_public_on_both_roads(tmp_path, edge_port):
    with _start(tmp_path, Publish()) as h:
        _made(h)
        status, headers, body = _edge(edge_port, "ventas", "/.ech0/panel.js")
        assert status == 200 and b"ECH0Panel" in body and headers["Content-Type"].startswith("application/javascript")
        status, _, body = h.request("GET", "/.ech0/panel.js")
        assert status == 200 and b"ECH0Panel" in body
        status, _, _ = h.request("POST", "/.ech0/panel.js", b"")
        assert status == 404


# ── 2.7.0: acting (tools through the hub, the person's click, the message box) ───────────────────────────────────────
TOOLS = {**ASKS, "tools": ["odoo__sale_orders_search", "odoo__sale_order_send"]}
SEND = {"order": "S00042", "to": "compras@ferreteriacolon.com"}


class Hub:
    """nix.mcp@2 as the hub answers a plugin: one tool that only reads, one that acts, and every run kept."""

    def __init__(self) -> None:
        self.cards = [
            {"name": "odoo__sale_orders_search", "title": "Buscar pedidos", "description": "Busca pedidos",
             "arguments": {"type": "object"}, "kind": "reads only"},
            {"name": "odoo__sale_order_send", "title": "Enviar cotización", "description": "Envía una cotización",
             "arguments": {"type": "object"}, "kind": "may change or delete something"},
        ]

    def table(self) -> dict:
        return {"hub.search": lambda query="", limit=None: {"tools": self.cards},
                "hub.run": lambda name="", arguments=None: {"text": f"{name} ran", "is_error": False}}


def _granted(h: Harness, panel=TOOLS) -> None:
    _made(h, panel)
    _person(h, "panel.grant", {"name": "ventas", "granted": panel})


def _run(name: str, arguments: dict | None = None) -> dict:
    return {"name": "ventas", "method": "tools.run", "arguments": {"name": name, "arguments": arguments or {}}}


def test_a_tool_that_only_reads_runs_and_one_that_acts_waits_for_the_persons_click(tmp_path, edge_port):
    with _start(tmp_path, Publish()) as h:
        h.add_peer("mcp", {"nix.mcp@2": Hub().table()})
        _granted(h)
        # Reads only: it runs, as the agent «Artefacto · Ventas Odoo», never the owner.
        assert _person(h, "panel.call", _run("odoo__sale_orders_search", {"date": "today"})) == {
            "result": {"text": "odoo__sale_orders_search ran", "is_error": False}}
        ran = h.calls_to("nix.mcp", "hub.run")
        assert [c.arguments for c in ran] == [{"name": "odoo__sale_orders_search", "arguments": {"date": "today"}}]
        assert ran[0].requester == {"who": "agent", "via": "artifact", "artifact": "ventas", "agent": "Artefacto · Ventas Odoo"}
        # Acts: nothing runs; the page gets a question to draw outside the frame, in ECH0's words.
        asked = _person(h, "panel.call", _run("odoo__sale_order_send", SEND))
        ticket, words = asked["needs_click"]["ticket"], asked["needs_click"]["words"]
        assert words["es"] == "«Ventas Odoo» quiere usar «Enviar cotización»" and words["tool"] == "odoo__sale_order_send"
        assert words["detail"] == "order: S00042 · to: compras@ferreteriacolon.com"
        assert words["may"]["es"] == "Puede cambiar o borrar algo"
        assert len(h.calls_to("nix.mcp", "hub.run")) == 1
        # Only the person's click confirms: never the AI, a plugin, Orbit or a call without the click.
        for who, caller in (({"who": "agent", "via": "mcp"}, None), ({"who": "agent", "via": "artifact"}, DOOR),
                            (NO_CLICK, DOOR), ({**CLICKED, "via": "orbit"}, DOOR)):
            with pytest.raises(Refused):
                h.call("nix.artifacts", 1, "panel.confirm", {"ticket": ticket}, requester=who,
                       **({"caller": caller} if caller else {}))
        assert _person(h, "panel.confirm", {"ticket": ticket}) == {"result": {"text": "odoo__sale_order_send ran", "is_error": False}}
        sent = h.calls_to("nix.mcp", "hub.run")[-1]
        assert sent.arguments == {"name": "odoo__sale_order_send", "arguments": SEND}
        assert sent.requester["agent"] == "Artefacto · Ventas Odoo" and sent.requester["who"] == "agent"
        # Once only.
        assert _person(h, "panel.confirm", {"ticket": ticket}) == {"kind": "refused", "message": "expired"}
        assert _person(h, "panel.confirm", {"ticket": "made-up"}) == {"kind": "refused", "message": "expired"}
        assert len(h.calls_to("nix.mcp", "hub.run")) == 2


def test_a_tool_it_may_not_use_or_the_hub_does_not_offer(tmp_path, edge_port):
    with _start(tmp_path, Publish()) as h:
        hub = Hub()
        h.add_peer("mcp", {"nix.mcp@2": hub.table()})
        _granted(h, {**TOOLS, "tools": ["odoo__sale_orders_search"]})
        assert _person(h, "panel.call", _run("odoo__sale_order_send", SEND)) == {"kind": "not_granted"}
        assert _person(h, "panel.call", _run("shell", {"command": "ls"})) == {"kind": "not_granted"}
        hub.cards = []  # switched off: the hub does not find it for this agent
        assert _person(h, "panel.call", _run("odoo__sale_orders_search")) == {"kind": "unavailable"}
        assert h.calls_to("nix.mcp", "hub.run") == []


def test_a_question_taken_back_or_too_old_runs_nothing(tmp_path, edge_port):
    with _start(tmp_path, Publish(), mode="thread") as h:
        import sys

        handler = sys.modules["backend.features.panel.handler"]
        h.add_peer("mcp", {"nix.mcp@2": Hub().table()})
        _granted(h)
        # The person took the tool back between the question and the click.
        ticket = _person(h, "panel.call", _run("odoo__sale_order_send", SEND))["needs_click"]["ticket"]
        _person(h, "panel.revoke", {"name": "ventas", "scope": "tool:odoo__sale_order_send"})
        assert _person(h, "panel.confirm", {"ticket": ticket}) == {"kind": "not_granted"}
        # Past its time: nothing runs.
        _person(h, "panel.grant", {"name": "ventas", "granted": TOOLS})
        was, handler.TICKET_S = handler.TICKET_S, 0.2
        try:
            ticket = _person(h, "panel.call", _run("odoo__sale_order_send", SEND))["needs_click"]["ticket"]
            import time

            time.sleep(0.4)
            assert _person(h, "panel.confirm", {"ticket": ticket}) == {"kind": "refused", "message": "expired"}
        finally:
            handler.TICKET_S = was
        assert h.calls_to("nix.mcp", "hub.run") == []


def test_suggest_gives_the_text_back_and_never_sends(tmp_path, edge_port):
    with _start(tmp_path, Publish()) as h:
        h.add_peer("chat", {"nix.chat@1": {"turn.send": lambda **kw: {"id": "t1"}}})
        _made(h)
        call = {"name": "ventas", "method": "chat.suggest", "arguments": {"text": "Hola,\u202e te envío\u0007 la cotización S00042"}}
        assert _person(h, "panel.call", call) == {"kind": "not_granted"}
        _person(h, "panel.grant", {"name": "ventas", "granted": {"suggest": True}})
        assert _person(h, "panel.call", call) == {"result": {"text": "Hola, te envío la cotización S00042"}}
        assert _person(h, "panel.call", {**call, "arguments": {"text": "  "}}) == {"kind": "invalid"}
        assert h.calls_to("nix.chat") == []


PAGE = """<!doctype html><html><head><script src="/.ech0/panel.js"></script><script src="app.js"></script></head>
<body><h1>Ventas</h1></body></html>"""
APP = """ECH0Panel.connect().then(async (ech0) => {
  const said = await ech0.conversation.messages({limit: 20});
  const orders = await ech0.tools.run("odoo__sale_orders_search", {date: "today"});
  await ech0.tools.run("odoo__sale_order_send", {order: "S00042"});
});"""


def test_end_to_end_an_artifact_that_reads_the_chat_and_uses_a_tool_that_reads_and_one_that_acts(tmp_path, edge_port):
    """The scenario of the proposal's tests (H): a test artifact that asks for conversation.read, a fake tool that
    reads and a fake one that acts, from the AI's write to the artifact's deletion."""
    panel = {"wants": ["conversation.read"], "tools": ["odoo__sale_orders_search", "odoo__sale_order_send"]}
    with _start(tmp_path, Publish()) as h:
        h.add_peer("memory", {"nix.memory@1": Memory().table()})
        h.add_peer("mcp", {"nix.mcp@2": Hub().table()})
        # The AI makes it and asks: nothing is granted, and its page is served as any other.
        h.call("nix.artifacts", 1, "artifacts.create", {"name": "ventas", "title": "Ventas Odoo"})
        answer = h.call_tool("artifacts_write", {"name": "ventas", "message": "Ventas beside the chat", "files": [
            {"path": "artifact.json", "content": _manifest(panel)}, {"path": "index.html", "content": PAGE},
            {"path": "app.js", "content": APP}]})
        assert answer["is_error"] is False, answer
        call = {"name": "ventas", "subject": "ventas", "method": "conversation.messages", "arguments": {"limit": 20}}
        assert _person(h, "panel.call", call) == {"kind": "not_granted"}
        status, headers, _ = _edge(edge_port, "ventas")
        assert status == 200 and "script-src 'self';" not in headers.get("Content-Security-Policy", "")
        # The person's «Permitir» in the first-time sheet.
        _person(h, "panel.grant", {"name": "ventas", "granted": panel})
        status, headers, body = _edge(edge_port, "ventas")
        assert status == 200 and "script-src 'self';" in headers["Content-Security-Policy"] and b"/.ech0/panel.js" in body
        assert _edge(edge_port, "ventas", "/.ech0/panel.js")[0] == 200 and _edge(edge_port, "ventas", "/app.js")[0] == 200
        # It reads the chat as the artifact; the tool that reads runs; the one that acts waits for the click.
        assert [m["who"] for m in _person(h, "panel.call", call)["result"]] == ["person", "agent"]
        assert _person(h, "panel.call", _run("odoo__sale_orders_search", {"date": "today"}))["result"]["is_error"] is False
        asked = _person(h, "panel.call", _run("odoo__sale_order_send", {"order": "S00042"}))["needs_click"]
        assert [c.arguments["name"] for c in h.calls_to("nix.mcp", "hub.run")] == ["odoo__sale_orders_search"]
        assert _person(h, "panel.confirm", {"ticket": asked["ticket"]})["result"]["text"] == "odoo__sale_order_send ran"
        runs = h.calls_to("nix.mcp", "hub.run")
        assert [c.arguments["name"] for c in runs] == ["odoo__sale_orders_search", "odoo__sale_order_send"]
        assert {c.requester["agent"] for c in runs} == {"Artefacto · Ventas Odoo"}
        assert all(c.requester.get("who") != "owner" for c in h.calls_to("nix.memory") + runs)
        # Deleted: its permissions go with it.
        assert h.call("nix.artifacts", 1, "artifacts.delete", {"name": "ventas"}) == {"ok": True}
        h.wait_until(lambda: "ventas" not in json.loads((tmp_path / "artifact-panel.json").read_text())["grants"], timeout=15)
