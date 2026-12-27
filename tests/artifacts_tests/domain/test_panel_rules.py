"""The panel's rules (2.6.0, domain/panel.py): the request's closed list, its digest, what applies and what is asked
again."""

from __future__ import annotations

import pytest

from backend.domain import panel, rules

ASKS = {"wants": ["topic.read", "conversation.read"], "tools": ["odoo__sale_orders_search", "odoo__sale_order_send"],
        "hosts": ["api.example.com"], "suggest": True}


def manifest(**more):
    return {"name": "ventas", "title": "Ventas", "runtime": "static", "entry": "index.html", **more}


def test_artifact_json_takes_a_panel_request():
    assert rules.manifest_error(manifest(panel=ASKS), "ventas") is None
    assert rules.manifest_error(manifest(panel={}), "ventas") is None


@pytest.mark.parametrize("bad, words", [
    ([], "panel must be an object"),
    ({"wants": ["everything"]}, "one of conversation.read"),
    ({"wants": ["topic.read", "topic.read"]}, "each one once"),
    ({"tools": ["a"] * 2}, "each one once"),
    ({"tools": [f"t{i}" for i in range(17)]}, "at most 16"),
    ({"tools": ["tools_run"]}, "find and run every other tool"),
    ({"tools": ["nix-mcp__tools_search"]}, "find and run every other tool"),
    ({"tools": ["has space"]}, "a tool is named"),
    ({"hosts": [f"h{i}.example.com" for i in range(9)]}, "at most 8"),
    ({"hosts": ["https://api.example.com"]}, "exact internet name"),
    ({"hosts": ["api.example.com:8443"]}, "exact internet name"),
    ({"hosts": ["*.example.com"]}, "exact internet name"),
    ({"hosts": ["10.0.0.1"]}, "exact internet name"),
    ({"hosts": ["localhost"]}, "exact internet name"),
    ({"hosts": ["printer.local"]}, "not on this computer"),
    ({"hosts": ["API.example.com"]}, "exact internet name"),
    ({"suggest": "yes"}, "true or false"),
    ({"grant": True}, "unknown panel keys"),
])
def test_a_request_outside_the_closed_list_is_refused(bad, words):
    error = rules.manifest_error(manifest(panel=bad), "ventas")
    assert error is not None and words in error


def test_the_digest_is_of_the_canonical_request_and_its_name():
    shuffled = {"suggest": True, "hosts": ["api.example.com"], "tools": list(reversed(ASKS["tools"])),
                "wants": list(reversed(ASKS["wants"]))}
    assert panel.digest("ventas", ASKS) == panel.digest("ventas", shuffled)
    assert panel.digest("ventas", ASKS) != panel.digest("otra", ASKS)
    assert panel.digest("ventas", ASKS) != panel.digest("ventas", {**ASKS, "suggest": False})
    assert rules.DIGEST.fullmatch(panel.digest("ventas", ASKS))


def test_what_applies_is_the_grant_within_the_request_of_now():
    granted = {"wants": ["conversation.read", "topic.read"], "tools": ["odoo__sale_orders_search"],
               "hosts": ["api.example.com"], "suggest": True}
    narrower = {"wants": ["conversation.read"], "tools": [], "hosts": []}
    # A request that narrows applies at once: nothing it no longer asks applies.
    assert panel.effective(granted, narrower) == {"wants": ["conversation.read"], "tools": [], "hosts": [],
                                                  "suggest": False}
    record = {"digest": panel.digest("ventas", ASKS), "granted": granted}
    assert panel.wants_more("ventas", record, narrower) is False
    # One that widens waits: what is new does not apply, and the tab says it asks more.
    wider = {**ASKS, "wants": ASKS["wants"] + ["files.read"]}
    assert "files.read" not in panel.effective(granted, wider)["wants"]
    assert panel.wants_more("ventas", record, wider) is True
    assert panel.missing(granted, wider)["wants"] == ["files.read"]


def test_an_answered_request_is_not_asked_again():
    # «Abrir sin permisos»: nothing granted, the same request: never asked again.
    record = {"digest": panel.digest("ventas", ASKS), "granted": panel.empty()}
    assert panel.wants_more("ventas", record, ASKS) is False
    assert panel.wants_more("ventas", None, ASKS) is False  # never answered: the first-time sheet, not «more»


def test_revoking_takes_off_one_thing_or_everything():
    granted = panel.canonical(ASKS)
    assert panel.revoked(granted, "all") == panel.empty()
    assert panel.revoked(granted, "conversation.read")["wants"] == ["topic.read"]
    assert panel.revoked(granted, "tool:odoo__sale_order_send")["tools"] == ["odoo__sale_orders_search"]
    assert panel.revoked(granted, "host:api.example.com")["hosts"] == []
    assert panel.revoked(granted, "suggest")["suggest"] is False


def test_each_method_needs_its_permission():
    e = {"wants": ["conversation.read"], "tools": ["odoo__sale_orders_search"], "hosts": [], "suggest": False}
    assert panel.covers(e, "conversation.messages")
    assert not panel.covers(e, "topic.get")
    assert not panel.covers(e, "files.get")
    assert panel.covers(e, "tools.run", {"name": "odoo__sale_orders_search"})
    assert not panel.covers(e, "tools.run", {"name": "odoo__sale_order_send"})
    assert not panel.covers(e, "chat.suggest")
    assert not panel.covers(e, "panel.grant")
    assert panel.hears(e, "conversation") and panel.hears(e, "theme") and panel.hears(e, "visible")
    assert not panel.hears(e, "files") and not panel.hears(e, "agent")


def test_a_tickets_arguments_digest_is_canonical():
    assert panel.arguments_digest({"b": 1, "a": [1, 2]}) == panel.arguments_digest({"a": [1, 2], "b": 1})
    assert panel.arguments_digest({"a": 1}) != panel.arguments_digest({"a": 2})
