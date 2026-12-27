"""Artefactos 2.0.0 as one API 4 process: started under the harness (a fake base and fake peers), it provides
nix.artifacts v1 and the AI's tools, serves its routes behind Entrada and opens the edge, all in one process."""

from __future__ import annotations

import base64
import json
import os
import socket
import urllib.request
from pathlib import Path

import pytest

from ech0_plugin import Invalid, Refused
from ech0_plugin.testing import Harness

PLUGIN = Path(__file__).resolve().parents[2]
TOOLS = ["artifacts", "artifacts_show", "artifacts_delete", "artifacts_create", "artifacts_write", "serve",
         "serve_status", "serve_remove"]


class Publish:
    """A fake nix-publish: an in-memory registry of public names."""

    def __init__(self) -> None:
        self.public: set[str] = set()
        self.forgotten: list[str] = []
        self.held: set[str] = set()

    def table(self) -> dict:
        return {
            "gate.visible": lambda name, folder=None: {"visible": name in self.public, "reviewing": False},
            "gate.clean_digest": lambda name, rel: {"sha256": None},
            "rows.decorate": lambda names: {n: {"public": n in self.public, "scan": None, "web_url": None,
                                                "public_address": None, "remote_url": None} for n in names},
            "publications.get": lambda name: {"name": name, "public": name in self.public},
            "publications.forget": self._forget,
            "publications.holds_entry": lambda name: name in self.held,
            "publications.sweep": lambda existing: {"forgotten": []},
            "publications.known": lambda: {"names": sorted(self.public), "migrated_app_flags": True},
            "publications.adopt": lambda names, mark_flags=False: {"adopted": []},
            "publications.entries": lambda names: {},
            "publications.restore": lambda entries: {"restored": []},
            "publications.drop": lambda names, unmark_flags=False: True,
        }

    def _forget(self, names):
        self.forgotten.extend(names)
        self.public.difference_update(names)
        return {"forgotten": list(names)}


@pytest.fixture(autouse=True)
def own_home(tmp_path, monkeypatch):
    """The first migration looks in the user's home for older artifacts: a temporary one, never the real one."""
    user = tmp_path / "user"
    user.mkdir()
    monkeypatch.setenv("HOME", str(user))
    monkeypatch.setenv("ECH0_SECRET_STORE", "file")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def edge_port(monkeypatch):
    """The edge on a free port of its own (never 8767, the owner's), apps allowed as in development."""
    port = _free_port()
    monkeypatch.setenv("ECH0_BRIDGE_PORT", str(port))
    monkeypatch.setenv("ECH0_DEV", "1")
    return port


def _start(home: Path, publish: Publish | None = None, mode: str = "process", **kw) -> Harness:
    peers = {}
    if publish is not None:
        peers["nix.publish@1"] = publish.table()
    peers["nix.entry@1"] = {"panel.origins": {"origins": ["http://127.0.0.1:8766"]},
                            "owner_session.check": lambda label, token: False,
                            "handoff.redeem": lambda code, label: None}
    peers["nix.account@1"] = {"identity.get": {"signed_in": False, "owner": None},
                              "plan.get": {"plan": None, "locked": True, "billing": False}}
    # A busy computer (other agents' set checks, -n 4) can take long to start a process: a generous start.
    kw.setdefault("start_timeout", 90.0)
    return Harness(PLUGIN, peers=peers, home=home, mode=mode, watch=["ArtifactDeleted"], **kw).start()


# The harness names the fake provider of nix.entry@1 `entry` and makes it the principal: the door.
DOOR = "entry"


def _forwarded(h: Harness, requester: dict, caller: str = DOOR) -> dict:
    """The two headers Entrada adds to a forwarded request."""
    from ech0_plugin.credential import credential

    value = base64.urlsafe_b64encode(json.dumps(requester).encode()).decode().rstrip("=")
    return {"ECH0-Caller": f"{caller} {credential(h.key.hex().encode(), caller)}", "ECH0-Requester": value}


OWNER = {"who": "owner", "via": "panel", "click": True, "session": "s1", "agent": None, "off_computer": False}


