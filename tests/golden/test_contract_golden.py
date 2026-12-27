"""nix.artifacts v1 against 0.35.0's golden (tests/golden/artifacts_contract.json at f34e5974, copied here as
artifacts_contract_0350.json): the same home, the same calls, through the plugin as the base starts it (the harness,
the principal door's requester), and every result compared with what 0.35.0 answered.

What may differ, and why (written, never silent):
- the status of an error: the wire has four kinds and the door maps them to statuses (SEAMS.md section 2, «Error kinds
  map to today's statuses»): a missing artifact or group, 0.35.0's 404, is `invalid` (400) with the same words; a view
  that is not open, 0.35.0's 409, is `refused` (403) with the same words. `DECIDED` lists each.
- the body's envelope: 0.35.0's `/api/v1/artifacts/<op>` wrapped a result as `{"contract", "version", "result"}`; the
  door (Entrada's `/api/c`) does that now. Only `result` and the error's words are the plugin's, and those are compared.
- a folder row's public columns (`public`, `scan`, `web_url`, `public_address`, `remote_url`) are nix-publish's
  `rows.decorate` since 2.0.0 (here a fake that knows no account): nix-publish's own tests pin them
  (tests/test_nix_publish_plugin.py: the hand-off `web_url` of a signed-in owner). They are left out on both sides.
- the routes that are not the contract (`GET /artifacts`, `/artifacts/<name>/reveal|delete`) are compared through the
  plugin's own HTTP with the door's headers, as Entrada forwards them.
"""

from __future__ import annotations

import base64
import json
import os
import re
import sys
from pathlib import Path

import pytest

from ech0_plugin import CallError
from ech0_plugin.testing import Harness

from backend.adapters.git import store as artifact_store

PLUGIN = Path(__file__).resolve().parents[2]
GOLDEN = json.loads((Path(__file__).parent / "artifacts_contract_0350.json").read_text(encoding="utf-8"))
DOOR = "entry"
OWNER = {"who": "owner", "via": "panel", "click": True, "session": "s1", "agent": None, "off_computer": False}
# 0.35.0's status → the door's, for an error of the same words (SEAMS.md section 2).
DECIDED = {404: 400, 409: 403}
KIND_STATUS = {"unavailable": 503, "refused": 403, "invalid": 400, "failed": 500}
DECORATED = ("public", "scan", "web_url", "public_address", "remote_url")
_CLOCK = re.compile(r'("(?:modified|time|at)": )[0-9]+(?:\.[0-9]+)?')
_HEX40 = re.compile(r"\b[0-9a-f]{40}\b|\b[0-9a-f]{12}\b")


_EDGE = {"port": None}


def _plain(value, home: Path, group: str):
    text = json.dumps(value, ensure_ascii=False)
    text = text.replace(str(home.resolve()), "<home>").replace(str(home), "<home>")
    if group:
        text = text.replace(group, "<group>")
    text = _HEX40.sub("<commit>", text)
    if _EDGE["port"]:
        # The edge's port this run (ECH0_BRIDGE_PORT=0: the system's pick), written as 0.35.0's 8767.
        text = re.sub(rf"(?<=:){_EDGE['port']}\b", "8767", text)
    text = _CLOCK.sub(lambda m: m.group(1) + '"<clock>"', text)
    return json.loads(text)


def _undecorated(value):
    if isinstance(value, list):
        return [_undecorated(v) for v in value]
    if isinstance(value, dict) and value.get("kind") == "folder":
        return {k: v for k, v in value.items() if k not in DECORATED}
    return value


def _wanted(label: str) -> tuple[int, object]:
    """0.35.0's status and what the plugin owns of its body: `result`, or the error's words."""
    entry = GOLDEN[label]
    body = json.loads(entry["body"]["text"])
    if entry["status"] == 200:
        return 200, body.get("result", body) if isinstance(body, dict) and "contract" in body else body
    return entry["status"], body["error"]


