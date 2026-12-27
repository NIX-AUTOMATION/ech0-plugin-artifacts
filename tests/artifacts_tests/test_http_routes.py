"""The plugin's own HTTP routes behind Entrada (http_routes.py): only a request Entrada forwarded is answered, the owner's
checks are the requester's, the owner's preview carries the ECH0 layer in a document request, and the layer's long poll
on the panel's page holds only its own thread."""

from __future__ import annotations

import base64
import json
import threading
import time

import types

import pytest
from ech0_plugin.credential import credential
from ech0_plugin.platform import door

from backend.contract_v1 import handler as contract_v1
from backend.engine import Engine
from backend.features.layer import handler as vcp
from backend.http_routes import Routes

KEY = ("ab" * 32).encode()
OWNER = {"who": "owner", "via": "panel", "click": True}


class Peers:
    def owner_slug(self):
        return None

    def apps_allowed(self):
        return False

    def forget(self, names):
        return True

    def forget_visible(self, name=None):
        pass

    def holds_entry(self, name):
        return False

    def is_public(self, name):
        return False

    def decorate(self, names):
        return {}

    def panel_origins(self):
        return ["http://127.0.0.1:8766", "http://localhost:8766"]

    def web_zone(self):
        return None


class Request:
    def __init__(self, method, path, headers=None, body=b""):
        self.method, self.path, self.body = method, path, body
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}

    def header(self, name, default=None):
        return self.headers.get(name.lower(), default)

    def json(self):
        return json.loads(self.body) if self.body else None


def forwarded(requester, caller="nix-tunnel", key=KEY):
    value = base64.urlsafe_b64encode(json.dumps(requester).encode()).decode().rstrip("=")
    return {"ECH0-Caller": f"{caller} {credential(key, caller)}", "ECH0-Requester": value}


@pytest.fixture
def engine(tmp_path):
    made = Engine(tmp_path, Peers(), lambda kind, text: None)
    made._origenes_ok = made.peers.panel_origins
    made.ARTEFACTOS.mkdir(parents=True)
    yield made
    made.close()


def _door(name, *provides):
    return {"name": name, "state": "ready", "endpoint": "http://127.0.0.1:1", "credential": "c",
            "provides": [list(p) for p in provides]}


class Ctx:
    """What the shared door check reads of a plugin's context: its key and the directory. nix-tunnel is the principal
    of nix.entry@1; `second-door` provides it too, ready but not chosen."""

    def __init__(self, principal="nix-tunnel"):
        self._env = types.SimpleNamespace(key=KEY)
        self._principal = principal

    def directory(self):
        return {"generation": 1, "principals": {"nix.entry@1": self._principal},
                "plugins": [_door("nix-tunnel", ("nix.entry", 1)), _door("second-door", ("nix.entry", 1)),
                            _door("nix-feed", ("nix.agora", 1))]}


@pytest.fixture
def routes(engine):
    ctx = Ctx()
    return Routes(contract_v1.provider(engine), engine, requester=lambda headers: door.requester(ctx, headers))


def test_a_request_with_no_caller_or_a_wrong_one_is_missing(routes):
    assert routes.handle(Request("GET", "/artifacts"))[0] == 404
    assert routes.handle(Request("GET", "/artifacts", forwarded(OWNER, key=("cd" * 32).encode())))[0] == 404
    assert routes.handle(Request("GET", "/artifacts", forwarded(OWNER)))[0] == 200


def test_only_the_principal_door_speaks_for_the_person(routes, engine):
    """Audit A30 / SEAMS.md 14:28: another plugin's own credential (a second door that is not chosen, or any plugin)
    with an owner's click is nobody, also for a delete."""
    (engine.ARTEFACTOS / "a.html").write_bytes(b"<p>a</p>")
    for caller in ("second-door", "nix-feed"):
        headers = forwarded(OWNER, caller=caller)
        assert routes.handle(Request("GET", "/artifacts", headers))[0] == 404
        assert routes.handle(Request("POST", "/artifacts/a.html/delete", headers))[0] == 404
        assert routes.handle(Request("POST", "/lan/toggle", headers, b'{"on": true}'))[0] == 404
    assert (engine.ARTEFACTOS / "a.html").exists()


def test_a_requester_that_is_not_json_is_nobody(routes):
    headers = {**forwarded(OWNER), "ECH0-Requester": "%%%"}
    assert door.decode("%%%") is None
    status, _, _ = routes.handle(Request("POST", "/lan/toggle", headers, b'{"on": false}'))
    assert status == 404


def test_the_owners_switches_refuse_anyone_else(routes):
    for who in ({"who": "outside", "via": "panel"}, {"who": "outside", "via": "tunnel", "session": "s"}):
        status, _, body = routes.handle(Request("POST", "/lan/toggle", forwarded(who), b'{"on": false}'))
        # 0.35.0's words (tests/golden/test_panel_golden.py).
        assert status == 403 and json.loads(body) == {"error": "only the owner can open the artifacts to the local network"}
    status, _, body = routes.handle(Request("POST", "/lan/toggle", forwarded(OWNER), b'{"on": false}'))
    assert status == 200 and json.loads(body)["on"] is False


def test_reveal_is_missing_through_the_tunnel(routes, engine):
    (engine.ARTEFACTOS / "a.html").write_bytes(b"<p>a</p>")
    status, _, _ = routes.handle(Request("POST", "/artifacts/a.html/reveal", forwarded({**OWNER, "via": "tunnel"})))
    assert status == 404