def test_it_provides_the_contract_and_the_tools(tmp_path, edge_port):
    with _start(tmp_path, Publish()) as h:
        assert sorted(t["name"] for t in h.tools()) == sorted(TOOLS)
        assert any("Canvas" in line for line in h.instructions())
        assert h.call("nix.artifacts", 1, "artifacts.list") == []
        made = h.call("nix.artifacts", 1, "artifacts.create", {"name": "board", "title": "Board"})
        assert made["name"] == "board" and len(made["commit"]) == 40
        rows = h.call("nix.artifacts", 1, "artifacts.list")
        assert [r["name"] for r in rows] == ["board"] and rows[0]["public"] is False
        assert h.call("nix.artifacts", 1, "view.limits")["type_max"] > 0
        # The edge's port is ECH0_BRIDGE_PORT's (never a fixed 8767 under a set on other ports).
        assert h.call("nix.artifacts", 1, "edge.info")["port"] == edge_port
        target = h.call("nix.artifacts", 1, "artifacts.review_target", {"name": "board"})
        assert target["publishable"] is True and target["folder"].endswith("board")


def test_a_name_a_deleted_artifact_still_holds_is_refused(tmp_path, edge_port):
    publish = Publish()
    publish.held.add("old")
    with _start(tmp_path, publish) as h:
        with pytest.raises(Refused):
            h.call("nix.artifacts", 1, "artifacts.create", {"name": "old", "title": "Old"})


def test_without_nix_publish_a_name_is_held_and_nothing_is_public(tmp_path, edge_port):
    with _start(tmp_path, None) as h:
        with pytest.raises(Refused):
            h.call("nix.artifacts", 1, "artifacts.create", {"name": "board", "title": "Board"})


def test_a_delete_tells_the_others_and_forgets_its_public_choice(tmp_path, edge_port):
    publish = Publish()
    with _start(tmp_path, publish) as h:
        h.call("nix.artifacts", 1, "artifacts.create", {"name": "board", "title": "Board"})
        publish.public.add("board")
        assert h.call("nix.artifacts", 1, "artifacts.delete", {"name": "board"}) == {"ok": True}
        assert h.wait_published("ArtifactDeleted", timeout=15) == {"name": "board"}
        h.wait_until(lambda: "board" in publish.forgotten, timeout=15)
        with pytest.raises(Invalid):
            h.call("nix.artifacts", 1, "artifacts.delete", {"name": "board"})


def test_what_the_ai_shows_is_said_on_the_live_channel(tmp_path, edge_port):
    """2.5.0: artifacts_show says on the live channel which artifact it put in front (`nix.artifacts` `show`, its
    name), so Chat's screen opens it beside the chat (agent 2.9.0); a show that fails says nothing."""
    with _start(tmp_path, Publish()) as h:
        pushed: list[dict] = []
        h.add_peer("live", {"nix.live@1": {"push": lambda contract="", kind="", id=None: pushed.append(
            {"contract": contract, "kind": kind, **({"id": id} if id else {})})}})
        h.call("nix.artifacts", 1, "artifacts.create", {"name": "board", "title": "Board"})
        assert h.call_tool("artifacts_show", {"name": "board"})["is_error"] is False
        h.wait_until(lambda: {"contract": "nix.artifacts", "kind": "show", "id": "board"} in pushed, timeout=15)
        assert h.call_tool("artifacts_show", {"name": "nothing-here"})["is_error"] is True
        assert [p for p in pushed if p["kind"] == "show"] == [{"contract": "nix.artifacts", "kind": "show", "id": "board"}]


def test_the_machine_operations_refuse_a_person(tmp_path, edge_port):
    with _start(tmp_path, Publish()) as h:
        with pytest.raises(Refused):
            h.call("nix.artifacts", 1, "view.present", {"request": {"on": True}}, requester=OWNER, caller=DOOR)
        # A person's word from a plugin that is not the principal door is not believed (SEAMS.md 14:28): it is a
        # plugin asking, which these operations answer.
        answer = h.call("nix.artifacts", 1, "view.present", {"request": {"on": True}}, requester=OWNER)
        assert answer["status"] == "none"
        answer = h.call("nix.artifacts", 1, "view.present", {"request": {"on": True}},
                        requester={"who": "agent", "via": "mcp"})
        assert answer["status"] == "none"


