"""The edge against 0.35.0's golden (tests/golden/artifacts_edge.json at f34e5974, copied here as
artifacts_edge_0350.json): the plugin as the base starts it (the harness; nix-publish, nix-sign-in and Entrada as
fakes that say what 0.35.0's home said), the same folder artifacts and running app, the same requests on the edge's
own port; status line, every header (Date and Server aside) and the body compared.

What is not here, and why (written, never silent):
- the store-installed artifact (two rows): whether a name is a store package is nix-marketplace's `pages.state` since
  2.0.0 (adapters/store_pages.py, fail closed to the install record); its pages are pinned by
  tests/artifacts_tests/test_store_preview.py and the store pages' tests, not by a fake marketplace here.
- `<port>` and `<home>` are this run's, written as in the golden.
"""

from __future__ import annotations

import hashlib
import json
import re
import socket
import sys
import textwrap
from pathlib import Path

import pytest

from ech0_plugin.testing import Harness

from backend.adapters.git import store as artifact_store

PLUGIN = Path(__file__).resolve().parents[2]
GOLDEN = json.loads((Path(__file__).parent / "artifacts_edge_0350.json").read_text(encoding="utf-8"))
PY = sys.executable
WEB = "ana.nix-ai.com"
LAN = "mac-mini.local"
CF = "Cf-Connecting-Ip: 1.2.3.4\r\n"
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x01\x00\x01"
DUMP = __import__("os").environ.get("ARTIFACTS_GOLDEN_DUMP")
SKIPPED = {"this computer: the store-installed artifact", "the web: the store-installed artifact is not published"}
APP = textwrap.dedent('''
    import os
    from http.server import BaseHTTPRequestHandler, HTTPServer
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            body = ("app at " + self.path).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Set-Cookie", "a=1; Path=/")
            self.send_header("Set-Cookie", "b=2; Domain=nix-ai.com")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *a): pass
    HTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
''')
_ID = re.compile(r"\b[0-9A-HJKMNP-TV-Z]{26}\b")
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?")
_NONCE = re.compile(r"nonce-[A-Za-z0-9+/=_-]{8,}|nonce=\"[A-Za-z0-9+/=_-]{8,}\"")
_HEX40 = re.compile(r"\b[0-9a-f]{40}\b|\b[0-9a-f]{12}\b")
_CLOCK = re.compile(r'("(?:modified|time|at)": )[0-9]+(?:\.[0-9]+)?')


class _Plain:
    def __init__(self, home: Path, ports) -> None:
        self.home, self.real = str(home), str(Path(home).resolve())
        self.ports = [str(p) for p in ports if p]
        self.ids: dict[str, str] = {}

    def __call__(self, text: str) -> str:
        text = text.replace(self.real, "<home>").replace(self.home, "<home>")
        for port in self.ports:
            text = re.sub(rf"(?<=:){port}\b", "<port>", text)
        text = _ID.sub(lambda m: self.ids.setdefault(m.group(0), f"<id{len(self.ids) + 1}>"), text)
        text = _HEX40.sub("<commit>", text)
        text = _NONCE.sub("nonce-<nonce>", text)
        text = _CLOCK.sub(lambda m: m.group(1) + '"<clock>"', text)
        return _TIME.sub("<time>", text)