class Publish:
    def table(self) -> dict:
        return {
            "gate.visible": lambda name, folder=None: {"visible": False, "reviewing": False},
            "gate.clean_digest": lambda name, rel: {"sha256": None},
            "rows.decorate": lambda names: {n: {"public": False, "scan": None, "web_url": None,
                                                "public_address": None, "remote_url": None} for n in names},
            "publications.get": lambda name: {"name": name, "public": False},
            "publications.forget": lambda names: {"forgotten": list(names)},
            "publications.holds_entry": lambda name: False,
            "publications.sweep": lambda existing: {"forgotten": []},
            "publications.known": lambda: {"names": [], "migrated_app_flags": True},
            "publications.adopt": lambda names, mark_flags=False: {"adopted": []},
            "publications.entries": lambda names: {},
            "publications.restore": lambda entries: {"restored": []},
            "publications.drop": lambda names, unmark_flags=False: True,
        }


@pytest.fixture
def home(tmp_path, monkeypatch):
    """0.35.0's panel_home: two folder artifacts (one with a secret) and two loose files, the newest first, on a home
    whose migrations already ran (as 0.35.0's had: the plugin starts once on it empty first)."""
    monkeypatch.setenv("ECH0_BRIDGE_PORT", "0")
    user = tmp_path / "user"  # the first migration looks in the user's home for older artifacts: never the real one
    user.mkdir()
    monkeypatch.setenv("HOME", str(user))
    home = tmp_path / "home"
    home.mkdir()
    with Harness(PLUGIN, peers=_peers(), home=home, mode="thread", start_timeout=90.0).start():
        pass
    root = home / "artifacts"
    root.mkdir(exist_ok=True)
    artifact_store.create(root, "site", "Site")
    artifact_store.write(root, "site", [{"path": "index.html", "content": "<p>ok</p>"}], "ok")
    artifact_store.create(root, "leak", "Leak")
    artifact_store.write(root, "leak", [{"path": "index.html", "content": "<p>AKIA" + "IOSFODNN7EXAMPLE</p>"}], "leak")
    (root / "nota.html").write_text("<h1>Nota</h1>\n", encoding="utf-8")
    (root / "datos.json").write_text('{"a": 1}\n', encoding="utf-8")
    for at, loose in enumerate(("nota.html", "datos.json")):
        os.utime(root / loose, (4_000_000_000 + at, 4_000_000_000 + at))
    return home


def _peers() -> dict:
    return {"nix.publish@1": Publish().table(),
            "nix.entry@1": {"panel.origins": {"origins": ["http://127.0.0.1:8766"]},
                            "owner_session.check": lambda label, token: False,
                            "handoff.redeem": lambda code, label: None},
            "nix.account@1": {"identity.get": {"signed_in": False, "owner": None},
                              "plan.get": {"plan": None, "locked": True, "billing": False}}}


def _forwarded(h: Harness) -> dict:
    from ech0_plugin.credential import credential

    value = base64.urlsafe_b64encode(json.dumps(OWNER).encode()).decode().rstrip("=")
    return {"ECH0-Caller": f"{DOOR} {credential(h.key.hex().encode(), DOOR)}", "ECH0-Requester": value,
            "Content-Type": "application/json"}