def test_the_routes_answer_only_what_entrada_forwards(tmp_path, edge_port):
    with _start(tmp_path, Publish()) as h:
        status, _, _ = h.request("GET", "/artifacts")
        assert status == 404
        status, _, body = h.request("GET", "/artifacts", headers=_forwarded(h, OWNER))
        assert status == 200 and json.loads(body) == []
        status, headers, body = h.request("GET", "/.ech0/vcp.js")
        assert status == 200 and b"ech0" in body.lower()
        visitor = {**OWNER, "who": "outside"}
        status, _, _ = h.request("POST", "/lan/toggle", b'{"on": true}', headers=_forwarded(h, visitor))
        assert status == 403
        # Another plugin's own credential with the owner's click (audit A30): nobody.
        status, _, _ = h.request("GET", "/artifacts", headers=_forwarded(h, OWNER, caller="ech0-test"))
        assert status == 404


def test_the_edge_serves_a_folder_artifact_on_this_computer(tmp_path, edge_port):
    with _start(tmp_path, Publish()) as h:
        h.call("nix.artifacts", 1, "artifacts.create", {"name": "board", "title": "Board"})
        port = edge_port
        req = urllib.request.Request(f"http://127.0.0.1:{port}/", headers={"Host": f"board.localhost:{port}"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=10) as r:
            assert r.status == 200
            assert b"Board" in r.read()


def test_as_a_real_process(tmp_path, edge_port):
    with _start(tmp_path, Publish()) as h:
        assert sorted(t["name"] for t in h.tools()) == sorted(TOOLS)
        assert h.call("nix.artifacts", 1, "artifacts.create", {"name": "live", "title": "Live"})["name"] == "live"
        assert h.call("nix.artifacts", 1, "lan.get")["on"] is False
        status, _, body = h.request("GET", "/apps", headers=_forwarded(h, OWNER))
        assert status == 200 and json.loads(body) == []
        result = h.call_tool("artifacts", {"action": "list"})
        assert result["is_error"] is False and "live" in result["text"]


def test_the_store_operations_hand_files_as_a_folder_never_as_json(tmp_path, edge_port):
    with _start(tmp_path, Publish()) as h:
        assert h.call("nix.artifacts", 1, "store.slug_error", {"name": "Bad Name"})["error"]
        assert h.call("nix.artifacts", 1, "store.slug_error", {"name": "habits"}) == {"error": None}
        source = tmp_path / "package"
        source.mkdir()
        (source / "index.html").write_bytes(b"<p>habits</p>\r\n")
        manifest = {"name": "habits", "title": "Habits", "runtime": "static", "entry": "index.html"}
        made = h.call("nix.artifacts", 1, "store.import_package",
                      {"name": "habits", "source": str(source), "manifest": manifest, "author": "nix",
                       "message": "Install habits 1.0.0"})
        assert len(made["commit"]) == 40
        assert h.call("nix.artifacts", 1, "store.slug_error", {"name": "habits"})["error"]
        files = h.call("nix.artifacts", 1, "store.committed_files",
                       {"name": "habits", "files_max": 10, "bytes_max": 1 << 20})
        folder = Path(files["folder"])
        assert "index.html" in files["files"] and (folder / "index.html").read_bytes() == b"<p>habits</p>\r\n"
        assert folder.is_relative_to(tmp_path) and oct(folder.stat().st_mode & 0o777) == "0o700"
        assert h.call("nix.artifacts", 1, "store.remove_package", {"name": "habits"}) == {"removed": True}
        assert h.wait_published("ArtifactDeleted", timeout=15) == {"name": "habits"}


def test_the_owner_hand_off_host(tmp_path, edge_port):
    """`address.owner_host {label}` (audit A12): Entrada's `/ech0/handoff` sends the owner to the artifact's flat host,
    `<user>--<label>.<domain>`, only for a name the web reaches and only with an account."""
    with _start(tmp_path, Publish()) as h:
        h.call("nix.artifacts", 1, "artifacts.create", {"name": "board", "title": "Board"})
        assert h.call("nix.artifacts", 1, "address.owner_host", {"label": "board"}) is None  # signed out
        h.add_peer("account", {"nix.account@1": {
            "identity.get": {"signed_in": True, "owner": {"slug": "ana", "hostname": "ana.nix-ai.com",
                                                          "user_id": "u1", "public_url": None}},
            "plan.get": {"plan": "pro", "locked": False, "billing": True}}})
        h.deliver("OwnerSignedIn", {}, sender="account")
        _wait(lambda: h.call("nix.artifacts", 1, "address.owner_host", {"label": "board"}) is not None)
        assert h.call("nix.artifacts", 1, "address.owner_host", {"label": "board"}) == {"host": "ana--board.nix-ai.com"}
        for label in ("nothing", "Bad Name", "www", ""):
            assert h.call("nix.artifacts", 1, "address.owner_host", {"label": label}) is None


def test_an_event_is_believed_only_from_its_contracts_principal(tmp_path, edge_port):
    """SEAMS.md 14:33: OwnerSignedIn only from nix.account's principal (the harness's `account`); the same event from
    any other plugin is dropped without a word (no new identity.get)."""
    with _start(tmp_path, Publish()) as h:
        h.wait_until(lambda: h.calls_to("nix.account", "identity.get"), timeout=15)
        before = _settled(lambda: len(h.calls_to("nix.account", "identity.get")))
        h.deliver("OwnerSignedIn", {}, sender="ech0-test")
        assert _settled(lambda: len(h.calls_to("nix.account", "identity.get"))) == before
        h.deliver("OwnerSignedIn", {}, sender="account")
        h.wait_until(lambda: len(h.calls_to("nix.account", "identity.get")) > before, timeout=15)


def _settled(count, quiet=1.0, seconds=20.0):
    """The value once it has not changed for `quiet` seconds (the start's own asks, made off the caller's thread, may
    come late on a busy computer)."""
    import time

    end = time.monotonic() + seconds
    value, since = count(), time.monotonic()
    while time.monotonic() < end:
        time.sleep(0.05)
        now = count()
        if now != value:
            value, since = now, time.monotonic()
        elif time.monotonic() - since >= quiet:
            return value
    raise AssertionError("never settled")


def _wait(check, seconds=15.0):
    import time

    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.05)
    raise AssertionError("never true")