def test_the_layer_script_is_public(routes):
    status, headers, body = routes.handle(Request("GET", vcp.SCRIPT_PATH))
    assert status == 200 and body == vcp.script()
    assert routes.handle(Request("POST", vcp.SCRIPT_PATH))[0] == 404


DOCUMENT = {"Sec-Fetch-Dest": "document", "Host": "localhost:8766"}


def test_an_artifact_page_on_the_panel_carries_the_layer(routes, engine, monkeypatch):
    (engine.ARTEFACTOS / "a.html").write_bytes(b"<p>a</p>")
    (engine.ARTEFACTOS / "b.svg").write_bytes(b"<svg/>")
    panels = " ".join(sorted(engine.peers.panel_origins()))
    headers = {**forwarded(OWNER), **DOCUMENT}
    status, answer, body = routes.handle(Request("GET", "/artifacts/a.html", headers))
    assert status == 200 and body == (f'<p>a</p><script src="http://localhost:8766/.ech0/vcp.js" '
                                      f'data-ech0-panel="{panels}" defer></script>').encode()
    assert answer["Vary"] == vcp.VARY_ON and answer["X-Content-Type-Options"] == "nosniff"
    assert routes.handle(Request("GET", "/artifacts/b.svg", headers))[2] == b"<svg/>"
    monkeypatch.setattr(vcp, "INJECT_MAX", 7)
    assert routes.handle(Request("GET", "/artifacts/a.html", headers))[2] == b"<p>a</p>"
    monkeypatch.setattr(vcp, "INJECT_MAX", 8)
    assert routes.handle(Request("GET", "/artifacts/a.html", headers))[2].startswith(b"<p>a</p><script")
    plain = {**forwarded(OWNER), "Host": "localhost:8766"}
    assert routes.handle(Request("GET", "/artifacts/a.html", plain))[2] == b"<p>a</p>"


def test_through_the_tunnel_the_layer_tag_is_https(routes, engine):
    (engine.ARTEFACTOS / "a.html").write_bytes(b"<p>a</p>")
    headers = {**forwarded({**OWNER, "via": "tunnel"}), "Sec-Fetch-Dest": "iframe", "Host": "ana.nix-ai.com"}
    body = routes.handle(Request("GET", "/artifacts/a.html", headers))[2]
    assert b'src="https://ana.nix-ai.com/.ech0/vcp.js"' in body


def _poll_headers(who=OWNER, host="localhost:8766"):
    return {**forwarded(who), "Host": host, "Origin": f"http://{host}", "Sec-Fetch-Site": "same-origin",
            "Content-Type": "application/json"}


VIEW = "abcdefghijklmnopqrstuv"


def _next_body():
    return json.dumps({"v": 1, "view": VIEW}).encode()


def test_only_the_owners_own_page_polls(routes, engine):
    status, _, _ = routes.handle(Request("POST", vcp.NEXT_PATH, _poll_headers({"who": "outside", "via": "panel"}), _next_body()))
    assert status == 403
    other = {**_poll_headers(), "Origin": "http://evil.example"}
    assert routes.handle(Request("POST", vcp.NEXT_PATH, other, _next_body()))[0] == 403
    big = b" " * (vcp.NEXT_MAX + 1)
    assert routes.handle(Request("POST", vcp.NEXT_PATH, _poll_headers(), big))[0] == 403


def test_a_held_poll_holds_only_its_thread(routes, engine, monkeypatch):
    monkeypatch.setattr(vcp, "NEXT_WAIT_S", 1.0)
    engine.VCP.report("localhost:8766", "mac", "owner", {"v": 1, "view": VIEW, "url": "http://localhost:8766/",
                                                         "title": "ECH0", "visible": True, "focused": True}, label=None)
    held = {}
    start = time.monotonic()
    thread = threading.Thread(target=lambda: held.setdefault(
        "r", routes.handle(Request("POST", vcp.NEXT_PATH, _poll_headers(), _next_body()))))
    thread.start()
    time.sleep(0.2)
    assert routes.handle(Request("GET", vcp.SCRIPT_PATH))[0] == 200 and time.monotonic() - start < 0.9
    thread.join(5)
    status, _, body = held["r"]
    assert time.monotonic() - start >= 1.0, "held for its wait"
    assert status == 200 and json.loads(body) == {"command": None}


def test_every_write_needs_the_owners_click(routes):
    """Security PUBLIC-5 (SEAMS 14:33 on a plugin's own routes): the owner the door forwards without a click (the AI's
    shell reaching Entrada, a script) is refused 403 on every write, in 0.35.0's words, before anything is asked."""
    no_click = {**OWNER, "click": False}
    for path, body, words in (
        ("/lan/toggle", b'{"on": true}', "open the artifacts to the local network"),
        ("/artifacts/nope-xyz/delete", b"{}", "delete an artifact"),
        ("/artifacts/board/present", b'{"on": true}', "present an artifact"),
        ("/artifacts/a.html/fold", b"{}", "publish an artifact"),
        ("/artifacts/board/reveal", b"{}", "show an artifact's folder"),
        ("/apps/demo/stop", b"{}", "start or stop an app"),
        ("/apps/demo/mode", b'{"mode": "always"}', "change an app's power"),
        ("/apps/demo/wake", b"{}", "change an app's power"),
        ("/apps/demo/reveal", b"{}", "show an app's folder"),
    ):
        status, _, answer = routes.handle(Request("POST", path, forwarded(no_click), body))
        assert status == 403 and json.loads(answer) == {"error": f"only the owner can {words}"}, path
    status, _, answer = routes.handle(Request("POST", "/lan/toggle", forwarded(OWNER), b'{"on": false}'))
    assert status == 200
