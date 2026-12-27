"""The routes artifacts still serves itself, against 0.35.0's panel golden (tests/golden/artifacts_panel.json at
f34e5974, copied here as artifacts_panel_0350.json), through the plugin's own HTTP as Entrada forwards it.

Which entries, and why the others are not here (written, never silent):
- replayed: the owner's file route (`/artifacts/<name>`), `/canvas`, `/apps`, `/apps/<name>/logs`,
  `/apps/<name>/<action>`, `/lan`, `/lan/toggle`, each as the owner here, the owner from afar (`via: tunnel`) and
  another person (`who: outside`).
- not here: what 0.35.0 answered before reaching these routes is the door's now (401 «from afar» without a session,
  the machine door's 404 for `/apps/agent` and `/vcp/*`, which became `apps.agent` / `view.*` of nix.artifacts@1 for
  the AI and plugins only); `/artifacts/<name>/visibility` is nix-publish's `publications.set` (its own tests).
- the headers: compared for the file route's pages (what the browser's frame relies on: type, sandbox, nosniff, cache,
  Vary, Location); a JSON answer's are not (the door writes its own; the plugin adds `no-store`), only status and body.
- decided: `POST /apps/<name>/<action>` by someone who is not the owner. 0.35.0 asked no owner there, so another
  signed-in person reached the app's lookup (400 for a missing app); 2.0.0's owner writes need `who: owner`
  (seams/artifacts.md, HTTP): refused first, 403, in 0.35.0's form of words. `DECIDED` holds it.
"""

from __future__ import annotations

import base64
import http.client
import json
import re
import sys
from pathlib import Path

import pytest

from ech0_plugin.testing import Harness

from golden.test_contract_golden import DOOR, _peers, home  # noqa: F401  (0.35.0's panel_home, pre-migrated)

PLUGIN = Path(__file__).resolve().parents[2]
GOLDEN = json.loads((Path(__file__).parent / "artifacts_panel_0350.json").read_text(encoding="utf-8"))
HERE_OWNER = {"who": "owner", "via": "panel", "click": True, "session": None, "agent": None, "off_computer": False}
AFAR_OWNER = {"who": "owner", "via": "tunnel", "click": True, "session": "s1", "agent": None, "off_computer": True}
OTHER = {"who": "outside", "via": "panel", "click": False, "session": None, "agent": None, "off_computer": False}
LAN = "mac-mini.local"
_CLOCK = re.compile(r'("(?:modified|time|at)": )[0-9]+(?:\.[0-9]+)?')
DECIDED = {"POST /apps/ghost/stop not the owner": (403, '{"error": "only the owner can start or stop an app"}')}
FILE_HEADERS = ("Content-Type", "Content-Security-Policy", "X-Content-Type-Options", "Cache-Control", "Vary", "Location")


def _forwarded(h: Harness, requester: dict) -> dict:
    from ech0_plugin.credential import credential

    value = base64.urlsafe_b64encode(json.dumps(requester).encode()).decode().rstrip("=")
    return {"ECH0-Caller": f"{DOOR} {credential(h.key.hex().encode(), DOOR)}", "ECH0-Requester": value,
            "X-Forwarded-Host": "localhost:8766"}


def test_the_routes_answer_as_0350_did(home, monkeypatch):  # noqa: F811
    found: dict[str, tuple] = {}
    with Harness(PLUGIN, peers=_peers(), home=home, mode="thread", start_timeout=90.0).start() as h:
        edge = h.call("nix.artifacts", 1, "edge.info")["port"]
        lan = sys.modules["backend.adapters.lan"]
        monkeypatch.setattr(lan, "lan_zone", lambda hostname=None: LAN)

        def record(label, method, path, body=None, who=HERE_OWNER):
            data = json.dumps(body).encode() if body is not None else None
            headers = {**_forwarded(h, who), **({"Content-Type": "application/json"} if data is not None else {})}
            # http.client, not the harness's opener: a 302 is the answer, never followed.
            endpoint = h._need_endpoint().split("://", 1)[1]
            conn = http.client.HTTPConnection(endpoint, timeout=30)
            try:
                conn.request(method, path, body=data, headers=headers)
                r = conn.getresponse()
                status, answer, raw = r.status, dict(r.getheaders()), r.read()
            finally:
                conn.close()
            text = _CLOCK.sub(lambda m: m.group(1) + '"<clock>"', raw.decode("utf-8"))
            # The edge's port this run (the system's pick), written as 0.35.0's 8767.
            text = re.sub(rf"(?<=:){edge}\b", "8767", text)
            kept = {k: v for k, v in answer.items() if k in FILE_HEADERS}
            found[label] = (status, text, kept)

        record("GET /artifacts/nota.html", "GET", "/artifacts/nota.html")
        record("GET /artifacts/datos.json", "GET", "/artifacts/datos.json")
        record("GET /artifacts/site", "GET", "/artifacts/site")
        record("GET /artifacts/site/", "GET", "/artifacts/site/")
        record("GET /artifacts/site/index.html (nothing else under it)", "GET", "/artifacts/site/index.html")
        record("GET /artifacts/nope.html", "GET", "/artifacts/nope.html")
        record("GET /artifacts/../memory.db", "GET", "/artifacts/%2e%2e/memory.db")
        record("GET /artifacts/nota.html the owner from afar", "GET", "/artifacts/nota.html", who=AFAR_OWNER)
        record("GET /canvas the owner from afar", "GET", "/canvas", who=AFAR_OWNER)
        record("GET /apps the owner from afar", "GET", "/apps", who=AFAR_OWNER)
        record("GET /lan the owner from afar", "GET", "/lan", who=AFAR_OWNER)
        record("POST /apps/ghost/reveal the owner from afar", "POST", "/apps/ghost/reveal", {}, AFAR_OWNER)
        record("GET /canvas (nothing shown)", "GET", "/canvas")
        (home / "canvas.json").write_text(json.dumps({"show": "nota.html", "at": 1.5}), encoding="utf-8")
        record("GET /canvas (a file shown)", "GET", "/canvas")
        record("GET /apps", "GET", "/apps")
        record("GET /apps/ghost/logs", "GET", "/apps/ghost/logs")
        record("POST /apps/ghost/stop", "POST", "/apps/ghost/stop", {})
        record("POST /apps/ghost/fly", "POST", "/apps/ghost/fly", {})
        record("GET /lan", "GET", "/lan")
        record("POST /lan/toggle a bad body", "POST", "/lan/toggle", {"on": "yes"})
        record("POST /lan/toggle not the owner", "POST", "/lan/toggle", {"on": True}, OTHER)
        record("POST /apps/ghost/stop not the owner", "POST", "/apps/ghost/stop", {}, OTHER)

    moved = []
    for label, (status, text, headers) in found.items():
        was = GOLDEN[label]
        want_status, want_text = DECIDED.get(label, (was["status"], was["body"]["text"].replace("<port>", "8767")))
        same = (status, text) == (want_status, want_text)
        if same and label.startswith("GET /artifacts/") and status in (200, 302):
            want_headers = {k: v for k, v in was["headers"] if k in FILE_HEADERS and k != "Content-Type"
                            or k == "Content-Type" and status != 404}
            got_headers = {k: v for k, v in headers.items() if k != "Content-Type" or status != 404}
            same = got_headers == want_headers
            text = f"{text} {got_headers}"
            want_text = f"{want_text} {want_headers}"
        if not same:
            moved.append(f"{label}: {status} {text[:300]!r}\n   0.35.0 {want_status} {want_text[:300]!r}")
    assert not moved, "\n".join(moved)