def test_the_apps_never_inherit_the_runtimes_secrets(monkeypatch):
    """SEAMS.md 14:00 (A14) and the brief: an app the person runs never gets ECH0_SHUTDOWN_TOKEN, ECH0_BASE_TOKEN or
    ECH0_PLUGIN_KEY, whatever this process's environment holds."""
    from backend.domain.rules import child_environment

    parent = {"PATH": "/bin", "HOME": "/h", "ECH0_SHUTDOWN_TOKEN": "s", "ECH0_BASE_TOKEN": "b", "ECH0_PLUGIN_KEY": "k",
              "ECH0_BASE_URL": "http://127.0.0.1:1", "LC_ALL": "C"}
    env = child_environment(parent, {"PORT": "1"}, agent_socket=True)
    assert env == {"PATH": "/bin", "HOME": "/h", "LC_ALL": "C", "PORT": "1"}


def test_the_panel_layer_reports_on_the_browsers_host_behind_the_door(tmp_path, edge_port):
    """requests/artifacts.md (nix-ui, 15:25): Entrada forwards with `Host` set to this plugin's endpoint and the
    browser's Host in `X-Forwarded-Host`. The layer's report from the owner's own page is matched against the
    browser's Host, so it is taken (204); a page of another origin is still refused (403)."""
    report = json.dumps({"v": 1, "view": "A" * 22, "url": "http://127.0.0.1:8766/v1/inicio", "title": "ECH0",
                         "visible": True, "focused": True}).encode()
    with _start(tmp_path, Publish(), mode="thread") as h:
        page = {**_forwarded(h, OWNER), "X-Forwarded-Host": "127.0.0.1:8766", "Sec-Fetch-Site": "same-origin",
                "Content-Type": "application/json"}
        status, _, body = h.request("POST", "/.ech0/vcp/report", report, headers={**page, "Origin": "http://127.0.0.1:8766"})
        assert status == 204, body
        status, _, _ = h.request("POST", "/.ech0/vcp/report", report, headers={**page, "Origin": "http://evil.example"})
        assert status == 403
        # The owner's preview names the layer's script on the browser's Host, not the plugin's endpoint.
        (tmp_path / "artifacts").mkdir(exist_ok=True)
        (tmp_path / "artifacts" / "a.html").write_text("<p>a</p>")
        status, _, body = h.request("GET", "/artifacts/a.html",
                                    headers={**_forwarded(h, OWNER), "X-Forwarded-Host": "127.0.0.1:8766",
                                             "Sec-Fetch-Dest": "document"})
        assert status == 200 and b'src="http://127.0.0.1:8766/.ech0/vcp.js"' in body