def test_the_contract_answers_as_0350_did(home, monkeypatch):
    revealed: list[str] = []

    def reveal(self, target):
        revealed.append(str(Path(target).relative_to(home)))
        return None

    peers = _peers()
    found: dict[str, tuple[int, object]] = {}
    group = ""
    with Harness(PLUGIN, peers=peers, home=home, mode="thread", start_timeout=90.0).start() as h:
        _EDGE["port"] = h.call("nix.artifacts", 1, "edge.info")["port"]
        # The harness imports the plugin afresh: the file manager is faked on the class it loaded (never Finder).
        monkeypatch.setattr(sys.modules["backend.engine"].Engine, "_mostrar_en_carpeta", reveal)

        def ask(label, op, body=None):
            try:
                result = h.call("nix.artifacts", 1, op, body or {}, requester=OWNER, caller=DOOR)
                found[label] = (200, _plain(result, home, group))
            except CallError as err:
                found[label] = (KIND_STATUS[err.kind], err.message)
            return found[label]

        def route(label, method, path):
            status, _, body = h.request(method, path, b"{}" if method == "POST" else None, headers=_forwarded(h))
            data = json.loads(body)
            found[label] = (status, data["error"] if status != 200 and isinstance(data, dict) and "error" in data
                            else _plain(data, home, group))

        route("GET /artifacts", "GET", "/artifacts")
        ask("artifacts.list", "artifacts.list")
        ask("artifacts.pin site", "artifacts.pin", {"name": "site", "pinned": True})
        ask("artifacts.pin a bad flag", "artifacts.pin", {"name": "site", "pinned": "yes"})
        ask("artifacts.pin a missing name", "artifacts.pin", {"name": "nope", "pinned": True})
        status, made = ask("artifacts.groups.create", "artifacts.groups.create", {"name": "Trabajo"})
        group = made["id"] if status == 200 else "none"
        found["artifacts.groups.create"] = (status, _plain(made, home, group))
        ask("artifacts.groups.create an empty name", "artifacts.groups.create", {"name": ""})
        ask("artifacts.groups.list", "artifacts.groups.list")
        ask("artifacts.set_group site", "artifacts.set_group", {"name": "site", "group": group})
        ask("artifacts.set_group a missing group", "artifacts.set_group", {"name": "site", "group": "nope"})
        ask("artifacts.groups.rename", "artifacts.groups.rename", {"id": group, "name": "Casa"})
        ask("artifacts.list pinned and grouped", "artifacts.list")
        ask("artifacts.present a missing name", "artifacts.present", {"name": "nope", "on": True})
        ask("artifacts.present a bad flag", "artifacts.present", {"name": "site", "on": "yes"})
        ask("artifacts.present without a live view", "artifacts.present", {"name": "site", "on": True})
        ask("artifacts.reveal a missing name", "artifacts.reveal", {"name": "nope"})
        ask("artifacts.reveal a folder artifact", "artifacts.reveal", {"name": "site"})
        ask("artifacts.reveal a loose file", "artifacts.reveal", {"name": "nota.html"})
        route("POST /artifacts/site/reveal", "POST", "/artifacts/site/reveal")
        route("POST /artifacts/nope/reveal", "POST", "/artifacts/nope/reveal")
        ask("canvas.get", "canvas.get")
        ask("apps.list", "apps.list")
        ask("apps.logs of a missing app", "apps.logs", {"name": "ghost"})
        ask("artifacts.delete a missing name", "artifacts.delete", {"name": "nope"})
        ask("artifacts.delete a loose file", "artifacts.delete", {"name": "datos.json"})
        route("POST /artifacts/nope/delete", "POST", "/artifacts/nope/delete")
        route("POST /artifacts/leak/delete (a folder artifact)", "POST", "/artifacts/leak/delete")
        ask("artifacts.groups.delete", "artifacts.groups.delete", {"id": group})
        ask("artifacts.groups.delete a missing group", "artifacts.groups.delete", {"id": group})
        ask("artifacts.list at the end", "artifacts.list")

    moved = []
    if os.environ.get("ARTIFACTS_GOLDEN_DUMP"):  # to read a changed answer whole
        Path(os.environ["ARTIFACTS_GOLDEN_DUMP"]).write_text(json.dumps(found, indent=1, ensure_ascii=False))
    for label, (status, got) in found.items():
        was, wanted = _wanted(label)
        expected_status = was if label.startswith(("GET ", "POST ")) else DECIDED.get(was, was)
        got, wanted = _undecorated(got), _undecorated(wanted)
        if (status, got) != (expected_status, wanted):
            moved.append(f"{label}: {status} {json.dumps(got, ensure_ascii=False)[:400]}\n   0.35.0 {was} "
                         f"{json.dumps(wanted, ensure_ascii=False)[:400]}")
    assert not moved, "\n".join(moved)
    assert revealed == GOLDEN["what reached the file manager"]
    root = home / "artifacts"
    trash = home / "artifacts-trash"
    organization = json.loads((home / "artifact-organization.json").read_text(encoding="utf-8"))
    disk = {"artifacts/": sorted(p.name for p in root.iterdir()),
            "artifacts-trash/ (names)": sorted(p.name.rsplit("-", 1)[0] for p in trash.iterdir()),
            "artifact-organization.json": organization,
            "canvas.json": None if not (home / "canvas.json").exists() else "written"}
    assert disk == GOLDEN["the disk at the end"]