def _raw(port: int, data: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
        s.sendall(data)
        out = b""
        while True:
            b = s.recv(65536)
            if not b:
                break
            out += b
    return out


def _answer(port, host, path, extra, plain) -> dict:
    raw = _raw(port, f"GET {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n{extra}\r\n".encode())
    head, _, body = raw.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    headers = [[plain(n.strip()), plain(v.strip())] for n, _, v in (line.partition(":") for line in lines[1:])
               if n.strip().lower() not in ("date", "server")]
    try:
        shown = {"text": plain(body.decode("utf-8"))}
    except UnicodeDecodeError:
        shown = {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}
    return {"status": plain(lines[0]), "headers": headers, "body": shown}


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _peers(root: Path) -> dict:
    visible = {"site", "eco"}

    def clean(name, rel):
        try:
            return {"sha256": _digest((root / name / rel).read_bytes())}
        except OSError:
            return {"sha256": None}

    return {
        "nix.publish@1": {
            "gate.visible": lambda name, folder=None: {"visible": name in visible, "reviewing": False},
            "gate.clean_digest": clean,
            "rows.decorate": lambda names: {},
            "publications.get": lambda name: {"name": name, "public": name in visible},
            "publications.forget": lambda names: {"forgotten": list(names)},
            "publications.holds_entry": lambda name: False,
            "publications.sweep": lambda existing: {"forgotten": []},
            "publications.known": lambda: {"names": sorted(visible), "migrated_app_flags": True},
            "publications.adopt": lambda names, mark_flags=False: {"adopted": []},
            "publications.entries": lambda names: {},
            "publications.restore": lambda entries: {"restored": []},
            "publications.drop": lambda names, unmark_flags=False: True,
        },
        # 0.35.0's golden fixture gave the edge no panel origins (Proxy's default), so its layer tag says
        # data-ech0-panel="": the same here.
        "nix.entry@1": {"panel.origins": {"origins": []},
                        "owner_session.check": lambda label, token: False,
                        "handoff.redeem": lambda code, label: None},
        "nix.account@1": {"identity.get": {"signed_in": True, "owner": {"slug": "ana", "hostname": WEB,
                                                                         "user_id": "42",
                                                                         "public_url": f"https://{WEB}"}},
                          "plan.get": {"plan": "pro", "locked": False, "billing": False, "apps_allowed": True}},
    }


@pytest.fixture
def edge(tmp_path, monkeypatch):
    monkeypatch.setenv("ECH0_BRIDGE_PORT", "0")
    user = tmp_path / "user"
    user.mkdir()
    monkeypatch.setenv("HOME", str(user))
    home = tmp_path / "home"
    home.mkdir()
    root = home / "artifacts"
    with Harness(PLUGIN, peers=_peers(root), home=home, mode="thread", start_timeout=90.0).start():
        pass  # the migrations run once on an empty home, as 0.35.0's had
    for slug, files in (("site", {"index.html": "<p>site</p>\n", "css/a.css": "body { color: red }\n"}),
                        ("draft", {"index.html": "<p>draft</p>\n"}),
                        ("notes", {"notes.md": "# Notes\n\nA line.\n"})):
        artifact_store.create(root, slug, slug.title())
        artifact_store.write(root, slug, [{"path": p, "content": c} for p, c in files.items()], "files")
    (root / "site" / "img").mkdir()
    (root / "site" / "img" / "x.png").write_bytes(PNG)
    if (root / "notes" / "index.html").exists():
        (root / "notes" / "index.html").unlink()
    artifact_store.create(root, "eco", "Eco")
    (root / "eco" / "app.py").write_text(APP)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        app_port = s.getsockname()[1]
    with Harness(PLUGIN, peers=_peers(root), home=home, mode="thread", start_timeout=90.0).start() as h:
        lan = sys.modules["backend.adapters.lan"]
        monkeypatch.setattr(lan, "lan_zone", lambda hostname=None: LAN)
        asked = len(h.calls_to("nix.account", "plan.get"))
        h.deliver("OwnerSignedIn", {}, sender="account")
        # The account is asked again off the event's thread: wait for that ask, then for its answer to be kept.
        h.wait_until(lambda: len(h.calls_to("nix.account", "plan.get")) > asked, timeout=15)
        serve = {"action": "start", "name": "eco", "command": f'"{PY}" app.py', "cwd": str(root / "eco"),
                 "port": app_port}
        # The answer of that ask is kept a moment after it is made: the first start may still see no plan.
        started = h.wait_until(lambda: (lambda r: None if r.get("is_error") else r)(h.call_tool("serve", serve)),
                               timeout=15)
        assert not started.get("is_error"), started
        port = h.call("nix.artifacts", 1, "edge.info")["port"]
        yield h, port, home, app_port
        h.call_tool("serve", {"action": "stop", "name": "eco"})


ASKS = (
    ("this computer: a folder artifact's page", "site.localhost", "/", "Sec-Fetch-Dest: document\r\n"),
    ("this computer: its stylesheet", "site.localhost", "/css/a.css", ""),
    ("this computer: its picture", "site.localhost", "/img/x.png", ""),
    ("this computer: a file that is not there", "site.localhost", "/nope.html", ""),
    ("this computer: the built-in viewer", "notes.localhost", "/", "Sec-Fetch-Dest: document\r\n"),
    ("this computer: a private one is the owner's", "draft.localhost", "/", ""),
    ("this computer: a missing name", "ghost.localhost", "/", ""),
    ("this computer: a reserved name", "api.localhost", "/", ""),
    ("this computer: the app that runs", "eco.localhost", "/hello?x=1", ""),
    ("the web: a published artifact", "ana--site.nix-ai.com", "/", CF + "Sec-Fetch-Dest: document\r\n"),
    ("the web: its stylesheet", "ana--site.nix-ai.com", "/css/a.css", CF),
    ("the web: a private one is missing", "ana--draft.nix-ai.com", "/", CF),
    ("the web: a missing name", "ana--ghost.nix-ai.com", "/", CF),
    ("the web: a published app", "ana--eco.nix-ai.com", "/hello", CF),
    ("the web: the router's form", "ROUTER", "/", CF + "X-Ech0-Router-Hop: 1\r\nX-Ech0-Host: ana--site.nix-ai.com\r\n"),
    ("the web: a nested name", f"site.{WEB}", "/", CF),
    ("the local network: a folder artifact", f"site.{LAN}", "/", ""),
    ("path mode: the app", "127.0.0.1", "/app/eco/x", ""),
)


def test_the_edge_answers_as_0350_did(edge):
    from backend.domain import rules

    h, port, home, app_port = edge
    plain = _Plain(home, (port, app_port))
    moved = []
    for label, host, path, extra in ASKS:
        if host == "ROUTER":
            host = rules.ROUTER_HOST
        if host == "127.0.0.1" or host.endswith(".localhost"):
            host = f"{host}:{port}"
        got = _answer(port, host, path, extra, plain)
        want = GOLDEN[label]
        if got != want and DUMP:
            Path(DUMP, label.replace("/", "_").replace(" ", "_") + ".now").write_text(got["body"].get("text", ""))
            Path(DUMP, label.replace("/", "_").replace(" ", "_") + ".was").write_text(want["body"].get("text", ""))
        if got != want:
            moved.append(f"{label}:\n   now    {json.dumps(got, ensure_ascii=False)[:900]}\n"
                         f"   0.35.0 {json.dumps(want, ensure_ascii=False)[:900]}")
    assert not moved, "\n\n".join(moved)
    assert set(GOLDEN) - {label for label, *_ in ASKS} == SKIPPED