def test_with_bridge_port_zero_every_address_names_the_port_the_edge_took(tmp_path, monkeypatch):
    """ECH0_BRIDGE_PORT=0: the system picks the edge's port. edge.info, the apps' local_url and the layer's script
    once said 8767 (the edge golden found it: the page pointed at a port nobody listened on)."""
    monkeypatch.setenv("ECH0_BRIDGE_PORT", "0")
    with _start(tmp_path, Publish(), mode="thread") as h:
        port = h.call("nix.artifacts", 1, "edge.info")["port"]
        assert port not in (0, 8767)
        assert h.call("nix.artifacts", 1, "lan.get")["example"].endswith(f":{port}/")
        # The edge listens there (signed out it answers 503, as 0.35.0's did without an account).
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(f"GET / HTTP/1.1\r\nHost: board.localhost:{port}\r\nConnection: close\r\n\r\n".encode())
            assert s.recv(64).startswith(b"HTTP/1.1 ")


def test_the_share_card_folds_a_loose_file_only_on_the_owners_click(tmp_path, edge_port):
    """2.7.2 (Hector, 21-dec-2026: «¿no se supone que automáticamente sea listo para compartir?»): `artifacts.fold`
    turns a loose file into a folder artifact, so the Share card publishes it with no word to the AI; only the owner's
    click from the door asks it, as POST /artifacts/<name>/fold did. The new folder starts private."""
    with _start(tmp_path, Publish()) as h:
        h.call("nix.artifacts", 1, "artifacts.create", {"name": "board", "title": "Board"})
        store = Path(h.call("nix.artifacts", 1, "artifacts.review_target", {"name": "board"})["folder"]).parent
        (store / "weekly.html").write_text("<!doctype html><title>Weekly</title><p>hola</p>", encoding="utf-8")
        assert {"name": "weekly.html", "kind": "file"} in [{"name": r["name"], "kind": r["kind"]}
                                                           for r in h.call("nix.artifacts", 1, "artifacts.list")]
        for who, caller in ((OWNER, "cloud-drive"), ({"who": "agent", "via": "mcp"}, DOOR),
                            ({**OWNER, "click": False}, DOOR)):
            with pytest.raises(Refused):
                h.call("nix.artifacts", 1, "artifacts.fold", {"name": "weekly.html"}, requester=who, caller=caller)
        assert (store / "weekly.html").is_file()
        folded = h.call("nix.artifacts", 1, "artifacts.fold", {"name": "weekly.html"}, requester=OWNER, caller=DOOR)
        assert folded == {"name": "weekly", "siblings": []}
        rows = {r["name"]: r for r in h.call("nix.artifacts", 1, "artifacts.list")}
        assert "weekly.html" not in rows and rows["weekly"]["kind"] == "folder" and rows["weekly"]["public"] is False
        assert "hola" in (store / "weekly" / "index.html").read_text(encoding="utf-8")
        with pytest.raises(Invalid):
            h.call("nix.artifacts", 1, "artifacts.fold", {"name": "weekly.html"}, requester=OWNER, caller=DOOR)
