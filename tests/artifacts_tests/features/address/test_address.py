"""The bridge: one subdomain per artifact, routed by the Host header.

Every row talks to a real `proxy_apps.Proxy` on an ephemeral loopback port,
over a store in `tmp_path`, with fake hosts only (`*.localhost`, a fake LAN
zone and a fake account hostname). No network, no real APPDATA.
"""

import ast
import asyncio
import ipaddress
import json
import os
import re
import secrets
import socket
import struct
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from fences import WildcardBind
from artifacts_tests.features.lan.test_lan import ADDRS, ZONE, FakeSocket, query
from test_proxy_apps import ECO, WS, pedir

from backend.domain import rules as artifact_rules

from backend.adapters.runner import runs as apps
from backend.adapters.git import store as artifact_store
from backend.features.address import handler as bridge
from backend.adapters import lan as lan_names
from backend.features.owner_handoff import handler as owner_handoff
from backend.adapters import proxy as proxy_apps
from backend.features.layer import handler as vcp

from artifacts_tests.features.address import web_peers

# The names the edge's tests read their peers by: the `web` and `engine_core` fixtures set them to nix-publish's and
# Entrada's stand-ins (web_peers.py) and to the plugin's engine, so each test body is the one that pinned 0.35.0.
control = publishing = Account = _digest = None
PLUGIN_ROOT = Path(__file__).resolve().parents[4]

PY = sys.executable
WEB = "ana.nix-ai.com"
LAN = "mac-mini.local"
CF = "Cf-Connecting-Ip: 1.2.3.4\r\n"
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x01\x00\x01"

# An app that sets one host cookie and two cookies with a Domain attribute.
COOKIES = textwrap.dedent('''
    import os
    from http.server import BaseHTTPRequestHandler, HTTPServer
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Set-Cookie", "a=1; Path=/; HttpOnly")
            self.send_header("Set-Cookie", "b=2; DoMain=nix-ai.com")
            self.send_header("Set-Cookie", "c=3; Path=/; domain =evil.test")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")
        def log_message(self, *a): pass
    HTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
''')


def _folder_artifact(root, slug, title=None, files=None, manifest=None):
    artifact_store.create(root, slug, title or slug.title())
    folder = root / slug
    for rel, data in (files or {}).items():
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
    if manifest:
        (folder / artifact_store.MANIFEST).write_text(json.dumps({"name": slug, "title": title or slug.title(),
                                                                  **manifest}))
    return folder


@pytest.fixture
def store(tmp_path):
    root = tmp_path / "artifacts"
    _folder_artifact(root, "site", files={
        "css/a.css": "body { color: red }\n",
        "img/x.png": PNG,
        "docs/index.html": "<p>docs</p>",
        "blob.bin": b"\x00\x01\x02",
    })
    _folder_artifact(root, "vision", files={"vision.html": "<p>vision</p>"}, manifest={"entry": "vision.html"})
    for slug, code in (("eco", ECO), ("sock", WS), ("off", ECO), ("cookies", COOKIES)):
        _folder_artifact(root, slug, files={"app.py": code})
    return root


# Never bind a real wildcard address in a test: loopback stands in.
LOOPBACK = {"0.0.0.0": "127.0.0.1", "::": "::1"}


def _make(tmp_path, root, manager=None, **kwargs):
    """A bridge on an ephemeral port whose `_listen` binds loopback in place
    of the wildcard hosts, and records every host it was asked for in
    `p.opened`."""
    g = manager or apps.AppManager(tmp_path / "home", wait=10, artifacts_root=root, vetted=lambda: True)
    p = proxy_apps.Proxy(g.target, port=0, artifacts_root=root, manager=g,
                         web_zone=kwargs.pop("web_zone", lambda: WEB),
                         lan_zone=kwargs.pop("lan_zone", lambda: LAN), **kwargs)
    p.opened = []
    real = p._listen

    async def loopback(host, port):
        p.opened.append((host, port))
        return await real(LOOPBACK.get(host, host), port)

    p._listen = loopback
    return g, p


def _bound(p) -> set[str]:
    """The addresses the bridge's listeners are bound to now."""
    return {sock.getsockname()[0] for server in p._servers for sock in server.sockets}


@pytest.fixture
def bridge_env(tmp_path, store):
    g, p = _make(tmp_path, store)
    port = p.start()
    yield SimpleNamespace(g=g, p=p, port=port, root=store, tmp=tmp_path)
    p.stop()
    g.stop_all()


def _start(env, slug, **kw):
    return env.g.start(slug, f'"{PY}" app.py', str(env.root / slug), **kw)


def ask(port, host, path="/", method="GET", extra=""):
    raw = pedir(port, f"{method} {path} HTTP/1.1\r\nHost: {host}\r\n{extra}\r\n".encode())
    head, _, body = raw.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    headers: dict[str, list[str]] = {}
    for line in lines[1:]:
        name, _, value = line.partition(":")
        headers.setdefault(name.strip().lower(), []).append(value.strip())
    return SimpleNamespace(status=int(lines[0].split(" ")[1]), headers=headers, body=body, raw=raw)


def browse(port, host, path="/", method="GET", extra=""):
    """`ask` as a browser navigation does: `Sec-Fetch-Dest: document`, the
    only kind of request whose HTML page gets the ECH0 layer (vcp.py)."""
    return ask(port, host, path, method, "Sec-Fetch-Dest: document\r\n" + extra)


def layered(body: bytes, host: str, scheme: str = "http", panels: str = "") -> bytes:
    """`body` as the bridge serves an HTML page: the ECH0 layer's one tag
    appended (vcp.py), its script on the page's own host."""
    return body + (f'<script src="{scheme}://{host}/.ech0/vcp.js" data-ech0-panel="{panels}" defer></script>'
                   ).encode()


def web_missing(label, path="/", host=None, panels=""):
    """The web's missing page: the same for every label, with the owner's
    link, and the layer on the host it was asked at."""
    body = bridge.page("missing", label, None, "en", owner=bridge.owner_link(WEB, label, path)).body
    return layered(body, host or flat_host(label), "https", panels)


def flat_host(label):
    """The flat web name of `label` for the account `ana`: the only web form."""
    return f"ana--{label}.nix-ai.com"


def one(r, name):
    values = r.headers.get(name, [])
    assert len(values) == 1, (name, values)
    return values[0]


def echoed(r):
    return json.loads(r.body)


# ── criterion 1: a Host reaches its artifact ────────────────────────────────


@pytest.mark.parametrize("path, rel, ctype", [
    ("/", "index.html", "text/html; charset=utf-8"),
    ("/index.html", "index.html", "text/html; charset=utf-8"),
    ("/css/a.css", "css/a.css", "text/css; charset=utf-8"),
    ("/img/x.png", "img/x.png", "image/png"),
    ("/docs/", "docs/index.html", "text/html; charset=utf-8"),
    ("/blob.bin", "blob.bin", "application/octet-stream"),
    ("/artifact.json", "artifact.json", "application/json; charset=utf-8"),
])
def test_static_files_by_host(bridge_env, path, rel, ctype):
    r = browse(bridge_env.port, f"site.localhost:{bridge_env.port}", path)
    assert r.status == 200
    raw = (bridge_env.root / "site" / rel).read_bytes()
    assert r.body == (layered(raw, f"site.localhost:{bridge_env.port}") if ctype.startswith("text/html") else raw)
    assert one(r, "content-type") == ctype
    assert one(r, "content-length") == str(len(r.body))
    assert one(r, "x-content-type-options") == "nosniff"
    assert one(r, "cache-control") == "no-cache"
    assert one(r, "connection") == "close"
    assert "content-security-policy" not in r.headers


def test_a_large_static_file_streams_whole(bridge_env):
    big = bytes(range(256)) * 1024 + b"tail"
    (bridge_env.root / "site" / "big.bin").write_bytes(big)
    r = ask(bridge_env.port, f"site.localhost:{bridge_env.port}", "/big.bin")
    assert r.status == 200 and r.body == big


def test_head_sends_no_body(bridge_env):
    r = ask(bridge_env.port, f"site.localhost:{bridge_env.port}", "/css/a.css", method="HEAD")
    assert r.status == 200 and r.body == b""
    assert one(r, "content-length") == str(len((bridge_env.root / "site/css/a.css").read_bytes()))


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "OPTIONS"])
def test_static_answers_only_get_and_head(bridge_env, method):
    r = ask(bridge_env.port, f"site.localhost:{bridge_env.port}", "/", method=method, extra="Content-Length: 0\r\n")
    assert r.status == 405 and one(r, "allow") == "GET, HEAD"


def test_a_folder_without_its_slash_redirects(bridge_env):
    r = ask(bridge_env.port, f"site.localhost:{bridge_env.port}", "/docs")
    assert r.status == 301 and one(r, "location") == "/docs/"


def test_root_redirects_to_an_entry_that_is_not_index(bridge_env):
    r = ask(bridge_env.port, f"vision.localhost:{bridge_env.port}", "/")
    assert r.status == 302 and one(r, "location") == "/vision.html"
    r = browse(bridge_env.port, f"vision.localhost:{bridge_env.port}", "/vision.html")
    assert r.status == 200 and r.body == layered(b"<p>vision</p>", f"vision.localhost:{bridge_env.port}")


def test_root_redirect_quotes_the_entry(tmp_path):
    root = tmp_path / "artifacts"
    folder = _folder_artifact(root, "deck", files={"my deck/a b.html": "<p>x</p>"},
                              manifest={"entry": "my deck/a b.html"})
    reply = bridge.serve_static(folder, "my deck/a b.html", "GET", "/")
    assert reply.status == "302 Found"
    assert ("Location", "/my%20deck/a%20b.html") in reply.headers


@pytest.mark.parametrize("path, status", [
    ("/%ff", 400),              # not UTF-8
    ("/a%00b", 400),            # NUL
    ("/a%5Cb", 400),            # backslash
    ("/.git/HEAD", 404),        # dot part: never the repository
    ("/%2egit/HEAD", 404),
    ("/%2e%2e/eco/app.py", 404),
    ("/css/../../eco/app.py", 404),
    ("//css/a.css", 404),       # empty part
    ("/nope.html", 404),
    ("/css/a.css/", 404),       # a file is no folder
])
def test_bad_static_paths(bridge_env, path, status):
    r = ask(bridge_env.port, f"site.localhost:{bridge_env.port}", path)
    assert r.status == status


def test_a_symlink_is_never_followed(bridge_env, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    site = bridge_env.root / "site"
    (site / "link.txt").symlink_to(secret)
    (site / "linkdir").symlink_to(tmp_path)
    (site / "inner.txt").write_text("inner")
    (site / "samelink.txt").symlink_to(site / "inner.txt")
    for path in ("/link.txt", "/linkdir/secret.txt", "/linkdir", "/samelink.txt"):
        r = ask(bridge_env.port, f"site.localhost:{bridge_env.port}", path)
        assert r.status == 404, path
        assert b"secret" not in r.body and b"inner" not in r.body


def test_a_websocket_reaches_its_artifact(bridge_env):
    _start(bridge_env, "sock")
    with socket.create_connection(("127.0.0.1", bridge_env.port), timeout=10) as s:
        s.sendall(f"GET /socket HTTP/1.1\r\nHost: sock.localhost:{bridge_env.port}\r\n"
                  "Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: x\r\n\r\n".encode())
        head = b""
        while b"\r\n\r\n" not in head:
            head += s.recv(4096)
        assert head.startswith(b"HTTP/1.1 101")
        got = head.partition(b"\r\n\r\n")[2]
        s.sendall(b"ping-1")
        limit = time.time() + 5
        while b"ping-1" not in got and time.time() < limit:
            got += s.recv(4096)
        assert b"ping-1" in got


@pytest.mark.parametrize("strip, path, seen", [
    (False, "/", "/app/eco/"),
    (False, "/x?q=1", "/app/eco/x?q=1"),
    (False, "/app/eco/x", "/app/eco/x"),
    (False, "/app/eco", "/app/eco/"),
    (False, "/app/ecox/y", "/app/eco/app/ecox/y"),
    (True, "/", "/"),
    (True, "/x?q=1", "/x?q=1"),
    (True, "/app/eco/x", "/x"),
    (True, "/app/eco", "/"),
])
def test_host_mode_reaches_the_app_as_path_mode_does(bridge_env, strip, path, seen):
    _start(bridge_env, "eco", strip_prefix=strip)
    r = ask(bridge_env.port, f"eco.localhost:{bridge_env.port}", path)
    assert r.status == 200 and echoed(r)["path"] == seen


def test_host_mode_passes_credentials_and_drops_the_path_mode_isolation(bridge_env):
    _start(bridge_env, "eco")
    host = f"eco.localhost:{bridge_env.port}"
    r = ask(bridge_env.port, host, "/", extra="Cookie: s=1\r\nAuthorization: Bearer t\r\n")
    sent = {k.lower(): v for k, v in echoed(r)["headers"].items()}
    assert sent["cookie"] == "s=1" and sent["authorization"] == "Bearer t"
    assert sent["x-forwarded-host"] == host
    assert sent["x-forwarded-proto"] == "http"
    assert sent["x-forwarded-prefix"] == "/app/eco"
    assert sent["host"] == f"127.0.0.1:{bridge_env.g.target('eco')[0]}"
    assert "content-security-policy" not in r.headers
    assert "access-control-allow-origin" not in r.headers
    assert one(r, "set-cookie") == "sesion=robada"
    assert "x-frame-options" not in r.headers
    assert one(r, "x-content-type-options") == "nosniff"


def test_path_mode_keeps_its_isolation(bridge_env):
    _start(bridge_env, "eco")
    r = ask(bridge_env.port, f"127.0.0.1:{bridge_env.port}", "/app/eco/", extra="Cookie: s=1\r\n")
    sent = {k.lower() for k in echoed(r)["headers"]}
    assert "cookie" not in sent and "set-cookie" not in r.headers
    assert one(r, "content-security-policy").startswith("sandbox ")
    assert one(r, "access-control-allow-origin") == "*"


def test_a_cookie_for_another_domain_is_dropped(bridge_env):
    _start(bridge_env, "cookies")
    r = ask(bridge_env.port, f"cookies.localhost:{bridge_env.port}", "/")
    assert r.status == 200 and r.headers["set-cookie"] == ["a=1; Path=/; HttpOnly"]


@pytest.mark.parametrize("value, dropped", [
    ("a=1", False),
    ("a=1; Path=/; HttpOnly", False),
    ("a=domain; Path=/", False),
    ("domain=1; Path=/", False),
    ("a=1; Domain=nix-ai.com", True),
    ("a=1; DoMain=nix-ai.com", True),
    ("a=1; domain =x", True),
    ("a=1;domain=x", True),
    ("a=1; Path=/; DOMAIN", True),
])
def test_domain_cookie_rule(value, dropped):
    assert bridge.has_domain(value) is dropped


# ── unknown, reserved and malformed labels ──────────────────────────────────


@pytest.mark.parametrize("host, kind, label", [
    ("nope.localhost", "missing", "nope"),
    ("www.localhost", "reserved", "www"),
    ("mcp.localhost", "reserved", "mcp"),
    ("a.b.localhost", "missing", None),
    ("xn--bcher-kva.localhost", "missing", "xn--bcher-kva"),
    ("a--b.localhost", "missing", "a--b"),
    ("-site.localhost", "missing", "-site"),
    ("site-.localhost", "missing", "site-"),
    (".localhost", "missing", None),
])
def test_unknown_and_reserved_labels_get_the_ech0_404(bridge_env, host, kind, label):
    r = browse(bridge_env.port, f"{host}:{bridge_env.port}", "/")
    assert r.status == 404
    assert one(r, "content-type") == "text/html; charset=utf-8"
    assert b"ECH0" in r.body
    assert r.body == layered(bridge.page(kind, label, None, "en").body, f"{host}:{bridge_env.port}")


def test_the_reserved_page_and_the_missing_page_differ():
    assert bridge.page("reserved", "www", None, "en").body != bridge.page("missing", "www", None, "en").body


@pytest.mark.parametrize("host", [
    "Site.LOCALHOST",
    "site.localhost.",
    "SITE.localhost.:{port}",
    "site.localhost:{port}",
])
def test_host_is_normalised(bridge_env, host):
    r = ask(bridge_env.port, host.format(port=bridge_env.port), "/css/a.css")
    assert r.status == 200 and r.body == b"body { color: red }\n"


@pytest.mark.parametrize("host", [
    "site.localhost.evil.com",
    "site.localhost..",
    "sitelocalhost",
    "site.localhost:80:80",
    "site.localhost:abc",
])
def test_a_host_outside_every_zone_stays_in_path_mode(bridge_env, host):
    r = ask(bridge_env.port, host, "/")
    assert r.status == 404
    assert one(r, "content-type") == "text/plain; charset=utf-8"
    assert r.body == "No existe esa app.".encode()


# ── the offline page ────────────────────────────────────────────────────────


def test_an_off_server_artifact_shows_the_offline_page(bridge_env):
    r = browse(bridge_env.port, f"off.localhost:{bridge_env.port}", "/")
    assert r.status == 503
    assert r.body == layered(bridge.page("offline", "off", "Off", "en").body, f"off.localhost:{bridge_env.port}")
    assert b"ECH0" in r.body and b"Off" in r.body
    assert one(r, "cache-control") == "no-store"


def test_a_stopped_app_shows_the_offline_page(bridge_env):
    _start(bridge_env, "eco")
    bridge_env.g.stop("eco")
    r = browse(bridge_env.port, f"eco.localhost:{bridge_env.port}", "/")
    assert r.status == 503 and r.body == layered(bridge.page("offline", "eco", "Eco", "en").body,
                                                 f"eco.localhost:{bridge_env.port}")


class RefusingApps:
    """A running app whose port refuses every connection."""

    def __init__(self, port):
        self.port = port

    def target(self, name):
        return (self.port, False, True) if name == "eco" else None

    def registered(self, name):
        return {"port": self.port, "public": True} if name == "eco" else None


def _closed_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_a_port_that_refuses_shows_the_offline_page(tmp_path, store):
    g, p = _make(tmp_path, store, manager=RefusingApps(_closed_port()))
    port = p.start()
    try:
        r = browse(port, f"eco.localhost:{port}", "/")
        assert r.status == 503 and r.body == layered(bridge.page("offline", "eco", "Eco", "en").body,
                                                     f"eco.localhost:{port}")
        # Path mode keeps its own 502.
        r = ask(port, f"127.0.0.1:{port}", "/app/eco/")
        assert r.status == 502
    finally:
        p.stop()


def test_a_store_package_of_static_files_or_shown_by_the_viewer_carries_the_package_csp(tmp_path, store):
    """package-format.md, «An artifact package»: every page of a store package, not only an app that serves, carries the package
    CSP in host mode; none gets the ECH0 layer, and the layer's routes on its host answer 404 (no page reports to the
    agent nor takes its commands). The owner's own static artifact is served as before."""
    (_folder_artifact(store, "viewed", files={"notes.md": "# hi\n"}) / "index.html").unlink()  # the viewer shows it
    packages = {"site", "viewed"}
    g, p = _make(tmp_path, store, store_package=packages.__contains__,
                 panel_origins=lambda: ["http://127.0.0.1:8766"])
    port = p.start()
    try:
        r = browse(port, f"site.localhost:{port}", "/")
        assert r.status == 200 and r.body == (store / "site" / "index.html").read_bytes()  # no layer
        assert one(r, "content-security-policy") == proxy_apps.package_csp(["http://127.0.0.1:8766"])
        r = browse(port, f"site.localhost:{port}", "/css/a.css")
        assert one(r, "content-security-policy") == proxy_apps.package_csp(["http://127.0.0.1:8766"])
        r = browse(port, f"viewed.localhost:{port}", "/")
        assert r.status == 200 and b"/.ech0/vcp.js" not in r.body
        csps = r.headers["content-security-policy"]
        hashes = proxy_apps.SCRIPT_HASH.findall(bridge.VIEWER_CSP)
        assert len(hashes) == 2 and csps == [bridge.VIEWER_CSP, proxy_apps.package_csp(["http://127.0.0.1:8766"],
                                                                                       hashes)]
        assert f"script-src 'self' {hashes[0]} {hashes[1]};" in csps[1]
        for route in (vcp.REPORT_PATH, vcp.NEXT_PATH, vcp.RESULT_PATH, vcp.FOLLOW_PATH):
            r = ask(port, f"site.localhost:{port}", route, "POST", "Content-Length: 0\r\n")
            assert r.status == 404, route
        r = browse(port, f"vision.localhost:{port}", "/vision.html")  # the owner's own
        assert r.status == 200 and "content-security-policy" not in r.headers
        assert r.body == layered(b"<p>vision</p>", f"vision.localhost:{port}", panels="http://127.0.0.1:8766")
        assert proxy_apps.package_csp([], ["'sha256-x'; script-src *", None]).startswith(
            "default-src 'none'; script-src 'self'; ")
    finally:
        p.stop()


class CutApps(RefusingApps):
    """A running app that accepts and closes without an answer."""


def test_an_app_that_cuts_the_answer_shows_the_offline_page(tmp_path, store):
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    import threading

    def cut():
        while True:
            try:
                c, _ = listener.accept()
            except OSError:
                return
            c.recv(65536)
            c.close()

    threading.Thread(target=cut, daemon=True).start()
    g, p = _make(tmp_path, store, manager=CutApps(listener.getsockname()[1]))
    port = p.start()
    try:
        r = browse(port, f"eco.localhost:{port}", "/")
        assert r.status == 503 and r.body == layered(bridge.page("offline", "eco", "Eco", "en").body,
                                                     f"eco.localhost:{port}")
    finally:
        p.stop()
        listener.close()


@pytest.mark.parametrize("header, lang", [
    ("Accept-Language: es-PR,es;q=0.9,en;q=0.8\r\n", "es"),
    ("Accept-Language: ES\r\n", "es"),
    ("Accept-Language: en-US,es;q=0.9\r\n", "en"),
    ("Accept-Language: fr, es\r\n", "en"),
    ("", "en"),
])
def test_the_page_speaks_the_first_accept_language(bridge_env, header, lang):
    r = browse(bridge_env.port, f"off.localhost:{bridge_env.port}", "/", extra=header)
    assert r.body == layered(bridge.page("offline", "off", "Off", lang).body, f"off.localhost:{bridge_env.port}")


def test_the_pages_are_spanish_or_english():
    es = bridge.page("offline", "off", "Off", "es").body.decode()
    en = bridge.page("offline", "off", "Off", "en").body.decode()
    assert '<html lang="es">' in es and '<html lang="en">' in en
    assert "apagado" in es and " is off" in en


def test_the_page_escapes_the_title_and_the_label(tmp_path):
    body = bridge.page("offline", "x", '<b>"&</b>', "en").body.decode()
    assert "&lt;b&gt;&quot;&amp;&lt;/b&gt;" in body and "<b>" not in body


def test_the_page_runs_only_the_layer():
    # Its own body holds no script; the bridge appends the layer's tag, and
    # its policy lets only that script, from its own origin, run and report.
    reply = bridge.page("missing", "x", None, "en")
    assert ("Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; connect-src 'self'") in reply.headers
    assert b"<script" not in reply.body


def test_host_mode_is_blocked_with_the_plan(tmp_path, store):
    state = {"ok": True}
    g, p = _make(tmp_path, store, allowed=lambda: state["ok"])
    port = p.start()
    try:
        assert ask(port, f"site.localhost:{port}", "/").status == 200
        state["ok"] = False
        assert ask(port, f"site.localhost:{port}", "/").status == 503
    finally:
        p.stop()


# ── Mac, LAN and web ────────────────────────────────────────────────────────


def _from_peer(env, ip):
    env.p._peer = lambda writer: ip


def test_a_lan_peer_never_gets_the_mac_zone(bridge_env):
    _from_peer(bridge_env, "192.168.1.20")
    r = browse(bridge_env.port, f"site.localhost:{bridge_env.port}", "/")
    assert r.status == 404 and r.body == layered(bridge.page("missing", "site", None, "en").body,
                                                 f"site.localhost:{bridge_env.port}")


def test_the_lan_zone_while_lan_is_on(tmp_path, store, no_wildcard_bind):
    g, p = _make(tmp_path, store, lan=True)
    port = p.start()
    p._peer = lambda writer: "192.168.1.20"
    try:
        # Every interface asked for, loopback bound.
        assert p.opened == [("0.0.0.0", 0), ("::", port)]
        assert _bound(p) == {"127.0.0.1", "::1"} and no_wildcard_bind == []
        r = ask(port, f"site.{LAN}:{port}", "/css/a.css")
        assert r.status == 200 and r.body == b"body { color: red }\n"
        # The LAN reaches private artifacts, and the offline page too.
        assert ask(port, f"off.{LAN}:{port}", "/").status == 503
    finally:
        p.stop()
        g.stop_all()


def test_the_lan_zone_does_not_exist_while_lan_is_off(bridge_env):
    _from_peer(bridge_env, "192.168.1.20")
    r = ask(bridge_env.port, f"site.{LAN}:{bridge_env.port}", "/")
    assert r.status == 404 and one(r, "content-type") == "text/plain; charset=utf-8"


def test_web_reaches_a_public_running_app(web):
    _start(web, "eco")
    web.publish("eco")
    r = ask(web.port, flat_host("eco"), "/x", extra=CF)
    assert r.status == 200 and echoed(r)["path"] == "/app/eco/x"
    sent = {k.lower(): v for k, v in echoed(r)["headers"].items()}
    assert sent["x-forwarded-proto"] == "https" and sent["x-forwarded-host"] == flat_host("eco")


@pytest.mark.parametrize("host, extra", [
    (flat_host("eco"), CF),
    (flat_host("eco"), ""),               # a flat name is web without the tunnel's header
    ("eco.localhost:{port}", CF),         # a loopback Host from the tunnel is web
])
def test_web_never_reaches_a_private_app(bridge_env, host, extra):
    _start(bridge_env, "eco")
    r = browse(bridge_env.port, host.format(port=bridge_env.port), "/", extra=extra)
    assert r.status == 404 and r.body == web_missing("eco", host=host.format(port=bridge_env.port))


@pytest.mark.parametrize("label, host, extra", [
    ("site", flat_host("site"), CF),
    ("site", "site.localhost:{port}", CF),
    ("off", flat_host("off"), CF),        # a server artifact that is no public app
])
def test_web_never_reaches_a_private_static_or_server_artifact(bridge_env, label, host, extra):
    r = browse(bridge_env.port, host.format(port=bridge_env.port), "/", extra=extra)
    assert r.status == 404 and r.body == web_missing(label, host=host.format(port=bridge_env.port))


def test_web_shows_the_offline_page_of_a_public_app_that_is_off(web):
    _start(web, "eco")
    web.publish("eco")
    web.g.stop("eco")
    r = browse(web.port, flat_host("eco"), "/", extra=CF)
    assert r.status == 503 and r.body == layered(bridge.page("offline", "eco", "Eco", "en").body, flat_host("eco"),
                                                 "https", web.panels)


def test_without_an_account_there_is_no_web_zone(tmp_path, store):
    g, p = _make(tmp_path, store, web_zone=lambda: None)
    port = p.start()
    try:
        r = ask(port, flat_host("site"), "/")
        assert r.status == 404 and one(r, "content-type") == "text/plain; charset=utf-8"
    finally:
        p.stop()


# ── the pure pieces ─────────────────────────────────────────────────────────

ZONES = {"localhost": "mac", LAN: "lan", WEB: "web"}


@pytest.mark.parametrize("host, parsed", [
    ("site.localhost", ("site", "mac")),
    ("site.localhost:8767", ("site", "mac")),
    ("SITE.LocalHost.", ("site", "mac")),
    ("site.localhost.:8767", ("site", "mac")),
    (" site.localhost ", None),
    (f"site.{LAN}:8767", ("site", "lan")),
    (f"site.{WEB}", (None, "web")),         # the two-level form is gone: missing
    (f"a.b.{WEB}", (None, "web")),
    (".localhost", (None, "mac")),
    ("localhost", None),
    ("localhost:8767", None),
    (WEB, None),
    (LAN, None),
    ("127.0.0.1:8767", None),
    ("[::1]:8767", None),
    ("site.localhost.evil.com", None),
    (f"site.{WEB}.evil.com", None),
    (f"sitex{WEB}", None),
    ("site.localhost..", None),
    ("site.localhost:", None),
    ("site.localhost:123456", None),
    ("site.localhost:80:80", None),
    ("", None),
])
def test_parse_host(host, parsed):
    assert bridge.parse_host(host, ZONES) == parsed


def test_parse_host_skips_an_empty_zone():
    # "site.." keeps one dot after the trailing one is dropped: an empty zone
    # would read it as the label "site".
    assert bridge.parse_host("site..", {"": "web", "localhost": "mac"}) is None


@pytest.mark.parametrize("peer, headers, kind, expected", [
    ("127.0.0.1", [], "mac", "mac"),
    ("127.8.9.10", [], "mac", "mac"),
    ("::1", [], "mac", "mac"),
    ("::ffff:127.0.0.1", [], "mac", "mac"),
    ("192.168.1.8", [], "mac", None),
    ("::ffff:192.168.1.8", [], "mac", None),
    ("fe80::1%en0", [], "mac", None),
    ("not an ip", [], "mac", None),
    (None, [], "mac", None),
    ("127.0.0.1", [("Cf-Connecting-Ip", "1.2.3.4")], "mac", "web"),
    ("127.0.0.1", [("CF-CONNECTING-IP", "1.2.3.4")], "lan", "web"),
    ("127.0.0.1", [], "web", "web"),
    ("192.168.1.8", [], "lan", "lan"),
    ("127.0.0.1", [], "lan", "lan"),
    ("127.0.0.1", [], "other", None),
])
def test_tier(peer, headers, kind, expected):
    assert bridge.tier(peer, headers, kind) == expected


@pytest.mark.parametrize("name", sorted(artifact_store.RESERVED))
def test_every_reserved_label_is_reserved(tmp_path, name):
    assert bridge.resolve(name, "mac", tmp_path, None, "owner", lambda label: True) == {"kind": "reserved"}


def test_the_reserved_list_is_exact():
    assert artifact_store.RESERVED == frozenset({
        "www", "mcp", "api", "app", "apps", "panel", "admin", "auth", "login", "oauth", "account",
        "mail", "cdn", "static", "assets", "dl", "status", "docs", "help", "ws", "ech0", "echo",
        "nix", "localhost", "local", "lan", "s", "p",
    })


def test_a_reserved_folder_on_disk_is_still_reserved(bridge_env):
    # An artifact made before the list (or by hand) never gets the label.
    _folder_artifact(bridge_env.root, "tmpname")
    (bridge_env.root / "tmpname").rename(bridge_env.root / "docs")
    manifest = bridge_env.root / "docs" / artifact_store.MANIFEST
    manifest.write_text(json.dumps({"name": "docs", "title": "Docs"}))
    assert artifact_store.is_folder(bridge_env.root, "docs")
    r = browse(bridge_env.port, f"docs.localhost:{bridge_env.port}", "/")
    assert r.status == 404 and r.body == layered(bridge.page("reserved", "docs", None, "en").body,
                                                 f"docs.localhost:{bridge_env.port}")


def test_an_unknown_runtime_is_missing(bridge_env):
    folder = _folder_artifact(bridge_env.root, "empty")
    (folder / "index.html").unlink()
    r = browse(bridge_env.port, f"empty.localhost:{bridge_env.port}", "/")
    assert r.status == 404 and r.body == layered(bridge.page("missing", "empty", None, "en").body,
                                                 f"empty.localhost:{bridge_env.port}")


# ── binding: loopback unless the LAN is on ─────────────────────────────────


def test_bind_hosts_follow_the_lan_switch(tmp_path, store):
    _, p = _make(tmp_path, store)
    assert p.bind_hosts() == ("127.0.0.1", "::1")
    _, p = _make(tmp_path, store, lan=True)
    assert p.bind_hosts() == ("0.0.0.0", "::")


def test_set_lan_reopens_on_the_same_port(tmp_path, store):
    g, p = _make(tmp_path, store)
    opened = p.opened
    port = p.start()
    assert opened[0] == ("127.0.0.1", 0)
    assert [h for h, _ in opened] == ["127.0.0.1", "::1"]
    try:
        p.set_lan(True)
        assert opened[2:] == [("0.0.0.0", port), ("::", port)]
        assert ask(port, f"site.localhost:{port}", "/").status == 200
        # The LAN zone is live now.
        p._peer = lambda writer: "192.168.1.20"
        assert ask(port, f"site.{LAN}:{port}", "/").status == 200
        p.set_lan(False)
        assert opened[4:] == [("127.0.0.1", port), ("::1", port)]
        assert ask(port, f"site.{LAN}:{port}", "/").status == 404
    finally:
        p.stop()


# ── criterion 3 (rule change 1, S-036): the publishing reviewer starts nothing ──
#
# Dropped in 2.0.0, with the reason: 0.35.0 proved it by walking the call graph of its one process from the review to
# any starter of the apps. The review now runs in nix-publish's own process and reaches artifacts only
# through nix.artifacts@1 reads (`review_target`, `apps.row`), none of which starts an app; the edge starts an app
# only from the person's own request (`_by_host`, `Proxy._follow`) and the keeper from its power mode
# (features/power_modes). There is no shared graph left to walk.


# ── guards, one row each (S-021-c) ─────────────────────────────────────────


def test_parse_host_prefers_the_longest_zone():
    zones = {"localhost": "mac", "b.localhost": "lan"}
    assert bridge.parse_host("a.b.localhost", zones) == ("a", "lan")


def test_a_manifest_static_runtime_without_an_entry_is_missing(bridge_env):
    folder = bridge_env.root / "off"
    (folder / artifact_store.MANIFEST).write_text(json.dumps({"name": "off", "title": "Off", "runtime": "static"}))
    (folder / "index.html").unlink()
    r = browse(bridge_env.port, f"off.localhost:{bridge_env.port}", "/")
    assert r.status == 404 and r.body == layered(bridge.page("missing", "off", None, "en").body,
                                                 f"off.localhost:{bridge_env.port}")


def test_web_never_shows_a_private_app_that_is_off(bridge_env):
    _start(bridge_env, "eco")
    bridge_env.g.stop("eco")
    r = browse(bridge_env.port, flat_host("eco"), "/", extra=CF)
    assert r.status == 404 and r.body == web_missing("eco")


def test_a_path_that_is_not_absolute_is_refused(tmp_path, store):
    reply = bridge.serve_static(store / "site", "index.html", "GET", "css/a.css")
    assert reply.status == "400 Bad Request"
    g, p = _make(tmp_path, store)
    port = p.start()
    try:
        assert ask(port, f"site.localhost:{port}", path="*").status == 400
    finally:
        p.stop()


def test_a_special_file_is_never_opened(bridge_env):
    import os
    os.mkfifo(bridge_env.root / "site" / "pipe.html")
    r = ask(bridge_env.port, f"site.localhost:{bridge_env.port}", "/pipe.html")
    assert r.status == 404


@pytest.mark.parametrize("manifest", ["{not json", '{"name": "other", "title": "x"}'])
def test_a_broken_manifest_still_gets_a_page(bridge_env, manifest):
    (bridge_env.root / "off" / artifact_store.MANIFEST).write_text(manifest)
    r = browse(bridge_env.port, f"off.localhost:{bridge_env.port}", "/")
    assert r.status == 503 and r.body == layered(bridge.page("offline", "off", "off", "en").body,
                                                 f"off.localhost:{bridge_env.port}")
    (bridge_env.root / "site" / artifact_store.MANIFEST).write_text(manifest)
    r = ask(bridge_env.port, f"site.localhost:{bridge_env.port}", "/css/a.css")
    assert r.status == 200 and r.body == b"body { color: red }\n"


def test_a_refused_app_with_a_broken_manifest_is_named_by_its_label(tmp_path, store):
    (store / "eco" / artifact_store.MANIFEST).write_text("{not json")
    g, p = _make(tmp_path, store, manager=RefusingApps(_closed_port()))
    port = p.start()
    try:
        r = browse(port, f"eco.localhost:{port}", "/")
        assert r.status == 503 and r.body == layered(bridge.page("offline", "eco", "eco", "en").body,
                                                     f"eco.localhost:{port}")
    finally:
        p.stop()


def test_a_broken_account_still_serves_the_mac(tmp_path, store):
    def broken():
        raise OSError("account.json unreadable")

    g, p = _make(tmp_path, store, web_zone=broken)
    port = p.start()
    try:
        assert ask(port, f"site.localhost:{port}", "/").status == 200
    finally:
        p.stop()


@pytest.mark.parametrize("missing", ["manager", "artifacts_root"])
def test_without_a_store_there_is_no_host_mode(tmp_path, store, missing):
    g = apps.AppManager(tmp_path / "home", wait=10, artifacts_root=store, vetted=lambda: True)
    public = set()
    kwargs = {"manager": g, "artifacts_root": store, missing: None, "visible": lambda name: name in public}
    p = proxy_apps.Proxy(g.target, port=0, **kwargs)
    port = p.start()
    try:
        _start(SimpleNamespace(g=g, root=store), "eco")
        # Path mode: a Host that is no loopback alias gets only public apps.
        r = ask(port, f"eco.localhost:{port}", "/app/eco/x")
        assert r.status == 404 and r.body == "No existe esa app.".encode()
        public.add("eco")
        r = ask(port, f"eco.localhost:{port}", "/app/eco/x")
        assert r.status == 200 and echoed(r)["path"] == "/app/eco/x"
    finally:
        p.stop()
        g.stop_all()


def test_a_file_swapped_for_a_symlink_is_not_read(tmp_path):
    import asyncio
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    link = tmp_path / "page.html"
    link.symlink_to(secret)

    class Writer:
        def __init__(self):
            self.data = b""

        def write(self, data):
            self.data += data

        async def drain(self):
            pass

    writer = Writer()
    p = proxy_apps.Proxy(lambda n: None, port=0)
    with pytest.raises(OSError):
        asyncio.run(p._reply(writer, bridge.Reply("200 OK", [("Content-Length", "6")], b"", link)))
    assert b"secret" not in writer.data


def test_set_lan_before_the_bridge_runs_only_records_it(tmp_path, store):
    _, p = _make(tmp_path, store)
    p.set_lan(True)
    assert p.lan is True and p.bind_hosts() == ("0.0.0.0", "::")


def test_a_failed_wide_bind_falls_back_to_loopback(tmp_path, store, monkeypatch):
    warnings = []
    g, p = _make(tmp_path, store, warn=warnings.append)
    real = p._listen

    async def refuse_wide(host, port):
        if host in ("0.0.0.0", "::"):
            raise OSError("address in use")
        return await real(host, port)

    monkeypatch.setattr(p, "_listen", refuse_wide)
    port = p.start()
    try:
        p.set_lan(True)
        assert p.lan is False and p.bind_hosts() == ("127.0.0.1", "::1")
        assert warnings == [f"the bridge could not open the LAN on port {port}: address in use; loopback only"]
        assert ask(port, f"site.localhost:{port}", "/").status == 200
    finally:
        p.stop()


def test_no_ipv6_still_serves_ipv4(tmp_path, store, monkeypatch):
    g, p = _make(tmp_path, store)
    real = p._listen

    async def no_ipv6(host, port):
        if ":" in host:
            raise OSError("no IPv6")
        return await real(host, port)

    monkeypatch.setattr(p, "_listen", no_ipv6)
    port = p.start()
    try:
        assert len(p._servers) == 1
        assert ask(port, f"site.localhost:{port}", "/").status == 200
    finally:
        p.stop()


# ── no test listens on every interface (review 1, T3) ───────────────────────


def _until(done, limit=5.0):
    end = time.time() + limit
    while not done() and time.time() < end:
        time.sleep(0.01)
    return done()


def _lan_on_at_start(tmp_path, store, refused):
    _, p = _make(tmp_path, store, lan=True)
    port = p.start()
    try:
        assert refused == []
        assert p.opened == [("0.0.0.0", 0), ("::", port)] and _bound(p) == {"127.0.0.1", "::1"}
        p._peer = lambda writer: "192.168.1.20"
        assert ask(port, f"site.{LAN}:{port}", "/").status == 200
    finally:
        p.stop()


def _lan_on_after_start(tmp_path, store, refused):
    _, p = _make(tmp_path, store)
    port = p.start()
    try:
        p.set_lan(True)
        assert refused == []
        assert p.opened[2:] == [("0.0.0.0", port), ("::", port)] and _bound(p) == {"127.0.0.1", "::1"}
    finally:
        p.stop()


def _reopen_fallback(tmp_path, store, refused):
    warnings = []
    _, p = _make(tmp_path, store, warn=warnings.append)
    mapped = p._listen

    async def refuse_wide(host, port):
        if host == "0.0.0.0":
            raise OSError("address in use")
        return await mapped(host, port)

    p._listen = refuse_wide
    port = p.start()
    try:
        p.set_lan(True)
        assert refused == []
        assert p.lan is False and _bound(p) == {"127.0.0.1", "::1"}
        assert warnings == [f"the bridge could not open the LAN on port {port}: address in use; loopback only"]
    finally:
        p.stop()


def _refused_second_bind(tmp_path, store, refused):
    warnings = []
    _, p = _make(tmp_path, store, lan=True, warn=warnings.append)
    mapped = p._listen

    async def no_ipv6(host, port):
        if host == "::":
            raise OSError("no IPv6")
        return await mapped(host, port)

    p._listen = no_ipv6
    port = p.start()
    try:
        assert refused == []
        assert p.opened == [("0.0.0.0", 0)] and _bound(p) == {"127.0.0.1"}
        assert warnings == [f"the bridge could not listen on :: port {port}: no IPv6; 0.0.0.0 only"]
    finally:
        p.stop()


def _fence_refuses(family, host):
    def row(tmp_path, store, refused):
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            with pytest.raises(WildcardBind):
                sock.bind((host, 0))
        finally:
            sock.close()
        assert refused == [(host, 0)]
    return row


def _fence_lets(family, host):
    def row(tmp_path, store, refused):
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            sock.bind((host, 0))
            assert sock.getsockname()[0] == host
        finally:
            sock.close()
        assert refused == []
    return row


WILDCARD_ROWS = {
    "tests/test_bridge.py::test_the_lan_zone_while_lan_is_on binds 0.0.0.0 and :: through Proxy(lan=True).iniciar()":
        _lan_on_at_start,
    "set_lan(True) after start": _lan_on_after_start,
    "the _reopen fallback": _reopen_fallback,
    "the refused second bind": _refused_second_bind,
    "fence: 0.0.0.0": _fence_refuses(socket.AF_INET, "0.0.0.0"),
    "fence: 0": _fence_refuses(socket.AF_INET, "0"),
    "fence: 0.0": _fence_refuses(socket.AF_INET, "0.0"),
    "fence: empty host": _fence_refuses(socket.AF_INET, ""),
    "fence: <any>": _fence_refuses(socket.AF_INET, "<any>"),
    "fence: ::": _fence_refuses(socket.AF_INET6, "::"),
    "fence: ::0": _fence_refuses(socket.AF_INET6, "::0"),
    "fence: 0:0:0:0:0:0:0:0": _fence_refuses(socket.AF_INET6, "0:0:0:0:0:0:0:0"),
    "fence lets: 127.0.0.1": _fence_lets(socket.AF_INET, "127.0.0.1"),
    "fence lets: ::1": _fence_lets(socket.AF_INET6, "::1"),
}


@pytest.mark.parametrize("row", list(WILDCARD_ROWS.values()), ids=list(WILDCARD_ROWS))
def test_no_listener_on_every_interface(tmp_path, store, no_wildcard_bind, row):
    """Every route to a wide bind asks for the wildcard and binds loopback
    (conftest.no_wildcard_bind would raise WildcardBind otherwise), and the
    fence refuses every spelling of every interface."""
    row(tmp_path, store, no_wildcard_bind)


# ── every new handler says what went wrong (review 1, C5) ───────────────────


def _diary() -> list[tuple[str, str]]:
    path = control.diario.path
    if not path.exists():
        return []
    return [(e["kind"], e["detail"]) for e in map(json.loads, path.read_text().splitlines())]


@pytest.fixture
def engine_core(tmp_path, monkeypatch):
    """The plugin's engine under the names 0.35.0's rows read (`control._read_lan`, `_lan_names`, `_lan_state`,
    `LAN_PATH`, `RESPONDER`, `diario`): the LAN switch and its names are the engine's."""
    from backend.engine import Engine
    from artifacts_tests.panel_port import Peers

    home = tmp_path / "engine-home"
    home.mkdir()
    diary = web_peers.Diary(tmp_path / "journal.jsonl")
    engine = Engine(home, Peers(), diary.append)
    engine.diario = diary
    engine.lan_names = lan_names
    monkeypatch.setattr(sys.modules[__name__], "control", engine)
    yield engine
    engine.close()


def _quiet_publications_ready(tmp_path):
    # nix-publish came after setup and the migration's record cannot be read: the migration runs again, quietly.
    from backend.adapters import migration

    ran, done = [], threading.Event()
    real = migration.v2_status
    migration.v2_status = lambda root: (_ for _ in ()).throw(OSError("unreadable"))
    try:
        control.migrate = lambda: ran.append("migrate")
        control.sweep_visibility = lambda: (ran.append("sweep"), done.set())
        control.publications_ready()
        assert done.wait(5)
    finally:
        migration.v2_status = real
    assert ran == ["migrate", "sweep"] and _diary() == []


def _quiet_who(tmp_path):
    # A door check that breaks is nobody: the plugin's routes answer 404, as to a request the door never forwarded.
    from backend.contract_v1 import handler as contract_v1
    from backend.http_routes import Routes
    from artifacts_tests.panel_port import _Request

    def broken(headers):
        raise RuntimeError("the door's check broke")

    routes = Routes(contract_v1.provider(control), control, requester=broken)
    status, _, _ = routes.handle(_Request("GET", "/canvas", {}))
    assert status == 404 and _diary() == []


class Broken(FakeSocket):
    """A socket whose receive fails: the network went away."""

    def recvfrom(self, size):
        raise OSError(65, "No route to host")


def _recvfrom_stops(tmp_path, store, monkeypatch):
    monkeypatch.setattr(lan_names, "REOPEN_EVERY", 0.01)
    logs, gate = [], threading.Event()
    good = FakeSocket([(query(f"site.{ZONE}"), ("192.168.1.20", 5353))])
    made = []

    def factory():
        made.append(1)
        if len(made) == 1:
            return Broken([])
        if not gate.is_set():
            raise OSError("5353 is taken")
        return good

    responder = lan_names.Responder(ZONE, addresses=lambda: ADDRS, socket_factory=factory, log=logs.append)
    monkeypatch.setattr(control, "RESPONDER", responder)
    responder.start()
    try:
        assert _until(lambda: len(made) >= 3)
        # Reopening: the thread lives, the panel says the names are down.
        assert responder._thread.is_alive() and responder.serving is False
        assert control._lan_state()["names"] is False
        gate.set()
        assert _until(lambda: good.sent)
        assert responder.serving is True and control._lan_state()["names"] is True
        assert logs == ["the LAN names stopped: [Errno 65] No route to host; reopening",
                        "the LAN names could not reopen: 5353 is taken",
                        "the LAN names are back"]
        assert good.sent[0][0] == lan_names.answer(query(f"site.{ZONE}"), ZONE, ADDRS)
    finally:
        responder.stop()
    assert responder.serving is False and not responder._thread.is_alive()


def _sendto_fails(tmp_path, store, monkeypatch):
    results = iter([OSError("no route"), OSError("no route"), None, OSError("no route")])

    class Flaky(FakeSocket):
        def sendto(self, data, target):
            super().sendto(data, target)
            error = next(results)
            if error is not None:
                raise error

    packets = [(query(f"{slug}.{ZONE}"), ("192.168.1.20", 5353)) for slug in ("a", "b", "c", "d")]
    fake, logs = Flaky(packets), []
    responder = lan_names.Responder(ZONE, addresses=lambda: ADDRS, socket_factory=lambda: fake, log=logs.append)
    responder.start()
    try:
        assert _until(lambda: len(fake.sent) == 4)
    finally:
        responder.stop()
    # Once per distinct error, and again after an answer went out.
    assert logs == ["the LAN names could not answer 192.168.1.20: no route"] * 2


def _second_bind_fails(tmp_path, store, monkeypatch):
    _refused_second_bind(tmp_path, store, [])


def _zone_unreadable(tmp_path, store, monkeypatch):
    state = {"broken": True}
    warnings = []

    def web():
        if state["broken"]:
            raise OSError("account.json unreadable")
        return WEB

    _, p = _make(tmp_path, store, web_zone=web, warn=warnings.append)
    assert p._zones() == {"localhost": "mac"}
    assert p._zones() == {"localhost": "mac"}
    assert warnings == ["the bridge has no web zone: account.json unreadable"]
    state["broken"] = False
    assert p._zones() == {"localhost": "mac", WEB: "web"}
    state["broken"] = True
    p._zones()
    assert warnings == ["the bridge has no web zone: account.json unreadable"] * 2


def _no_zone_is_quiet(tmp_path, store, monkeypatch):
    warnings = []
    _, p = _make(tmp_path, store, web_zone=lambda: None, lan_zone=lambda: None, lan=True, warn=warnings.append)
    assert p._zones() == {"localhost": "mac"} and warnings == []


def _lan_zone_unreadable(tmp_path, store, monkeypatch):
    warnings = []

    def lan():
        raise OSError("no hostname")

    _, p = _make(tmp_path, store, lan_zone=lan, lan=True, warn=warnings.append)
    assert p._zones() == {"localhost": "mac", WEB: "web"}
    assert warnings == ["the bridge has no lan zone: no hostname"]


def _addresses_unreadable(tmp_path, store, monkeypatch):
    reads = iter([ADDRS, socket.gaierror(8, "nodename nor servname provided"),
                  socket.gaierror(8, "nodename nor servname provided")])

    def addresses():
        value = next(reads)
        if isinstance(value, Exception):
            raise value
        return value

    logs = []
    responder = lan_names.Responder(ZONE, addresses=addresses, log=logs.append)
    assert [responder._read_addresses() for _ in range(3)] == [ADDRS] * 3
    assert logs == ["the LAN addresses of this computer could not be read: [Errno 8] nodename nor servname provided"]


def _close_fails(tmp_path, store, monkeypatch):
    class Stuck(FakeSocket):
        def close(self):
            raise OSError("bad file descriptor")

    logs = []
    responder = lan_names.Responder(ZONE, addresses=lambda: ADDRS, log=logs.append)
    responder._sock = Stuck([])
    responder.stop()
    assert logs == ["the LAN names socket did not close: bad file descriptor"]


def _read_lan_row(content, detail):
    def row(tmp_path, store, monkeypatch):
        if content is None:
            control.LAN_PATH.mkdir()
        elif content is not False:
            control.LAN_PATH.write_text(content)
        assert control._read_lan() is False
        expected = [] if detail is None else [("panel", detail.format(path=control.LAN_PATH))]
        assert _diary() == expected
    return row


def _lan_names_log_to_the_diary(tmp_path, store, monkeypatch):
    made = []

    class Recorder:
        def __init__(self, zone, log):
            self.zone, self.log, self.serving = zone, log, True
            made.append(self)

        def start(self):
            pass

        def stop(self):
            pass

    monkeypatch.setattr(control.lan_names, "Responder", Recorder)
    monkeypatch.setattr(control.lan_names, "lan_zone", lambda hostname=None: "mac.local")
    control._lan_names(True)
    made[0].log("the LAN names stopped: gone; reopening")
    assert _diary() == [("panel", "the LAN names stopped: gone; reopening")]
    assert control._lan_state()["names"] is True
    control._lan_names(False)
    assert control._lan_state()["names"] is False


def _forward_close_fails(tmp_path, store, monkeypatch):
    logs, moves, ended = [], [], threading.Event()

    def activity(name, delta):
        moves.append((name, delta))
        if delta == -1:
            ended.set()

    g, p = _make(tmp_path, store, warn=logs.append, activity=activity)
    port = p.start()
    real = asyncio.StreamWriter.close

    def close_then_fail(self):
        real(self)
        raise OSError("bad file descriptor")

    try:
        _start(SimpleNamespace(g=g, root=store), "eco")
        monkeypatch.setattr(asyncio.StreamWriter, "close", close_then_fail)
        assert pedir(port, f"GET /app/eco/ HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode()).startswith(
            b"HTTP/1.0 200")
        # The client sees EOF at _pipe's write_eof, before the forward's
        # finally closes the app link and logs; activity(-1) runs after that
        # finally, so the wait has to sit here, before the patch is restored.
        assert ended.wait(10)
    finally:
        monkeypatch.setattr(asyncio.StreamWriter, "close", real)
        p.stop()
        g.stop_all()
    assert moves == [("eco", 1), ("eco", -1)]
    assert logs == ["the bridge could not close its link to eco: bad file descriptor"]


HANDLER_ROWS = {
    "0.35.0 lan_names.py Responder._run recvfrom `except OSError: return`"
    " (thread dies, LAN still reported on)": _recvfrom_stops,
    "0.35.0 lan_names.py Responder._run sendto `except OSError: pass`": _sendto_fails,
    "0.35.0 proxy_apps.py:155 Proxy._open second bind `except OSError: pass`"
    " (with the LAN on, a failed `::` bind drops IPv6 LAN clients unseen)": _second_bind_fails,
    "0.35.0 proxy_apps.py:229 Proxy._zones `except Exception: pass`"
    " (a broken account drops the web zone unseen)": _zone_unreadable,
    "Proxy._zones: no zone (None) is quiet": _no_zone_is_quiet,
    "Proxy._zones: a broken LAN zone": _lan_zone_unreadable,
    "Responder._read_addresses keeps the last list": _addresses_unreadable,
    "Responder.stop: a close that fails": _close_fails,
    "Engine._read_lan: no file is off, quietly": _read_lan_row(False, None),
    "Engine._read_lan: a folder": _read_lan_row(
        None, "lan.json could not be read: [Errno 21] Is a directory: '{path}'; the LAN stays off"),
    "Engine._read_lan: not JSON": _read_lan_row(
        "{on", "lan.json could not be read: Expecting property name enclosed in double quotes:"
               " line 1 column 2 (char 1); the LAN stays off"),
    "Engine._read_lan: not an object": _read_lan_row(
        "[true]", "lan.json could not be read: not a JSON object; the LAN stays off"),
    "Engine._lan_names: the responder logs to the journal": _lan_names_log_to_the_diary,
    "Proxy._forward: a link to the app that does not close": _forward_close_fails,
}


@pytest.mark.usefixtures("engine_core")
@pytest.mark.parametrize("row", list(HANDLER_ROWS.values()), ids=list(HANDLER_ROWS))
def test_new_error_handlers_log(tmp_path, store, monkeypatch, row):
    """Each handler the bridge added logs the failure it catches, with the
    exact line; a normal case (no file, no zone) logs nothing."""
    row(tmp_path, store, monkeypatch)


# ── the fence: no silent handler in the bridge ──────────────────────────────

# (file, function, exception) of every handler in the bridge's code that
# neither calls nor raises, each one a normal case, not a lost error, and
# each with its row in test_every_quiet_handler_is_a_normal_case.
QUIET = {
    ("lan_names.py", "_questions", "ValueError"),
    ("lan_names.py", "answer", "UnicodeDecodeError"),
    ("lan_names.py", "Responder._run", "TimeoutError"),
    ("bridge.py", "is_loopback", "(TypeError, ValueError)"),
    ("bridge.py", "_is_file", "ValueError"),
    ("bridge.py", "serve_static", "(ValueError, OSError)"),
    # S-037: the viewer's main file that is not there, not inside or not openable is missing
    ("bridge.py", "_open_main", "(ValueError, OSError)"),
    # S-037 review 1: a folder whose top level cannot be read has no viewer
    # (the pick's callers show it as not viewable, or missing)
    ("artifact_store.py", "viewer_file", "OSError"),
    # S-037 review 1: a path that is no store path, not there, not inside or
    # through a symlink is no regular file of the folder
    ("artifact_store.py", "_regular", "(ValueError, OSError)"),
    ("engine.py", "Engine._read_lan", "FileNotFoundError"),
    # 2.0.0: nix-publish appeared after setup and the migration's record cannot be read: the migration runs again
    # (it is idempotent and takes its own lock), so nothing is skipped.
    ("engine.py", "Engine.publications_ready.work", "(OSError, ValueError)"),
    ("bridge.py", "has_dot_segment", "UnicodeDecodeError"),
    ("adapters/proxy.py", "Proxy._serve_one", "(asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError)"),
    # 2.0.0: the shared door check that breaks is nobody (the request is refused, fail closed).
    ("http_routes.py", "Routes.who", "Exception"),
    # S-036: no app-power.json is no approval yet
    ("features/power_modes/handler.py", "Approvals._read", "FileNotFoundError"),
    # 0.35.0's publishing.read_reviewed, the edge's own read since 2.0.0: a file gone or a symlink is not sent.
    ("adapters/reviewed_bytes.py", "read_reviewed", "OSError"),
}
# What the fence reads in the plugin (2.0.0): the bridge and the LAN names whole, the layer whole, the power modes
# whole, the store's viewer pick, and the functions of the edge, the engine and the HTTP routes the bridge added or
# changed. The review is nix-publish's, `ech0_view` nix-ui's and the tools' retirement agent's: each fences its own.
# The hand-off codes and the sessions file are Entrada's.
FENCED = {
    "bridge.py": None,
    "lan_names.py": None,
    "owner_handoff.py": None,
    "vcp.py": None,
    "features/power_modes/handler.py": None,
    "artifact_store.py": {"viewer_file", "_regular", "viewer_kind", "open_inside"},
    "adapters/proxy.py": {"_open", "_reopen", "_zones", "_peer", "_is_local", "_by_host", "_handoff", "_reviewed_body",
                          "_off_loop", "_owner_off_loop", "_reply", "_web_host", "_serve_one", "_forward",
                          "_forward_open", "_relay_response", "_parse_head", "_layer", "_panels", "_skip",
                          "_with_layer", "_script", "_report", "_layer_post", "_next", "_result", "_json", "_follow",
                          "_post_body", "_may_follow"},
    "engine.py": {"_read_lan", "_save_lan", "_lan_names", "_apply_lan", "_lan_state", "_artifact_folder",
                  "_with_visibility", "_sweep_power", "_start_keeper", "_wake", "publications_ready", "owner_host"},
    "http_routes.py": {"who", "vcp_post", "_vcp_gate", "vcp_script", "artifact_file"},
    "adapters/reviewed_bytes.py": None,
}


def _quiet(body) -> bool:
    """A handler body with no call and no raise: `pass`, `...`, `continue`,
    a bare `return` or one of a constant or a name."""
    return not any(isinstance(node, (ast.Call, ast.Raise)) for stmt in body for node in ast.walk(stmt))


def _is_suppress(expr) -> bool:
    if not isinstance(expr, ast.Call):
        return False
    func = expr.func
    return (isinstance(func, ast.Name) and func.id == "suppress") or (
        isinstance(func, ast.Attribute) and func.attr == "suppress")


def silent_handlers(source: str, only=None) -> set[tuple[str, str]]:
    """(function, exception) of every silent handler in `source`: an
    `except` whose body neither calls nor raises, and every
    `with suppress(...)`. `only`: the function names to read (None: all)."""
    found = set()

    def visit(node, scope):
        for child in ast.iter_child_nodes(node):
            inner = scope + [child.name] if isinstance(
                child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else scope
            if only is None or any(name in only for name in inner):
                where = ".".join(inner)
                if isinstance(child, ast.ExceptHandler) and _quiet(child.body):
                    found.add((where, ast.unparse(child.type) if child.type else "BaseException"))
                if isinstance(child, (ast.With, ast.AsyncWith)):
                    for item in child.items:
                        if _is_suppress(item.context_expr):
                            found.add((where, ", ".join(ast.unparse(a) for a in item.context_expr.args)))
            visit(child, inner)

    visit(ast.parse(source), [])
    return found


# Where each fenced file lives in the plugin, by the name the fence and its rows keep.
MOVED = {
    "bridge.py": "backend/features/address/handler.py",
    "lan_names.py": "backend/adapters/lan.py",
    "owner_handoff.py": "backend/features/owner_handoff/handler.py",
    "vcp.py": ("backend/features/layer/handler.py", "backend/features/layer/headers.py",
               "backend/features/layer/messages.py"),
    "artifact_store.py": ("backend/adapters/git/store.py", "backend/adapters/git/folders.py"),
    "features/power_modes/handler.py": ("backend/features/power_modes/handler.py",
                                        "backend/adapters/files/approvals.py"),
    "adapters/proxy.py": ("backend/adapters/proxy.py", "backend/adapters/proxy_http.py",
                          "backend/adapters/proxy_layer.py", "backend/adapters/proxy_forward.py"),
    "engine.py": ("backend/engine.py", "backend/plugin.py"),
    "http_routes.py": "backend/http_routes.py",
    "adapters/reviewed_bytes.py": "backend/adapters/reviewed_bytes.py",
}


def test_no_silent_handler_in_the_bridge():
    found = set()
    for name, only in FENCED.items():
        where_it_is = MOVED[name]
        for rel in (where_it_is,) if isinstance(where_it_is, str) else where_it_is:
            source = (PLUGIN_ROOT / rel).read_text()
            found |= {(name, where, kind) for where, kind in silent_handlers(source, only)}
    assert found == QUIET


@pytest.mark.parametrize("source, found", [
    ("def f():\n    try:\n        g()\n    except OSError:\n        pass\n", {("f", "OSError")}),
    ("def f():\n    try:\n        g()\n    except OSError:\n        ...\n", {("f", "OSError")}),
    ("def f():\n    for x in y:\n        try:\n            g()\n        except OSError:\n            continue\n",
     {("f", "OSError")}),
    ("def f():\n    try:\n        g()\n    except OSError:\n        return\n", {("f", "OSError")}),
    ("def f():\n    try:\n        g()\n    except OSError:\n        return None\n", {("f", "OSError")}),
    ("def f():\n    try:\n        g()\n    except (OSError, ValueError):\n        return x\n",
     {("f", "(OSError, ValueError)")}),
    ("def f():\n    try:\n        g()\n    except:\n        pass\n", {("f", "BaseException")}),
    ("class C:\n    def m(self):\n        try:\n            g()\n        except OSError as e:\n            pass\n",
     {("C.m", "OSError")}),
    ("def f():\n    with contextlib.suppress(OSError):\n        g()\n", {("f", "OSError")}),
    ("def f():\n    with suppress(OSError, ValueError):\n        g()\n", {("f", "OSError, ValueError")}),
    ("def f():\n    try:\n        g()\n    except OSError as err:\n        log(err)\n", set()),
    ("def f():\n    try:\n        g()\n    except OSError:\n        raise\n", set()),
    ("def f():\n    with open(p) as h:\n        g()\n", set()),
])
def test_the_silent_handler_fence_sees(source, found):
    assert silent_handlers(source) == found


def test_the_silent_handler_fence_reads_only_the_named_functions():
    source = "def a():\n    try:\n        g()\n    except OSError:\n        pass\n\n" \
             "def b():\n    try:\n        g()\n    except ValueError:\n        pass\n"
    assert silent_handlers(source, {"b"}) == {("b", "ValueError")}


def _quiet_questions():
    # A pointer cut in half is no question.
    assert lan_names._questions(struct.pack("!6H", 0, 0, 1, 0, 0, 0) + b"\xc0") is None


def _quiet_answer():
    # A label that is not ASCII is no name of ours.
    packet = (struct.pack("!6H", 0x1234, 0, 1, 0, 0, 0) + b"\x01\xff\x08mac-mini\x05local\x00"
              + struct.pack("!HH", 1, 1))
    assert lan_names._questions(packet) is not None
    assert lan_names.answer(packet, ZONE, ADDRS) is None


def _quiet_poll_tick():
    logs = []
    fake = FakeSocket([])
    responder = lan_names.Responder(ZONE, addresses=lambda: ADDRS, socket_factory=lambda: fake, log=logs.append)
    responder.start()
    time.sleep(0.1)
    try:
        assert responder._thread.is_alive() and responder.serving is True
    finally:
        responder.stop()
    assert logs == []


def _quiet_is_loopback():
    assert bridge.is_loopback(None) is False and bridge.is_loopback("not an ip") is False


def _quiet_is_file(tmp_path):
    (tmp_path / "real.html").write_text("x")
    (tmp_path / "link.html").symlink_to(tmp_path / "real.html")
    assert bridge._is_file(tmp_path, "link.html") is False and bridge._is_file(tmp_path, "real.html") is True


def _quiet_serve_static(tmp_path):
    (tmp_path / "real.html").write_text("x")
    (tmp_path / "link.html").symlink_to(tmp_path / "real.html")
    assert bridge.serve_static(tmp_path, "index.html", "GET", "/link.html").status == "404 Not Found"


def _quiet_open_main(tmp_path):
    # The viewer's main file through a symlink, gone or unreadable: no file,
    # the missing page (S-037), nothing logged.
    (tmp_path / "real.md").write_text("x")
    (tmp_path / "link.md").symlink_to(tmp_path / "real.md")
    (tmp_path / "locked.md").write_text("x")
    os.chmod(tmp_path / "locked.md", 0)
    try:
        for name in ("link.md", "gone.md", "locked.md"):
            assert bridge._open_main(tmp_path, name) is None, name
    finally:
        os.chmod(tmp_path / "locked.md", 0o600)
    target, size, handle, ident = bridge._open_main(tmp_path, "real.md")
    with handle:
        info = os.stat(tmp_path / "real.md")
        assert (target, size, ident) == (tmp_path / "real.md", 1, (info.st_dev, info.st_ino))


def _quiet_viewer_file(tmp_path):
    # A folder whose top level cannot be scanned has no viewer: None, the
    # same as a folder with nothing to view, nothing logged (S-037).
    root = tmp_path / "artifacts"
    folder = _folder_artifact(root, "notes", files={"notes.md": "x"})
    (folder / "index.html").unlink()
    assert artifact_store.viewer_file(root, "notes") == ("notes.md", "markdown")
    os.chmod(folder, 0o300)
    try:
        assert artifact_store.viewer_file(root, "notes") is None
    finally:
        os.chmod(folder, 0o700)
    assert _diary() == []


def _quiet_regular(tmp_path):
    # No store path, not there, through a symlink or a folder: no regular
    # file of the folder (S-037), nothing logged.
    (tmp_path / "real.md").write_text("x")
    (tmp_path / "link.md").symlink_to(tmp_path / "real.md")
    (tmp_path / "docs").mkdir()
    for rel in ("../x", "a\\b.md", "gone.md", "link.md", "docs"):
        assert artifact_store._regular(tmp_path, rel) is False, rel
    assert artifact_store._regular(tmp_path, "real.md") is True
    assert _diary() == []


def _quiet_read_lan():
    assert control._read_lan() is False and _diary() == []


def _quiet_has_dot_segment():
    # A path that is not UTF-8 is refused as if it had a dot segment.
    assert bridge.has_dot_segment("/%ff") is True and bridge.has_dot_segment("/ok") is False


def _quiet_read_reviewed(tmp_path):
    # A file gone or swapped for a symlink is simply not sent.
    (tmp_path / "real.css").write_text("x")
    (tmp_path / "link.css").symlink_to(tmp_path / "real.css")
    assert proxy_apps.publishing.read_reviewed(tmp_path / "link.css") is None
    assert proxy_apps.publishing.read_reviewed(tmp_path / "gone.css") is None


def _quiet_una(tmp_path):
    # A client that hangs up before its head is no error: nothing to answer.
    p = proxy_apps.Proxy(lambda name: None, port=0, warn=lambda m: pytest.fail(m))
    port = p.start()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(b"GET / HTTP/1.1\r\n")
        assert pedir(port, b"GET /nope HTTP/1.1\r\nHost: x\r\n\r\n").startswith(b"HTTP/1.1 404")
    finally:
        p.stop()
    assert _diary() == []


def _quiet_approvals_read(tmp_path):
    # No app-power.json: no approval, nothing said.
    from backend.features.power_modes import handler as power
    logs = []
    assert power.Approvals(tmp_path / "app-power.json", log=logs.append).load() == {}
    assert logs == []


QUIET_ROWS = {
    "lan_names.py::_questions ValueError": lambda tmp_path: _quiet_questions(),
    "lan_names.py::answer UnicodeDecodeError": lambda tmp_path: _quiet_answer(),
    "lan_names.py::Responder._run TimeoutError": lambda tmp_path: _quiet_poll_tick(),
    "bridge.py::is_loopback (TypeError, ValueError)": lambda tmp_path: _quiet_is_loopback(),
    "bridge.py::_is_file ValueError": _quiet_is_file,
    "bridge.py::serve_static (ValueError, OSError)": _quiet_serve_static,
    "bridge.py::_open_main (ValueError, OSError)": _quiet_open_main,
    "artifact_store.py::viewer_file OSError": _quiet_viewer_file,
    "artifact_store.py::_regular (ValueError, OSError)": _quiet_regular,
    "engine.py::Engine._read_lan FileNotFoundError": lambda tmp_path: _quiet_read_lan(),
    "engine.py::Engine.publications_ready.work (OSError, ValueError)": _quiet_publications_ready,
    "bridge.py::has_dot_segment UnicodeDecodeError": lambda tmp_path: _quiet_has_dot_segment(),
    "adapters/reviewed_bytes.py::read_reviewed OSError": _quiet_read_reviewed,
    "adapters/proxy.py::Proxy._serve_one (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError)":
        _quiet_una,
    "http_routes.py::Routes.who Exception": _quiet_who,
    "features/power_modes/handler.py::Approvals._read FileNotFoundError": _quiet_approvals_read,
}


# The rows keep the fence's names (MOVED says where each file is). 0.35.0's rows for the review (publishing.py) and
# the artifact sessions (owner_handoff.py ArtifactSessions) left with their code: nix-publish and Entrada fence them.
BEFORE_THE_MOVE: dict[str, str] = {}


def test_every_quiet_handler_has_a_row():
    assert {f"{BEFORE_THE_MOVE.get(name, name)}::{where} {kind}" for name, where, kind in QUIET} == set(QUIET_ROWS)


@pytest.mark.usefixtures("engine_core")
@pytest.mark.parametrize("row", list(QUIET_ROWS.values()), ids=list(QUIET_ROWS))
def test_every_quiet_handler_is_a_normal_case(tmp_path, row):
    row(tmp_path)


# ── director ruling 2: a redirect needs its target ──────────────────────────


@pytest.mark.parametrize("entry, path, status, location", [
    ("index.html", "/docs", "301 Moved Permanently", "/docs/"),
    ("index.html", "/img", "404 Not Found", None),
    ("index.html", "/img/", "404 Not Found", None),
    ("index.html", "/deep", "404 Not Found", None),
    ("index.html", "/pipe", "404 Not Found", None),
    ("vision.html", "/", "302 Found", "/vision.html"),
    ("gone.html", "/", "404 Not Found", None),
    ("index.html", "/", "200 OK", None),
])
def test_a_redirect_needs_its_target(tmp_path, entry, path, status, location):
    folder = _folder_artifact(tmp_path / "artifacts", "site", files={
        "docs/index.html": "<p>docs</p>",
        "img/x.png": PNG,
        "deep/index.html/inner.txt": "a folder named index.html",
        "vision.html": "<p>vision</p>",
    })
    (folder / "pipe").mkdir()
    os.mkfifo(folder / "pipe" / "index.html")  # there, but no regular file
    reply = bridge.serve_static(folder, entry, "GET", path)
    assert reply.status == status
    assert [v for n, v in reply.headers if n == "Location"] == ([location] if location else [])


# ── director ruling 3: an interpreter without mapped loopback ───────────────


@pytest.mark.parametrize("peer, expected", [
    ("::ffff:127.0.0.1", True),
    ("::ffff:192.168.1.8", False),
    ("::1", True),
])
def test_is_loopback_on_an_interpreter_without_mapped_loopback(monkeypatch, peer, expected):
    # An interpreter the project admits (>=3.11) where a mapped 127.0.0.1 is no loopback.
    monkeypatch.setattr(ipaddress.IPv6Address, "is_loopback", property(lambda self: self._ip == 1))
    assert ipaddress.ip_address("::ffff:127.0.0.1").is_loopback is False
    assert bridge.is_loopback(peer) is expected


# ── S-021-d: public or private on the web, the owner, the viewer ────────────

# An app that answers with every request header it got, in order, and the
# path; and one that tries to set and clear the owner's cookie.
HEADERS_APP = textwrap.dedent('''
    import os, json
    from http.server import BaseHTTPRequestHandler, HTTPServer
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            data = json.dumps({"path": self.path, "headers": list(self.headers.items())}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        do_POST = do_GET
        def log_message(self, *a): pass
    HTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
''')
FIXATION_APP = textwrap.dedent('''
    import os
    from http.server import BaseHTTPRequestHandler, HTTPServer
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Set-Cookie", "__HOST-ECH0_OWNER=x; Path=/")
            self.send_header("Set-Cookie", "__Host-ech0_owner=y; Path=/; Secure")
            self.send_header("Set-Cookie", " __host-ech0_owner =z")
            self.send_header("Set-Cookie", "a=1; Path=/")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")
        def log_message(self, *a): pass
    HTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
''')
# A websocket that answers 101 and then sends back the request head it got.
WS_HEAD = textwrap.dedent('''
    import os, socket
    s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", int(os.environ["PORT"]))); s.listen()
    while True:
        c, _ = s.accept()
        data = b""
        while b"\\r\\n\\r\\n" not in data:
            b = c.recv(4096)
            if not b: break
            data += b
        if not data:
            c.close(); continue
        c.sendall(b"HTTP/1.1 101 Switching Protocols\\r\\nUpgrade: websocket\\r\\nConnection: Upgrade\\r\\n\\r\\n" + data)
        c.close()
''')
# An HTTP/1.1 app (it would read a second request on the same connection)
# that records the path of every request it gets in `tally-seen.log`, two
# folders above its own (outside the store), and answers its headers.
TALLY_APP = textwrap.dedent('''
    import os, json
    from http.server import BaseHTTPRequestHandler, HTTPServer
    SEEN = os.path.join(os.path.dirname(os.path.dirname(os.getcwd())), "tally-seen.log")
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def do_GET(self):
            with open(SEEN, "a") as f:
                f.write(self.path + "\\n")
            data = json.dumps({"path": self.path, "headers": list(self.headers.items())}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        do_POST = do_GET
        def log_message(self, *a): pass
    HTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
''')
# An app whose answer hides a Set-Cookie for the owner behind a bare LF.
BADHEAD_APP = textwrap.dedent('''
    import os, socket
    s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", int(os.environ["PORT"]))); s.listen()
    while True:
        c, _ = s.accept()
        data = b""
        while b"\\r\\n\\r\\n" not in data:
            b = c.recv(4096)
            if not b: break
            data += b
        if data:
            c.sendall(b"HTTP/1.1 200 OK\\r\\nFoo: a\\nSet-Cookie: __Host-ech0_owner=x; Path=/\\r\\n"
                      b"Content-Length: 2\\r\\n\\r\\nok")
        c.close()
''')
AWS = "AWS_ACCESS_KEY_ID=" + "AKIA" + "IOSFODNN7EXAMPLE\n"


@pytest.fixture
def web(tmp_path, store, monkeypatch):
    """The edge wired as the plugin wires it (plugin.py `_edge`), for the account `ana` (user 42), all in tmp. Its
    gates are its peers' answers: nix-publish's web gate and Entrada's hand-off and owner sessions, stood in by
    web_peers.py under the names the 0.35.0 tests read (`control.VISIBILITY`, `control.HANDOFFS`, ...), so each
    test body is the one that pinned 0.35.0's edge."""
    for slug, code in (("look", HEADERS_APP), ("fix", FIXATION_APP), ("wsh", WS_HEAD), ("tally", TALLY_APP),
                       ("badhead", BADHEAD_APP)):
        _folder_artifact(store, slug, files={"app.py": code})
    g = apps.AppManager(tmp_path / "home", wait=10, artifacts_root=store, vetted=lambda: True)
    core = web_peers.Core(tmp_path, store, g, WEB)
    module = sys.modules[__name__]
    monkeypatch.setattr(module, "control", core)
    monkeypatch.setattr(module, "publishing", proxy_apps.publishing)
    monkeypatch.setattr(proxy_apps.publishing, "_home", lambda: tmp_path, raising=False)
    monkeypatch.setattr(module, "_digest", web_peers.digest)
    monkeypatch.setattr(module, "Account", web_peers.Account)
    monkeypatch.setattr(owner_handoff, "Codes", web_peers.Codes, raising=False)
    panel = core.panel
    _save_account("42")
    presence = vcp.Presence()
    _, p = _make(tmp_path, store, manager=g, visible=core._visible,
                 clean_digest=lambda name, rel: core.VISIBILITY.clean_digest(name, rel),
                 owner=core._owner, redeem=core._redeem,
                 presence=presence, panel_origins=lambda: sorted(core._origenes_ok()))
    port = p.start()

    def publish(name):
        result = core.publish(name)
        assert result["public"] is True, result
        return result

    def owner_cookie(label, panel_token=None):
        panel_token = panel_token or panel.issue("42")
        code = control.HANDOFFS.issue(label, "42", _digest(panel_token))
        r = ask(port, flat_host(label), f"/.ech0/handoff?code={code}&path=%2F", extra=CF)
        assert r.status == 302, r.raw
        return one(r, "set-cookie").split(";")[0]

    env = SimpleNamespace(g=g, p=p, port=port, root=store, tmp=tmp_path, panel=panel,
                          publish=publish, owner_cookie=owner_cookie, presence=presence,
                          panels=" ".join(sorted(core._origenes_ok())))
    yield env
    p.stop()
    g.stop_all()


def _save_account(user_id):
    control.cuentas.save(Account(user_id=user_id, email="ana@example.com", slug="ana", plan="pro",
                                 device_jwt="dj", tunnel_token="tt", issuer=control.ISSUER))


def _went_private() -> list[str]:
    return [d for k, d in _diary() if k == "artifacts" and "went private" in d]


def _seen_headers(r):
    return [(n, v) for n, v in echoed(r)["headers"]]


# ── criterion 1: one choice; only public artifacts reach web visitors ───────


def test_a_public_static_artifact_is_served_to_the_web(web):
    web.publish("site")
    for host in (flat_host("site"), f"site.localhost:{web.port}"):
        r = ask(web.port, host, "/css/a.css", extra=CF)
        assert r.status == 200 and r.body == b"body { color: red }\n"
    # A static artifact gets no viewer header (decision 4): nothing to forward.
    assert "x-ech0-viewer" not in r.headers


def test_unpublished_it_is_missing_again(web):
    web.publish("site")
    control.VISIBILITY.unpublish("site")
    r = browse(web.port, flat_host("site"), "/css/a.css", extra=CF)
    assert r.status == 404 and r.body == web_missing("site", "/css/a.css", panels=web.panels)


@pytest.mark.parametrize("public", [False, True])
def test_the_mac_and_the_lan_do_not_read_the_choice(tmp_path, store, public):
    _, p = _make(tmp_path, store, lan=True, visible=lambda name: public)
    port = p.start()
    try:
        assert ask(port, f"site.localhost:{port}", "/css/a.css").status == 200
        p._peer = lambda writer: "192.168.1.20"
        assert ask(port, f"site.{LAN}:{port}", "/css/a.css").status == 200
    finally:
        p.stop()


def test_path_mode_web_follows_the_choice_not_the_app(web):
    _start(web, "eco")
    # S-033: no registry holds a public flag; the app never decides the web
    assert web.g.target("eco")[2] is False
    r = ask(web.port, WEB, "/app/eco/x", extra=CF)
    assert r.status == 404 and r.body == b"No existe esa app."
    web.publish("eco")
    r = ask(web.port, WEB, "/app/eco/x", extra=CF)
    assert r.status == 200 and echoed(r)["path"] == "/app/eco/x"
    control.VISIBILITY.unpublish("eco")
    assert ask(web.port, WEB, "/app/eco/x", extra=CF).status == 404


def test_path_mode_web_reviews_before_it_forwards(web):
    _start(web, "eco")
    web.publish("eco")
    (web.root / "eco" / "new.env").write_text(AWS)
    r = ask(web.port, WEB, "/app/eco/x", extra=CF)
    assert r.status == 404 and control.VISIBILITY.state("eco")["public"] is False
    assert len(_went_private()) == 1


def test_an_agent_edit_of_visibility_json_is_still_reviewed(web):
    (web.root / "site" / "leak.txt").write_text(AWS)
    control.VISIBILITY.path.write_text(json.dumps({"names": {"site": {"public": True}}}))
    r = ask(web.port, flat_host("site"), "/css/a.css", extra=CF)
    assert r.status == 404 and b"AKIA" not in r.raw
    assert control.VISIBILITY.state("site")["public"] is False


# ── criterion 2: a change to a public artifact is reviewed first ────────────


def _same_size_edit(folder):
    # The login name (conftest's fake user), over the file's own bytes.
    path = folder / "css" / "a.css"
    size = path.stat().st_size
    with open(path, "r+b") as handle:
        handle.write(b"/* ech0tester */".ljust(size, b" "))
    assert path.stat().st_size == size


def _atomic_replace(folder):
    tmp = folder / "css" / "a.css.new"
    tmp.write_text(AWS)
    os.replace(tmp, folder / "css" / "a.css")


CHANGES = {
    "a new secret file": lambda f: (f / "new.env").write_text(AWS),
    "an uncommitted edit": lambda f: (f / "index.html").write_text(AWS),
    "an in-place same-size edit": _same_size_edit,
    "an atomic replace": _atomic_replace,
    "an added symlink": lambda f: (f / "l.txt").symlink_to("/etc/hosts"),
}


@pytest.mark.parametrize("kind", ["static", "server"])
@pytest.mark.parametrize("change", list(CHANGES.values()), ids=list(CHANGES))
def test_a_changed_public_artifact_goes_private_before_the_web_serves_it(web, kind, change):
    label, path = ("site", "/css/a.css") if kind == "static" else ("eco", "/")
    folder = web.root / label
    if kind == "server":
        (folder / "css").mkdir()
        (folder / "css" / "a.css").write_text("body { color: red }\n")
        _start(web, "eco")
    web.publish(label)
    assert ask(web.port, flat_host(label), path, extra=CF).status == 200
    change(folder)
    r = browse(web.port, flat_host(label), path, extra=CF)
    assert r.status == 404 and r.body == web_missing(label, path, panels=web.panels)
    assert b"AKIA" not in r.raw and str(publishing._home()).encode() not in r.raw
    assert control.VISIBILITY.state(label)["public"] is False
    assert len(_went_private()) == 1
    # The next visitor too, and no second log line.
    assert ask(web.port, flat_host(label), path, extra=CF).status == 404
    assert len(_went_private()) == 1


def test_a_file_edited_between_the_review_and_the_open_is_not_sent(web, monkeypatch):
    web.publish("site")
    assert ask(web.port, flat_host("site"), "/css/a.css", extra=CF).status == 200
    real = control.VISIBILITY.check
    edits = []

    def check_then_edit(name, folder, ids):
        passed = real(name, folder, ids)
        if passed and not edits:
            edits.append(1)
            with open(folder / "css" / "a.css", "a") as handle:
                handle.write("/* " + AWS + " */\n")
        return passed

    monkeypatch.setattr(control.VISIBILITY, "check", check_then_edit)
    r = ask(web.port, flat_host("site"), "/css/a.css", extra=CF)
    assert edits == [1]
    assert r.status == 404 and b"AKIA" not in r.raw and b"color: red" not in r.raw
    assert control.VISIBILITY.state("site")["public"] is False


def test_a_clean_edit_between_the_review_and_the_open_is_reviewed_again(web, monkeypatch):
    web.publish("site")
    real = control.VISIBILITY.check
    edits = []

    def check_then_edit(name, folder, ids):
        passed = real(name, folder, ids)
        if passed and not edits:
            edits.append(1)
            (folder / "css" / "a.css").write_text("body { color: blue }\n")
        return passed

    monkeypatch.setattr(control.VISIBILITY, "check", check_then_edit)
    r = ask(web.port, flat_host("site"), "/css/a.css", extra=CF)
    assert edits == [1] and r.status == 200 and r.body == b"body { color: blue }\n"
    assert control.VISIBILITY.state("site")["public"] is True


def test_the_default_gates_show_the_web_nothing(tmp_path, store):
    # A Proxy built without the web's gates: no artifact, public or not, for anyone on the web.
    g, p = _make(tmp_path, store)
    port = p.start()
    try:
        _start(SimpleNamespace(g=g, root=store), "eco")
        assert ask(port, flat_host("site"), "/", extra=CF).status == 404
        assert ask(port, flat_host("eco"), "/", extra=CF).status == 404
        assert ask(port, WEB, "/app/eco/", extra=CF).status == 404
        r = ask(port, flat_host("site"), f"/.ech0/handoff?code={'A' * 43}", extra=CF)
        assert r.status == 404 and "set-cookie" not in r.headers
    finally:
        p.stop()
        g.stop_all()


def test_the_owner_is_served_what_a_visitor_is_not(web):
    (web.root / "site" / "draft.txt").write_text(AWS)
    cookie = web.owner_cookie("site")
    r = ask(web.port, flat_host("site"), "/draft.txt", extra=CF + f"Cookie: {cookie}\r\n")
    assert r.status == 200 and b"AKIA" in r.body
    assert control.VISIBILITY.state("site")["public"] is False


# ── criterion 3: the owner's hand-off and session ───────────────────────────

COOKIE_SHAPE = r"^__Host-ech0_owner=[A-Za-z0-9_-]{43}; HttpOnly; SameSite=Lax; Path=/; Max-Age=2592000; Secure$"


def _code(label="site", user="42", panel=None):
    return control.HANDOFFS.issue(label, user, _digest(panel or "p"))


def test_a_good_code_sets_the_owner_cookie_and_goes_on(web):
    import re
    code = _code()
    r = ask(web.port, flat_host("site"), f"/.ech0/handoff?code={code}&path=%2Fdocs%2F%3Fq%3D1", extra=CF)
    assert r.status == 302 and one(r, "location") == "/docs/?q=1"
    assert re.match(COOKIE_SHAPE, one(r, "set-cookie"))
    assert one(r, "cache-control") == "no-store" and one(r, "referrer-policy") == "no-referrer"
    assert ("artifacts", "the owner opened site on the web") in _diary()


def _redeem_replay(web):
    code = _code()
    assert ask(web.port, flat_host("site"), f"/.ech0/handoff?code={code}", extra=CF).status == 302
    return flat_host("site"), f"/.ech0/handoff?code={code}", CF, "GET"


def _redeem_other_label(web):
    code = _code("site")
    r = ask(web.port, flat_host("vision"), f"/.ech0/handoff?code={code}", extra=CF)
    assert r.status == 404 and "set-cookie" not in r.headers
    # Burnt: dead for its own label too.
    return flat_host("site"), f"/.ech0/handoff?code={code}", CF, "GET"


def _redeem_late(web):
    clock = {"now": 100.0}
    control.HANDOFFS = owner_handoff.Codes(lambda: clock["now"])
    code = _code()
    clock["now"] += 61
    return flat_host("site"), f"/.ech0/handoff?code={code}", CF, "GET"


def _redeem_on_the_lan(web):
    web.p.set_lan(True)
    web.p._peer = lambda writer: "192.168.1.20"
    return f"site.{LAN}:{web.port}", f"/.ech0/handoff?code={_code()}", "", "GET"


REDEEM_REFUSED = {
    "replay": _redeem_replay,
    "the other label, then its own": _redeem_other_label,
    "61 s later": _redeem_late,
    "42 characters": lambda web: (flat_host("site"), f"/.ech0/handoff?code={_code()[:-1]}", CF, "GET"),
    "44 characters": lambda web: (flat_host("site"), f"/.ech0/handoff?code={_code()}A", CF, "GET"),
    "two code params": lambda web: (flat_host("site"), f"/.ech0/handoff?code={_code()}&code={_code()}", CF, "GET"),
    "no code": lambda web: (flat_host("site"), "/.ech0/handoff", CF, "GET"),
    "the Mac tier": lambda web: (f"site.localhost:{web.port}", f"/.ech0/handoff?code={_code()}", "", "GET"),
    "the LAN tier": _redeem_on_the_lan,
    "a POST": lambda web: (flat_host("site"), f"/.ech0/handoff?code={_code()}", CF + "Content-Length: 0\r\n", "POST"),
}


@pytest.mark.parametrize("row", list(REDEEM_REFUSED.values()), ids=list(REDEEM_REFUSED))
def test_a_bad_redeem_is_missing_with_no_cookie(web, row):
    host, path, extra, method = row(web)
    r = ask(web.port, host, path, method=method, extra=extra)
    assert r.status == 404 and "set-cookie" not in r.headers
    assert b"text/html" in r.raw and b"ECH0" in r.body


@pytest.mark.parametrize("given, landed", [
    ("%2F%2Fevil.com", "/"),
    ("%2F%5Cevil.com", "/"),
    ("https%3A%2F%2Fevil.com", "/"),
    ("%2F%0d%0aSet-Cookie%3Aa", "/"),
    ("%2Fa%20b", "/"),
    ("%2F" + "a" * 1024, "/"),
    ("%2Fok", "/ok"),
    ("%2Fa&path=%2Fb", "/"),
])
def test_the_redeem_lands_only_on_a_safe_path(web, given, landed):
    r = ask(web.port, flat_host("site"), f"/.ech0/handoff?code={_code()}&path={given}", extra=CF)
    assert r.status == 302 and one(r, "location") == landed


def test_with_the_owner_session_private_artifacts_answer_on_the_web(web):
    _start(web, "look")
    cookie = web.owner_cookie("site")
    r = ask(web.port, flat_host("site"), "/css/a.css", extra=CF + f"Cookie: {cookie}\r\n")
    assert r.status == 200 and r.body == b"body { color: red }\n"
    cookie = web.owner_cookie("look")
    r = ask(web.port, flat_host("look"), "/", extra=CF + f"Cookie: a=1; {cookie}\r\n")
    assert r.status == 200
    seen = _seen_headers(r)
    assert [v for n, v in seen if n.lower() == "x-ech0-viewer"] == ["owner"]
    assert [v for n, v in seen if n.lower() == "cookie"] == ["a=1"]


def _other_label(web):
    return web.owner_cookie("vision"), None


def _logged_out(web):
    token = web.panel.issue("42")
    cookie = web.owner_cookie("site", panel_token=token)
    web.panel.revoke(token)
    return cookie, None


def _other_user(web):
    cookie = web.owner_cookie("site")
    _save_account("43")
    return cookie, None


def _expired(web):
    cookie = web.owner_cookie("site")
    later = control.ARTIFACT_SESSIONS.clock() + 30 * 86400 + 1
    control.ARTIFACT_SESSIONS.clock = lambda: later
    return cookie, None


def _two_cookies(web):
    return web.owner_cookie("site"), web.owner_cookie("site")


def _lower_name(web):
    return web.owner_cookie("site").replace("__Host-", "__host-"), None


def _no_account(web):
    cookie = web.owner_cookie("site")
    control.cuentas.clear()
    return cookie, None


SESSION_REFUSED = {
    "no account on this Mac": _no_account,
    "another label's cookie": _other_label,
    "a panel logout": _logged_out,
    "a changed account user": _other_user,
    "an expired session": _expired,
    "two cookies of the name": _two_cookies,
    "__host-ech0_owner": _lower_name,
}


@pytest.mark.parametrize("row", list(SESSION_REFUSED.values()), ids=list(SESSION_REFUSED))
def test_without_a_good_session_the_owner_is_a_visitor(web, row):
    first, second = row(web)
    extra = CF + f"Cookie: {first}\r\n" + (f"Cookie: {second}\r\n" if second else "")
    r = browse(web.port, flat_host("site"), "/css/a.css", extra=extra)
    # The panel's origins as they are now: a row may have removed the account.
    panels = " ".join(sorted(control._origenes_ok()))
    assert r.status == 404 and r.body == web_missing("site", "/css/a.css", panels=panels)


# ── S-035: a private artifact at the row's remote_url ───────────────────────


def _remote_host(label):
    """The flat host the row's remote_url lands on: its own host when public,
    else the hand-off's `artifact` under the panel host's `<user>.<domain>`."""
    remote = urlsplit(control._with_visibility({"name": label})["remote_url"])
    if remote.path != "/ech0/handoff":
        return remote.netloc
    user, domain = bridge.flat_parts(remote.netloc)
    return f"{user}--{parse_qs(remote.query)['artifact'][0]}.{domain}"


def _remote_owner(web):
    return CF + f"Cookie: {web.owner_cookie('site')}\r\n", "/css/a.css"


def _remote_public(web):
    web.publish("site")
    assert control._with_visibility({"name": "site"})["remote_url"] == f"https://{flat_host('site')}/"
    return CF, "/css/a.css"


def _remote_lan_peer(web):
    web.p._peer = lambda writer: "192.168.1.20"
    return "", "/css/a.css"


def _remote_late_code(web):
    clock = {"now": 100.0}
    control.HANDOFFS = owner_handoff.Codes(lambda: clock["now"])
    code = _code()
    clock["now"] += 61
    return CF, f"/.ech0/handoff?code={code}&path=%2F"


def _remote_logged_out(web):
    token = web.panel.issue("42")
    cookie = web.owner_cookie("site", panel_token=token)
    web.panel.revoke(token)
    return CF + f"Cookie: {cookie}\r\n", "/css/a.css"


# (who asks, the answer): 200 is the file, 404 ECH0's missing page with no cookie set.
REMOTE_URL_ROWS = {
    "the owner's cookie: 200": (_remote_owner, 200),
    "a public artifact, no cookie: 200": (_remote_public, 200),
    "no cookie: 404": (lambda web: (CF, "/css/a.css"), 404),
    "a LAN peer at the flat host, no CF: 404": (_remote_lan_peer, 404),
    "a code 61 s old: 404": (_remote_late_code, 404),
    "a forged code: 404": (lambda web: (CF, f"/.ech0/handoff?code={secrets.token_urlsafe(32)}&path=%2F"), 404),
    "a logged-out session's cookie: 404": (_remote_logged_out, 404),
    "another label's cookie: 404": (lambda web: (CF + f"Cookie: {web.owner_cookie('vision')}\r\n", "/css/a.css"), 404),
}


@pytest.mark.parametrize("row, status", list(REMOTE_URL_ROWS.values()), ids=list(REMOTE_URL_ROWS))
def test_a_private_artifact_at_its_remote_url_is_the_owners_only(web, row, status):
    assert _remote_host("site") == flat_host("site")
    extra, path = row(web)
    r = ask(web.port, _remote_host("site"), path, extra=extra)
    assert r.status == status and "set-cookie" not in r.headers
    if status == 200:
        assert r.body == b"body { color: red }\n"
    else:
        assert b"ECH0" in r.body and b"color: red" not in r.body


def test_the_owner_link_is_on_every_web_missing_page(web):
    unknown = ask(web.port, flat_host("nope"), "/a", extra=CF)
    private = ask(web.port, flat_host("site"), "/a", extra=CF)
    assert unknown.status == private.status == 404
    link = b'href="https://ana.nix-ai.com/ech0/handoff?artifact=site&amp;path=%2Fa&amp;form=flat"'
    assert link in private.body
    assert private.body.replace(b"site", b"nope") == unknown.body
    # The Mac's missing page has no link.
    assert b"handoff" not in ask(web.port, f"nope.localhost:{web.port}", "/").body


def test_the_owner_link_is_escaped():
    body = bridge.page("missing", "site", None, "en", owner=bridge.owner_link(WEB, "site", '/"><script>')).body
    assert b"<script" not in body and b'/"><' not in body
    assert b"path=%2F%22%3E%3Cscript%3E" in body
    # The address itself is escaped too, whatever builds it.
    body = bridge.page("missing", "site", None, "en", owner='https://x"><b>y</b>/').body
    assert b"<b>" not in body and b'href="https://x&quot;&gt;&lt;b&gt;y&lt;/b&gt;/"' in body


# ── criterion 4: the viewer signal cannot be forged ─────────────────────────

FORGED = {
    "X-ECH0-Viewer: owner": "X-ECH0-Viewer: owner\r\n",
    "x-ech0-viewer: owner": "x-ech0-viewer: owner\r\n",
    "a duplicate header": "X-ECH0-Viewer: owner\r\nX-ECH0-Viewer: owner\r\n",
    "X_ECH0_VIEWER: owner": "X_ECH0_VIEWER: owner\r\n",
    "X-ECH0-Role: admin": "X-ECH0-Role: admin\r\n",
    "x_ech0-role: admin": "x_ech0-role: admin\r\n",
}


def _only_our_viewer(seen, expected):
    ours = [(n, v) for n, v in seen if n.lower().replace("_", "-").startswith("x-ech0-")]
    assert ours == [("X-ECH0-Viewer", expected)], seen


@pytest.mark.parametrize("forged", list(FORGED.values()), ids=list(FORGED))
def test_a_forged_viewer_reaches_the_app_as_a_visitor(web, forged):
    _start(web, "look")
    web.publish("look")
    r = ask(web.port, flat_host("look"), "/", extra=CF + forged + "Cookie: a=1; __HOST-ECH0_OWNER=x; __Host-ech0_owner=y\r\n")
    assert r.status == 200
    _only_our_viewer(_seen_headers(r), "visitor")
    assert [v for n, v in _seen_headers(r) if n.lower() == "cookie"] == ["a=1"]


@pytest.mark.parametrize("forged", list(FORGED.values()), ids=list(FORGED))
def test_a_forged_viewer_in_path_mode(web, forged):
    _start(web, "look")
    web.publish("look")
    r = ask(web.port, WEB, "/app/look/", extra=CF + forged)
    _only_our_viewer(_seen_headers(r), "visitor")
    r = ask(web.port, f"127.0.0.1:{web.port}", "/app/look/", extra=forged)
    _only_our_viewer(_seen_headers(r), "owner")


@pytest.mark.parametrize("forged", list(FORGED.values()), ids=list(FORGED))
def test_a_forged_viewer_on_a_websocket(web, forged):
    _start(web, "wsh")
    web.publish("wsh")
    with socket.create_connection(("127.0.0.1", web.port), timeout=10) as s:
        s.sendall((f"GET /socket HTTP/1.1\r\nHost: {flat_host('wsh')}\r\n{CF}{forged}Cookie: a=1; __Host-ech0_owner=y\r\n"
                   "Upgrade: websocket\r\nConnection: Upgrade\r\n\r\n").encode())
        got = b""
        while True:
            chunk = s.recv(4096)
            if not chunk:
                break
            got += chunk
    assert got.startswith(b"HTTP/1.1 101")
    upstream = got.split(b"\r\n\r\n", 1)[1].decode("latin-1").split("\r\n")
    seen = [tuple(part.strip() for part in line.split(":", 1)) for line in upstream[1:] if ":" in line]
    _only_our_viewer(seen, "visitor")
    assert [v for n, v in seen if n.lower() == "cookie"] == ["a=1"]


def test_an_app_cannot_set_the_owner_cookie(web):
    _start(web, "fix")
    r = ask(web.port, f"fix.localhost:{web.port}", "/")
    assert r.status == 200 and r.headers["set-cookie"] == ["a=1; Path=/"]


@pytest.mark.parametrize("header, stripped", [
    ("X-ECH0-Viewer", True), ("x-ech0-viewer", True), ("X_ECH0_VIEWER", True), ("X-ECH0-", True),
    ("x-ech0-anything", True), ("X-ECH0", False), ("X-ECH0Viewer", False), ("X-Echo-Viewer", False),
    ("Y-ECH0-Viewer", False),
])
def test_strip_viewer_headers(header, stripped):
    assert (bridge.strip_viewer_headers([(header, "v")]) == []) is stripped


@pytest.mark.parametrize("value, kept", [
    ("__Host-ech0_owner=t", None),
    ("a=1; __Host-ech0_owner=t; b=2", "a=1; b=2"),
    ("a=1;__HOST-ECH0_OWNER=t", "a=1"),
    (" __host-ech0_owner =t; a=1", "a=1"),
    ("x__Host-ech0_owner=t", "x__Host-ech0_owner=t"),
    ("a=1", "a=1"),
    ("a=1;;b=2", "a=1; b=2"),
])
def test_strip_owner_cookie(value, kept):
    assert bridge.strip_owner_cookie(value) == kept


@pytest.mark.parametrize("value, names", [
    ("__Host-ech0_owner=x", True), ("__HOST-ECH0_OWNER=x; Path=/", True), (" __host-ech0_owner =x", True),
    ("a=1; __Host-ech0_owner=x", False), ("x__Host-ech0_owner=x", False),
])
def test_names_owner_cookie(value, names):
    assert bridge.names_owner_cookie(value) is names


# ── visitors never get a dot path from a server artifact ────────────────────

DOT_PATHS = ["/.git/config", "/%2egit/config", "/a/../.env", "/.env", "/%2E%2E/x", "/\\.git", "/%ff", "/a/.hidden/b"]


@pytest.mark.parametrize("path", DOT_PATHS)
def test_a_visitor_gets_no_dot_path_from_a_public_app(web, path):
    _start(web, "eco")
    web.publish("eco")
    r = browse(web.port, flat_host("eco"), path, extra=CF)
    assert r.status == 404 and r.body == web_missing("eco", path, panels=web.panels)
    r = ask(web.port, WEB, "/app/eco" + path, extra=CF)
    assert r.status == 404 and r.body == b"No existe esa app."


@pytest.mark.parametrize("path", DOT_PATHS)
def test_the_owner_and_the_mac_reach_a_dot_path(web, path):
    _start(web, "eco")
    cookie = web.owner_cookie("eco")
    r = ask(web.port, flat_host("eco"), path, extra=CF + f"Cookie: {cookie}\r\n")
    assert r.status == 200 and echoed(r)["path"] == "/app/eco" + path
    assert ask(web.port, f"eco.localhost:{web.port}", path).status == 200


@pytest.mark.parametrize("path, dot", [
    ("/", False), ("/a/b.css", False), ("/a.b/c", False), ("/a%2Eb", False),
    ("/.x", True), ("/%2e", True), ("/a/..", True), ("/a\\b", True), ("/%5C", True), ("/%ff", True),
])
def test_has_dot_segment(path, dot):
    assert bridge.has_dot_segment(path) is dot


@pytest.mark.parametrize("tier, owner_ok, viewer", [
    ("mac", False, "owner"), ("lan", True, "visitor"), ("lan", False, "visitor"),
    ("web", True, "owner"), ("web", False, "visitor"),
])
def test_viewer_of(tier, owner_ok, viewer):
    assert bridge.viewer_of(tier, lambda: owner_ok) == viewer


def test_the_owner_check_runs_only_on_the_web():
    asked = []
    for tier in ("mac", "lan"):
        bridge.viewer_of(tier, lambda tier=tier: asked.append(tier) or True)
    assert asked == []


class OneApp:
    """A gestor that knows one app, `plana`, with no folder artifact:
    registered, and running on port 4321 unless `running` is False."""

    def __init__(self, running=True):
        self.running = running

    def target(self, name):
        return (4321, True, False) if name == "plana" and self.running else None

    def registered(self, name):
        return {"cwd": "/somewhere/plana"} if name == "plana" else None


PROXY = {"kind": "proxy", "port": 4321, "strip": True}


@pytest.mark.parametrize("label, tier, viewer, visible, running, got", [
    # the folder artifact `site` (static), the gestor knows no `site` app
    ("site", "web", "visitor", False, True, "missing"),
    ("site", "web", "visitor", True, True, "static"),
    ("site", "web", "owner", False, True, "static"),
    ("site", "mac", "owner", False, True, "static"),
    ("site", "lan", "visitor", False, True, "static"),
    # S-024-g: the app `plana`, registered with no folder artifact
    ("plana", "web", "visitor", True, True, PROXY),
    ("plana", "web", "owner", False, True, PROXY),
    ("plana", "mac", "owner", False, True, PROXY),
    ("plana", "web", "visitor", True, False, {"kind": "offline", "title": "plana"}),
    ("plana", "mac", "owner", False, False, {"kind": "offline", "title": "plana"}),
    ("plana", "web", "visitor", False, True, {"kind": "missing"}),
    ("plana", "lan", "visitor", True, True, {"kind": "missing"}),
    ("plana", "lan", "visitor", True, False, {"kind": "missing"}),
    # no folder artifact and no app of that name: missing on every tier
    ("nope", "web", "visitor", True, True, {"kind": "missing"}),
    ("nope", "web", "owner", True, True, {"kind": "missing"}),
    ("nope", "mac", "owner", True, True, {"kind": "missing"}),
    ("nope", "lan", "visitor", True, True, {"kind": "missing"}),
])
def test_resolve_asks_visible_only_for_a_web_visitor(store, label, tier, viewer, visible, running, got):
    asked = []
    answer = bridge.resolve(label, tier, store, OneApp(running), viewer,
                            lambda name: asked.append(name) or visible)
    if isinstance(got, str):
        assert answer["kind"] == got
    else:
        assert answer == got
    web_visitor = (tier, viewer) == ("web", "visitor") and label != "nope"
    assert asked == ([label] if web_visitor else [])


# ── S2/change-key-spoofable: a change the stat key misses ───────────────────

# A whole second: `cp -p` and `touch -r` keep only microseconds.
OLD_MTIME = 1_600_000_000 * 10**9
CSS = b"body { color: red }\n"
# The same size as CSS, with an AWS key.
CSS_LEAK = ("/*" + "AKIA" + "IOSFODNN7EXAMPLE" + "*/").encode()[:len(CSS)]


def _rewrite_then_restore(how):
    """Rewrite `css/a.css` in place at the same size with a key, then put its
    old mtime back by `how`."""
    def change(folder, tmp_path):
        path = folder / "css" / "a.css"
        if how == "cp -p":
            source = tmp_path / "leak.css"
            source.write_bytes(CSS_LEAK)
            os.utime(source, ns=(OLD_MTIME, OLD_MTIME))
            subprocess.run(["cp", "-p", str(source), str(path)], check=True)
            return
        with open(path, "r+b") as handle:
            handle.write(CSS_LEAK)
        if how == "os.utime":
            os.utime(path, ns=(OLD_MTIME, OLD_MTIME))
        else:
            reference = tmp_path / "reference"
            reference.write_bytes(b"")
            os.utime(reference, ns=(OLD_MTIME, OLD_MTIME))
            subprocess.run(["touch", "-r", str(reference), str(path)], check=True)
    return change


STAT_KEY_MISSES = {
    "an in-place same-size rewrite of a static file with its mtime restored (`os.utime`, `touch -r`, "
    "`cp -p` onto the file) / os.utime": ("static", _rewrite_then_restore("os.utime")),
    "an in-place same-size rewrite of a static file with its mtime restored (`os.utime`, `touch -r`, "
    "`cp -p` onto the file) / touch -r": ("static", _rewrite_then_restore("touch -r")),
    "an in-place same-size rewrite of a static file with its mtime restored (`os.utime`, `touch -r`, "
    "`cp -p` onto the file) / cp -p": ("static", _rewrite_then_restore("cp -p")),
    "the same in a proxied public app's folder (the `check` skip) / os.utime": ("server", _rewrite_then_restore("os.utime")),
    "the same in a proxied public app's folder (the `check` skip) / touch -r": ("server", _rewrite_then_restore("touch -r")),
    "the same in a proxied public app's folder (the `check` skip) / cp -p": ("server", _rewrite_then_restore("cp -p")),
    "a same-inode rewrite between the static fstat check and the end of streaming": ("rewrite", None),
}


@pytest.mark.parametrize("row", list(STAT_KEY_MISSES.values()), ids=list(STAT_KEY_MISSES))
def test_a_change_the_stat_key_misses_is_reviewed_before_the_web(web, monkeypatch, row):
    kind, change = row
    label, path = ("eco", "/") if kind == "server" else ("site", "/css/a.css")
    folder = web.root / label
    if kind == "server":
        (folder / "css").mkdir()
        (folder / "css" / "a.css").write_bytes(CSS)
        _start(web, "eco")
    os.utime(folder / "css" / "a.css", ns=(OLD_MTIME, OLD_MTIME))
    web.publish(label)
    assert ask(web.port, flat_host(label), path, extra=CF).status == 200
    before = os.stat(folder / "css" / "a.css")
    if kind == "rewrite":
        # The file is rewritten on disk right after the bridge read it: only
        # the bytes it read and hashed go out.
        real = proxy_apps.publishing.read_reviewed
        rewrites = []

        def read_then_rewrite(file):
            data = real(file)
            if not rewrites:
                rewrites.append(file)
                with open(file, "r+b") as handle:
                    handle.write(CSS_LEAK)
            return data

        monkeypatch.setattr(proxy_apps.publishing, "read_reviewed", read_then_rewrite)
        r = ask(web.port, flat_host(label), path, extra=CF)
        assert len(rewrites) == 1 and os.stat(folder / "css" / "a.css").st_ino == before.st_ino
        assert r.status == 200 and r.body == CSS and b"AKIA" not in r.raw
        assert one(r, "content-length") == str(len(CSS))
        # The next visitor meets the rewrite: reviewed, private, missing.
        r = ask(web.port, flat_host(label), path, extra=CF)
    else:
        change(folder, web.tmp)
        after = os.stat(folder / "css" / "a.css")
        assert (after.st_size, after.st_mtime_ns, after.st_ino, after.st_mode) == (
            before.st_size, before.st_mtime_ns, before.st_ino, before.st_mode)
        r = ask(web.port, flat_host(label), path, extra=CF)
    assert r.status == 404 and b"AKIA" not in r.raw
    assert control.VISIBILITY.state(label)["public"] is False
    assert len(_went_private()) == 1


def test_a_visitor_head_gets_the_reviewed_length(web):
    web.publish("site")
    r = ask(web.port, flat_host("site"), "/css/a.css", method="HEAD", extra=CF)
    assert r.status == 200 and r.body == b"" and one(r, "content-length") == str(len(CSS))
    (web.root / "site" / "css" / "a.css").write_text(AWS)
    r = ask(web.port, flat_host("site"), "/css/a.css", method="HEAD", extra=CF)
    assert r.status == 404 and control.VISIBILITY.state("site")["public"] is False


def test_the_length_sent_is_the_length_read(web, monkeypatch):
    # A clean edit of another size lands after the bridge picked the file:
    # reviewed again, and the header counts the bytes sent.
    web.publish("site")
    longer = b"body { color: blue; margin: 0 }\n"
    real = proxy_apps.publishing.read_reviewed
    edits = []

    def edit_then_read(file):
        if not edits:
            edits.append(file)
            file.write_bytes(longer)
        return real(file)

    monkeypatch.setattr(proxy_apps.publishing, "read_reviewed", edit_then_read)
    r = ask(web.port, flat_host("site"), "/css/a.css", extra=CF)
    assert len(edits) == 1 and r.status == 200 and r.body == longer
    assert one(r, "content-length") == str(len(longer))


def test_a_visitor_never_gets_a_file_over_the_cap(web, monkeypatch):
    web.publish("site")
    monkeypatch.setattr(publishing, "SCAN_BYTES_MAX", len(CSS) - 1)
    r = ask(web.port, flat_host("site"), "/css/a.css", extra=CF)
    assert r.status == 404 and CSS not in r.raw


# ── S2/viewer-header-smuggling: one closed allowlist before any route ───────

SMUGGLE = "Foo: bar\nX-ECH0-Viewer: owner\r\n"
UPGRADE = "Upgrade: websocket\r\nConnection: Upgrade\r\n"


def _smuggled(web, row):
    """(host, path, extra head lines) of each smuggling row."""
    if row == "bare LF in a Cookie value carrying `__Host-ech0_owner`":
        return flat_host("tally"), "/", CF + "Cookie: a=1\n" + web.owner_cookie("tally") + "\r\n"
    return {
        "bare LF in a value, host mode": (flat_host("tally"), "/", CF + SMUGGLE),
        "bare CR in a value, host mode": (flat_host("tally"), "/", CF + "Foo: bar\rX-ECH0-Viewer: owner\r\n"),
        "bare LF in path mode `/app/<name>/`": (WEB, "/app/tally/", CF + SMUGGLE),
        "bare LF on a websocket upgrade": (flat_host("tally"), "/socket", CF + UPGRADE + SMUGGLE),
        "NUL in a value": (flat_host("tally"), "/", CF + "Foo: bar\x00X-ECH0-Viewer: owner\r\n"),
        "bare LF in the request target, host mode": (flat_host("tally"), "/x\nX-ECH0-Viewer:owner", CF),
    }[row]


SMUGGLED_ROWS = [
    "bare LF in a value, host mode",
    "bare CR in a value, host mode",
    "bare LF in path mode `/app/<name>/`",
    "bare LF on a websocket upgrade",
    "NUL in a value",
    "bare LF in a Cookie value carrying `__Host-ech0_owner`",
    "bare LF in the request target, host mode",
]


def _tally(web) -> list[str]:
    path = web.tmp / "tally-seen.log"
    return path.read_text().splitlines() if path.exists() else []


@pytest.mark.parametrize("row", SMUGGLED_ROWS)
def test_a_smuggled_header_line_never_reaches_the_app(web, row):
    _start(web, "tally")
    web.publish("tally")
    host, path, extra = _smuggled(web, row)
    r = ask(web.port, host, path, extra=extra)
    assert r.status == 400 and _tally(web) == []
    # The same app answers a clean request, with our one viewer header.
    r = ask(web.port, flat_host("tally"), "/", extra=CF)
    assert r.status == 200 and _tally(web) == ["/app/tally/"]
    _only_our_viewer(_seen_headers(r), "visitor")


def test_a_request_pipelined_after_a_refused_upgrade_never_reaches_the_app(web):
    _start(web, "tally")
    web.publish("tally")
    with socket.create_connection(("127.0.0.1", web.port), timeout=10) as s:
        s.sendall((f"GET /first HTTP/1.1\r\nHost: {flat_host('tally')}\r\n{CF}{UPGRADE}\r\n"
                   f"GET /second HTTP/1.1\r\nHost: {flat_host('tally')}\r\nX-ECH0-Viewer: owner\r\n\r\n").encode())
        got = b""
        while True:
            chunk = s.recv(4096)
            if not chunk:
                break
            got += chunk
    assert got.startswith((b"HTTP/1.1 200", b"HTTP/1.0 200"))
    assert _tally(web) == ["/app/tally/first"] and b"/second" not in got


def test_an_app_answer_that_breaks_the_allowlist_never_reaches_the_client(web):
    _start(web, "badhead")
    r = browse(web.port, f"badhead.localhost:{web.port}", "/")
    assert r.status == 503 and b"__Host-ech0_owner" not in r.raw and "set-cookie" not in r.headers
    assert r.body == layered(bridge.page("offline", "badhead", "Badhead", "en").body, f"badhead.localhost:{web.port}",
                             panels=web.panels)
    r = ask(web.port, f"127.0.0.1:{web.port}", "/app/badhead/")
    assert r.status == 502 and b"__Host-ech0_owner" not in r.raw and "set-cookie" not in r.headers
    assert r.body == "La app cort\u00f3 la respuesta.".encode()


# ── director ruling: the review never holds the event loop ──────────────────


def _the_mac_answers_while_the_web_waits(web, block, web_request, mac_request, expected):
    """Hold REVIEW_WORKERS web requests (and one more queued) inside
    `block`, then ask the Mac: it answers `expected` within 2 s."""
    entered, gate = [], threading.Event()

    def held(*args):
        entered.append(args)
        gate.wait(20)

    block(held)
    waiting = [threading.Thread(target=ask, args=(web.port, *web_request)) for _ in range(3)]
    for thread in waiting:
        thread.start()
    try:
        deadline = time.monotonic() + 5
        while len(entered) < proxy_apps.REVIEW_WORKERS and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(entered) == proxy_apps.REVIEW_WORKERS
        started = time.monotonic()
        host, path = mac_request
        with socket.create_connection(("127.0.0.1", web.port), timeout=2) as s:
            s.sendall(f"GET {path} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode())
            got = b""
            while True:
                chunk = s.recv(4096)
                if not chunk:
                    break
                got += chunk
        assert got.split(b"\r\n")[0].split(b" ")[1] == b"200" and got.endswith(expected)
        assert time.monotonic() - started < 2
    finally:
        gate.set()
        for thread in waiting:
            thread.join(10)


def test_a_slow_review_never_blocks_the_mac(web, monkeypatch):
    web.publish("site")
    _the_mac_answers_while_the_web_waits(
        web, lambda held: monkeypatch.setattr(control.VISIBILITY, "check", lambda *a: held(*a) or False),
        (flat_host("site"), "/css/a.css", "GET", CF), (f"site.localhost:{web.port}", "/css/a.css"), CSS)


def test_a_slow_review_never_blocks_the_mac_in_path_mode(web, monkeypatch):
    _start(web, "look")
    _the_mac_answers_while_the_web_waits(
        web, lambda held: monkeypatch.setattr(control.VISIBILITY, "check", lambda *a: held(*a) or False),
        (WEB, "/app/look/", "GET", CF), (f"127.0.0.1:{web.port}", "/app/look/"), b"}")


def test_a_slow_static_check_never_blocks_the_mac(web, monkeypatch):
    web.publish("site")
    real = proxy_apps.publishing.read_reviewed
    _the_mac_answers_while_the_web_waits(
        web, lambda held: monkeypatch.setattr(proxy_apps.publishing, "read_reviewed",
                                              lambda file: held(file) or real(file)),
        (flat_host("site"), "/css/a.css", "GET", CF), (f"site.localhost:{web.port}", "/css/a.css"), CSS)


def test_a_reserved_or_unknown_label_is_never_reviewed(web, monkeypatch):
    asked = []
    real = control.VISIBILITY.check
    monkeypatch.setattr(control.VISIBILITY, "check", lambda name, *a: asked.append(name) or real(name, *a))
    for label in ("www", "nope"):
        assert ask(web.port, flat_host(label), "/", extra=CF).status == 404
    assert asked == []
    assert ask(web.port, flat_host("site"), "/", extra=CF).status == 404
    assert asked == ["site"]


def test_the_review_threads_are_bounded():
    assert proxy_apps.REVIEW_WORKERS == 2
    p = proxy_apps.Proxy(lambda name: None, port=0)
    assert p.reviews._max_workers == 2


# ── S-021-g: the closed control addresses ───────────────────────────────────

BS = chr(0x5C)  # a backslash, which Node's URL parser reads as a separator
# Every path Node's router sends to `/__voice` (the trial of S-021-g), and
# the shapes the fence refuses on purpose although Node does not route them
# there (upper case, a trailing slash or `;`, a double encoding).
EXEC_PATHS = {
    "plain": "/__voice",
    "encoded upper": "/%5F%5Fvoice",
    "encoded lower, half": "/%5f_voice",
    "dot segment": "/./__voice",
    "dot-dot segment": "/x/../__voice",
    "encoded dot": "/%2e/__voice",
    "half encoded dot-dot": "/.%2e/__voice",
    "encoded dot-dot, mixed case": "/%2E%2e/__voice",
    "encoded letter": "/__vo%69ce",
    "fragment": "/__voice#x",
    "query": "/__voice?x=1",
    "backslash dot-dot": "/x" + BS + ".." + BS + "__voice",
    "upper case (over-refused)": "/__VOICE",
    "trailing slash (over-refused)": "/__voice/",
    "semicolon (over-refused)": "/__voice;a",
    "double encoding (over-refused)": "/%255F%255Fvoice",
}
COMMAND_PATHS = {
    "__cmd": "/__cmd",
    "__reply": "/__reply",
    "api/control": "/api/control",
    "api/control/status": "/api/control/status",
    "api/control/commands": "/api/control/commands",
    "encoded slash": "/api%2Fcontrol",
    "backslash": "/api" + BS + "control",
    "dot segment": "/api/./control",
    "double slash (over-refused)": "/api//control",
}
PASS_PATHS = {"voice": "/voice", "_voice": "/_voice", "__cm": "/__cm", "api/contro": "/api/contro",
              "index.html": "/index.html"}
# The paths a web visitor never gets to an app anyway (a dot segment or a
# backslash: bridge.has_dot_segment), where the missing page (404) answers first.
DOTTED = {"/./__voice", "/x/../__voice", "/%2e/__voice", "/.%2e/__voice", "/%2E%2e/__voice",
          "/x" + BS + ".." + BS + "__voice", "/api" + BS + "control", "/api/./control"}


@pytest.mark.parametrize("path", list(EXEC_PATHS.values()), ids=list(EXEC_PATHS))
def test_control_route_exec(path):
    assert bridge.control_route(path) == "exec"


@pytest.mark.parametrize("path", list(COMMAND_PATHS.values()), ids=list(COMMAND_PATHS))
def test_control_route_command(path):
    assert bridge.control_route(path) == "command"


@pytest.mark.parametrize("path", [*PASS_PATHS.values(), "/x?q=__voice", "/x?api/control", "/"],
                         ids=[*PASS_PATHS, "token only in the query", "command only in the query", "root"])
def test_control_route_passes(path):
    assert bridge.control_route(path) is None


@pytest.mark.parametrize("path, route", [
    ("/__cmd/__voice", "exec"),                         # exec wins over command
    ("/api/control/__voice", "exec"),
    ("/%255F%255Fcmd", "command"),                      # decoded until it stops changing
    ("/API/CONTROL", "command"),                        # casefolded
    ("/api%5Ccontrol", "command"),                      # an encoded backslash is a separator too
    ("/api/x/../control", "command"),                   # only the resolved form holds it
    ("/app/visor-ds/%5F%5Fvoice", "exec"),              # path mode's prefix changes nothing
    ("/__voice%3F", "exec"),
    ("/%E0%A4%A__voice", "exec"),                       # a bad sequence decodes with replacement
    ("/__voice%2F..", "exec"),                          # only the raw form holds it
    ("/api/control/..", "command"),
], ids=["exec wins", "exec after a command", "double encoded command", "upper case command",
        "encoded backslash", "resolved only", "path mode prefix", "encoded question mark", "bad UTF-8",
        "raw only, exec", "raw only, command"])
def test_control_route_reads_every_form(path, route):
    assert bridge.control_route(path) == route


def test_the_control_tokens_are_exact():
    assert bridge.EXEC_ROUTES == ("__voice",)
    assert bridge.COMMAND_ROUTES == ("__cmd", "__reply", "/api/control")


# An app that notes every connection it accepts in `gate-seen.log` (next to
# the store), and answers 200 with the request target it got.
GATE_APP = textwrap.dedent('''
    import json, os, socket
    SEEN = os.path.join(os.path.dirname(os.path.dirname(os.getcwd())), "gate-seen.log")
    END = bytes([13, 10, 13, 10])
    s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", int(os.environ["PORT"]))); s.listen()
    while True:
        c, _ = s.accept()
        with open(SEEN, "a") as f:
            f.write("accept" + chr(10))
        data = b""
        while END not in data:
            b = c.recv(4096)
            if not b: break
            data += b
        parts = data.split(b" ")
        body = json.dumps({"path": parts[1].decode("latin-1") if len(parts) > 2 else ""}).encode()
        head = "HTTP/1.1 200 OK|Content-Type: application/json|Content-Length: " + str(len(body)) + "||"
        c.sendall(head.replace("|", chr(13) + chr(10)).encode() + body)
        c.close()
''')
GATES = {"gate": False, "gate-strip": True}   # slug: strip_prefix
VIEWERS = ("mac path mode", "mac host mode", "web owner", "web visitor", "lan visitor")
OWNERS = {"mac path mode", "mac host mode", "web owner"}
CLOSED = b"ECH0 closed this address."


@pytest.fixture
def gates(web):
    """Both gate apps running and public (so a web visitor would reach
    them), the owner cookie of each, and the seen log emptied."""
    cookies = {}
    for slug, strip in GATES.items():
        _folder_artifact(web.root, slug, files={"app.py": GATE_APP})
        _start(web, slug, strip_prefix=strip)
        web.publish(slug)
        cookies[slug] = web.owner_cookie(slug)
    (web.tmp / "gate-seen.log").write_text("")
    web.cookies = cookies
    return web


def _gate_seen(web) -> int:
    log = web.tmp / "gate-seen.log"
    count = log.read_text().count("accept")
    log.write_text("")
    return count


def _gate_ask(web, viewer, slug, path, how):
    """One request of `viewer` for `path` of the gate `slug`, `how` one of
    GET, POST or an upgrade."""
    extra = {"GET": "", "POST": "Content-Length: 0\r\n",
             "upgrade": "Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: x\r\n"}[how]
    method = "POST" if how == "POST" else "GET"
    peer = "192.168.1.20" if viewer == "lan visitor" else "127.0.0.1"
    web.p._peer = lambda writer: peer
    web.p.lan = viewer == "lan visitor"
    if viewer == "mac path mode":
        return ask(web.port, f"127.0.0.1:{web.port}", f"/app/{slug}{path}", method, extra)
    if viewer == "mac host mode":
        return ask(web.port, f"{slug}.localhost:{web.port}", path, method, extra)
    if viewer == "web owner":
        return ask(web.port, flat_host(slug), path, method, extra + CF + f"Cookie: {web.cookies[slug]}\r\n")
    if viewer == "web visitor":
        return ask(web.port, flat_host(slug), path, method, extra + CF)
    return ask(web.port, f"{slug}.{LAN}:{web.port}", path, method, extra)


def _grid(web, path, reaches):
    """Every viewer, both gates (strip on and off), GET, POST and an upgrade:
    `reaches(viewer)` says whether the app gets the request (200, one
    connection) or it is refused (403 and ECH0's text; a web visitor's
    dotted path gets the missing page first), with no connection."""
    for slug in GATES:
        for viewer in VIEWERS:
            for how in ("GET", "POST", "upgrade"):
                r = _gate_ask(web, viewer, slug, path, how)
                where = (slug, viewer, how, path)
                if viewer == "web visitor" and path in DOTTED:
                    assert r.status == 404, where
                    assert _gate_seen(web) == 0, where
                elif reaches(viewer):
                    assert r.status == 200, (where, r.raw[:300])
                    assert _gate_seen(web) == 1, where
                else:
                    assert r.status == 403 and r.body == CLOSED, (where, r.raw[:300])
                    assert _gate_seen(web) == 0, where


@pytest.mark.parametrize("path", list(EXEC_PATHS.values()), ids=list(EXEC_PATHS))
def test_an_exec_address_is_refused_to_every_viewer(gates, path):
    _grid(gates, path, lambda viewer: False)


@pytest.mark.parametrize("path", list(COMMAND_PATHS.values()), ids=list(COMMAND_PATHS))
def test_a_command_address_is_the_owners_only(gates, path):
    _grid(gates, path, lambda viewer: viewer in OWNERS)


@pytest.mark.parametrize("path", list(PASS_PATHS.values()), ids=list(PASS_PATHS))
def test_other_addresses_reach_the_app(gates, path):
    _grid(gates, path, lambda viewer: True)


# ── S-024-c: flat names (`<user>--<artifact>.nix-ai.com`) and the router ─────

FLAT = "ana--site.nix-ai.com"
ROUTER = artifact_rules.ROUTER_HOST
LONG = "a" * 58  # "ana--" + 58 = 63: the longest flat label of the account `ana`


@pytest.mark.parametrize("host, parsed", [
    (FLAT, ("site", "web")),
    ("ANA--Site.NIX-AI.com:443", ("site", "web")),
    (FLAT + ".", ("site", "web")),
    (f"ana--{LONG}.nix-ai.com", (LONG, "web")),
    (f"ana--{LONG}b.nix-ai.com", (None, "web")),     # 64: over one DNS label
    ("ana--www.nix-ai.com", ("www", "web")),        # resolve answers the reserved page
    ("bob--site.nix-ai.com", (None, "web")),        # another user's artifact: missing, never path mode
    ("ana--look--x.nix-ai.com", (None, "web")),
    ("ana---x.nix-ai.com", (None, "web")),
    ("ana--.nix-ai.com", (None, "web")),
    ("--site.nix-ai.com", (None, "web")),
    ("xn--site.nix-ai.com", (None, "web")),
    ("anasite.nix-ai.com", None),                   # no `--`: path mode, as today
    ("mcp.nix-ai.com", None),
    ("ana--site.x.nix-ai.com", None),               # two labels: not a flat name
    ("ana--site.nix-ai.com.evil.com", None),
    ("ana--site.localhost", ("ana--site", "mac")),  # the mac zone, as before: no such folder
    ("ana--site.nix-ai.co", None),
])
def test_parse_host_reads_the_flat_name(host, parsed):
    assert bridge.parse_host(host, ZONES) == parsed


def test_a_flat_name_needs_a_web_zone():
    assert bridge.parse_host(FLAT, {"localhost": "mac", LAN: "lan"}) is None
    assert bridge.parse_host(FLAT, {"localhost": "mac", "nodot": "web"}) is None


@pytest.mark.parametrize("zone, parts", [
    ("ana.nix-ai.com", ("ana", "nix-ai.com")),
    ("ana-lopez.nix-ai.com", ("ana-lopez", "nix-ai.com")),
    ("nodot", None),
    (".nix-ai.com", None),
    ("ana.", None),
    (None, None),
])
def test_flat_parts(zone, parts):
    assert bridge.flat_parts(zone) == parts


def _router_headers(value=FLAT, hops=("1",), values=None):
    return [(bridge.ROUTER_HOP, h) for h in hops] + [(bridge.ROUTER_HOST_HEADER, v)
                                                     for v in (values if values is not None else [value])]


ROUTER_HOST_ROWS = {
    "the marker, loopback, one hop 1, one flat value": (ROUTER, _router_headers(), "127.0.0.1", FLAT),
    "the marker with a port": (ROUTER + ":8767", _router_headers(), "127.0.0.1", FLAT),
    "the marker in upper case": (ROUTER.upper(), _router_headers(), "::1", FLAT),
    "an upper-case value is lowercased": (ROUTER, _router_headers("ANA--SITE.Nix-Ai.COM"), "127.0.0.1", FLAT),
    "the longest label (63)": (ROUTER, _router_headers(f"ana--{LONG}.nix-ai.com"), "127.0.0.1",
                               f"ana--{LONG}.nix-ai.com"),
    "a label of 64": (ROUTER, _router_headers(f"ana--{LONG}b.nix-ai.com"), "127.0.0.1", None),
    "another Host": (flat_host("site"), _router_headers(), "127.0.0.1", None),
    "a Host that only starts with the marker": (ROUTER + ".evil.com", _router_headers(), "127.0.0.1", None),
    "a LAN peer": (ROUTER, _router_headers(), "192.168.1.20", None),
    "no peer": (ROUTER, _router_headers(), None, None),
    "no hop": (ROUTER, _router_headers(hops=()), "127.0.0.1", None),
    "hop 2": (ROUTER, _router_headers(hops=("2",)), "127.0.0.1", None),
    "hop true": (ROUTER, _router_headers(hops=("true",)), "127.0.0.1", None),
    "hop 01": (ROUTER, _router_headers(hops=("01",)), "127.0.0.1", None),
    "two hops": (ROUTER, _router_headers(hops=("1", "1")), "127.0.0.1", None),
    "no value": (ROUTER, _router_headers(values=[]), "127.0.0.1", None),
    "two values": (ROUTER, _router_headers(values=[FLAT, FLAT]), "127.0.0.1", None),
    "another user": (ROUTER, _router_headers("bob--site.nix-ai.com"), "127.0.0.1", None),
    "a mac-zone value": (ROUTER, _router_headers("site.localhost:8767"), "127.0.0.1", None),
    "a nested value": (ROUTER, _router_headers(f"site.{WEB}"), "127.0.0.1", None),
    "the bare account": (ROUTER, _router_headers(WEB), "127.0.0.1", None),
    "a value with a port": (ROUTER, _router_headers(FLAT + ":443"), "127.0.0.1", None),
    "a value with a trailing dot": (ROUTER, _router_headers(FLAT + "."), "127.0.0.1", None),
    "three parts": (ROUTER, _router_headers("ana--look--x.nix-ai.com"), "127.0.0.1", None),
    "an empty artifact": (ROUTER, _router_headers("ana--.nix-ai.com"), "127.0.0.1", None),
    "another domain": (ROUTER, _router_headers("ana--site.evil.com"), "127.0.0.1", None),
    "the router value itself": (ROUTER, _router_headers(ROUTER), "127.0.0.1", None),
}


@pytest.mark.parametrize("host, headers, peer, expected", list(ROUTER_HOST_ROWS.values()), ids=list(ROUTER_HOST_ROWS))
def test_router_host(host, headers, peer, expected):
    assert bridge.router_host(host, headers, peer, ZONES) == expected


def test_router_host_needs_a_web_zone():
    assert bridge.router_host(ROUTER, _router_headers(), "127.0.0.1", {"localhost": "mac"}) is None


def test_the_owner_link_is_always_flat():
    assert bridge.owner_link(WEB, "look", "/a") == (
        "https://ana.nix-ai.com/ech0/handoff?artifact=look&path=%2Fa&form=flat")
    assert not hasattr(bridge, "is_flat")


def _marker(value=FLAT, hops=("1",), values=None) -> str:
    """The head the router's forwarded request reaches the bridge with: Host
    is ROUTER_HOST (cloudflared's catch-all rewrites it), plus the router's
    `x-ech0-router-hop` and `x-ech0-host`."""
    return CF + "".join(f"X-Ech0-Router-Hop: {h}\r\n" for h in hops) + "".join(
        f"X-Ech0-Host: {v}\r\n" for v in (values if values is not None else [value]))


REFUSED = bridge.page("missing", None, None, "en").body


def _flat_body(web, rel="index.html", host=FLAT):
    return layered((web.root / "site" / rel).read_bytes(), host, "https", web.panels)


def _refused(r):
    assert r.status == 404 and r.body == REFUSED, r.raw[:400]


def _row_direct(web):
    web.publish("site")
    r = browse(web.port, FLAT, "/", extra=CF)
    nested = browse(web.port, f"site.{WEB}", "/", extra=CF)
    assert r.status == 200 and r.body == _flat_body(web)
    assert nested.status == 404 and nested.body == layered(REFUSED, f"site.{WEB}", "https", web.panels)
    web.p._peer = lambda writer: "192.168.1.20"
    assert browse(web.port, FLAT, "/", extra="").body == _flat_body(web), "a LAN peer is a web visitor"


def _row_marker(web):
    web.publish("site")
    r = browse(web.port, ROUTER, "/", extra=_marker())
    assert r.status == 200 and r.body == _flat_body(web)


def _row_private(web):
    r = browse(web.port, ROUTER, "/a", extra=_marker("ana--look.nix-ai.com"))
    owner = bridge.owner_link(WEB, "look", "/a")
    assert r.status == 404 and b"&amp;form=flat" in r.body
    assert r.body == layered(bridge.page("missing", "look", None, "en", owner=owner).body,
                             "ana--look.nix-ai.com", "https", web.panels)


def _row_direct_private(web):
    r = browse(web.port, "ana--look.nix-ai.com", "/a", extra=CF)
    owner = bridge.owner_link(WEB, "look", "/a")
    assert r.status == 404 and r.body == layered(bridge.page("missing", "look", None, "en", owner=owner).body,
                                                 "ana--look.nix-ai.com", "https", web.panels)
    nested = browse(web.port, f"look.{WEB}", "/a", extra=CF)
    assert nested.status == 404 and b"handoff" not in nested.body
    assert nested.body == layered(REFUSED, f"look.{WEB}", "https", web.panels), "the nested host has no link"


def _refusals(values):
    def row(web):
        web.publish("site")
        _start(web, "tally")
        web.publish("tally")
        for extra in values:
            for path in ("/", "/app/tally/"):
                _refused(browse(web.port, ROUTER, path, extra=extra))
        assert not (web.tmp / "tally-seen.log").exists(), "the app is never called"
    return row


def _row_lan_peer(web):
    web.publish("site")
    web.p._peer = lambda writer: "192.168.1.20"
    web.p.lan = True
    _refused(browse(web.port, ROUTER, "/", extra=_marker()))


def _row_upper(web):
    web.publish("site")
    r = browse(web.port, ROUTER, "/", extra=_marker("ANA--SITE.NIX-AI.COM"))
    assert r.status == 200 and r.body == _flat_body(web)


def _row_spoofed_direct(web):
    web.publish("site")
    r = browse(web.port, flat_host("site"), "/", extra=_marker("ana--look.nix-ai.com"))
    assert r.status == 200 and r.body == _flat_body(web, host=flat_host("site"))


def _row_spoofed_path_mode(web):
    _start(web, "eco")
    web.publish("eco")
    r = ask(web.port, WEB, "/app/eco/x", extra=_marker("ana--look.nix-ai.com"))
    assert r.status == 200 and echoed(r)["path"] == "/app/eco/x"


def _row_spoofed_mac(web):
    host = f"site.localhost:{web.port}"
    r = browse(web.port, host, "/", extra="X-Ech0-Router-Hop: 1\r\nX-Ech0-Host: ana--look.nix-ai.com\r\n")
    assert r.status == 200 and r.body == layered((web.root / "site" / "index.html").read_bytes(), host, "http",
                                                 web.panels)


def _row_bad_flat_hosts(web):
    _start(web, "tally")
    web.publish("tally")
    for host in ("ana--look--x.nix-ai.com", "bob--site.nix-ai.com", f"ana--{LONG}b.nix-ai.com"):
        r = browse(web.port, host, "/app/tally/", extra=CF)
        assert r.status == 404 and r.body == layered(bridge.page("missing", None, None, "en").body, host, "https",
                                                     web.panels), host
    assert not (web.tmp / "tally-seen.log").exists(), "never path mode"
    for extra, host in ((CF, "ana--www.nix-ai.com"), (_marker("ana--www.nix-ai.com"), ROUTER)):
        r = browse(web.port, host, "/", extra=extra)
        assert r.status == 404 and r.body == layered(bridge.page("reserved", "www", None, "en").body,
                                                     "ana--www.nix-ai.com", "https", web.panels)


def _row_owner_handoff(web):
    _start(web, "look")
    code = control.HANDOFFS.issue("look", "42", _digest(web.panel.issue("42")))
    extra = _marker("ana--look.nix-ai.com")
    r = ask(web.port, ROUTER, f"/.ech0/handoff?code={code}&path=%2Fx", extra=extra)
    assert r.status == 302 and one(r, "location") == "/x"
    cookie = one(r, "set-cookie").split(";")[0]
    r = ask(web.port, ROUTER, "/x", extra=extra + f"Cookie: {cookie}\r\n")
    assert r.status == 200 and echoed(r)["path"] == "/app/look/x"
    _only_our_viewer(_seen_headers(r), "owner")
    assert ask(web.port, ROUTER, "/x", extra=extra).status == 404, "without the cookie, a visitor"


def _row_the_app_sees_no_router_header(web):
    _start(web, "look")
    web.publish("look")
    r = ask(web.port, ROUTER, "/", extra=_marker("ana--look.nix-ai.com") + "X-ECH0-Viewer: owner\r\n")
    assert r.status == 200
    seen = _seen_headers(r)
    _only_our_viewer(seen, "visitor")
    assert ("X-Forwarded-Host", "ana--look.nix-ai.com") in seen


FLAT_ROWS = {
    "(a) a direct flat Host serves; the nested one is missing": _row_direct,
    "(b) the router's marker serves the flat host": _row_marker,
    "(c) a private artifact through the router: missing, owner link form=flat": _row_private,
    "(c2) a private artifact at a direct flat Host: the same; nested, no link": _row_direct_private,
    "(d) no hop": _refusals([_marker(hops=())]),
    "(e) a hop other than 1": _refusals([_marker(hops=("2",)), _marker(hops=("true",))]),
    "(f) two values or two hops": _refusals([_marker(values=[FLAT, FLAT]), _marker(hops=("1", "1"))]),
    "(g) another user's flat name": _refusals([_marker("bob--site.nix-ai.com")]),
    "(h) a mac-zone value never gets the mac": _refusals([_marker("site.localhost:8767")]),
    "(i) a nested value": _refusals([_marker(f"site.{WEB}")]),
    "(j) the bare account": _refusals([_marker(WEB)]),
    "(j2) a value with a port or over 63": _refusals([_marker(FLAT + ":443"), _marker(f"ana--{LONG}b.nix-ai.com")]),
    "(k) an upper-case value": _row_upper,
    "(l) a LAN peer with the marker": _row_lan_peer,
    "(m) the marker without a value is never path mode": _refusals([CF + "X-Ech0-Router-Hop: 1\r\n"]),
    "(n) a spoofed value on a direct flat Host is ignored": _row_spoofed_direct,
    "(o) a spoofed value in path mode is ignored": _row_spoofed_path_mode,
    "(p) a spoofed value on the Mac is ignored": _row_spoofed_mac,
    "(q) a bad flat Host is missing, never path mode; a reserved one is reserved": _row_bad_flat_hosts,
    "(r) the owner's hand-off on the flat host": _row_owner_handoff,
    "(s) the app sees no router header and one viewer": _row_the_app_sees_no_router_header,
}


@pytest.mark.parametrize("row", list(FLAT_ROWS.values()), ids=list(FLAT_ROWS))
def test_flat_names_and_the_router_trust(web, row):
    row(web)


# #60.1 (S-024-d): without a store (no gestor or no artifacts_root) the bridge
# has no host mode, so a router request has nowhere to go but ECH0's refusal:
# never path mode, even for a public app and a valid marker.
@pytest.mark.parametrize("missing", [("manager", "artifacts_root"), ("manager",), ("artifacts_root",)],
                         ids=["neither", "no gestor", "no artifacts_root"])
def test_without_a_store_a_router_request_is_refused(tmp_path, store, missing):
    _folder_artifact(store, "tally", files={"app.py": TALLY_APP})
    g = apps.AppManager(tmp_path / "home", wait=10, artifacts_root=store, vetted=lambda: True)
    kwargs = {"manager": g, "artifacts_root": store, **{name: None for name in missing}}
    p = proxy_apps.Proxy(g.target, port=0, visible=lambda name: True, web_zone=lambda: WEB, **kwargs)
    port = p.start()
    try:
        _start(SimpleNamespace(g=g, root=store), "tally")
        for path in ("/app/tally/", "/app/tally/x", "/"):
            _refused(ask(port, ROUTER, path, extra=_marker("ana--tally.nix-ai.com")))
        assert not (tmp_path / "tally-seen.log").exists(), "the app is never called"
        # The same public app in path mode, without the marker: it is reached.
        r = ask(port, WEB, "/app/tally/", extra=CF)
        assert r.status == 200 and (tmp_path / "tally-seen.log").read_text() == "/app/tally/\n"
    finally:
        p.stop()
        g.stop_all()


# ── S-024-g: the two-level form is gone ─────────────────────────────────────
# Flat links are the only web form: `<label>.<user>.nix-ai.com` is ECH0's
# missing page with no owner link, whatever it carries; the flat name, the
# Mac, the LAN and path mode on the panel's host are the controls.

NESTED = f"site.{WEB}"


def _nested_missing(web, host=NESTED):
    return layered(REFUSED, host, "https", web.panels)


def _post_report(web, host, cookie):
    body = json.dumps({"v": 1, "view": "abcdefghijklmnopqrstuv", "url": f"https://{host}/", "title": "Site",
                       "visible": True, "focused": True}).encode()
    head = (f"POST /.ech0/vcp/report HTTP/1.1\r\nHost: {host}\r\nOrigin: https://{host}\r\n"
            f"Sec-Fetch-Site: same-origin\r\nContent-Length: {len(body)}\r\n{CF}Cookie: {cookie}\r\n\r\n")
    return int(pedir(web.port, head.encode() + body).split(b" ")[1])


def _gone_with_cf(web):
    web.publish("site")
    r = browse(web.port, NESTED, "/", extra=CF)
    assert r.status == 404 and r.body == _nested_missing(web) and b"handoff" not in r.body


def _gone_without_cf(web):
    web.publish("site")
    r = browse(web.port, NESTED, "/")
    assert r.status == 404 and r.body == _nested_missing(web) and b"handoff" not in r.body


def _gone_normalised(web):
    web.publish("site")
    host = "SITE.ANA.NIX-AI.COM.:443"
    r = browse(web.port, host, "/", extra=CF)
    assert r.status == 404 and r.body == _nested_missing(web, host) and b"handoff" not in r.body


def _gone_path_mode(web):
    _start(web, "tally")
    web.publish("tally")
    r = browse(web.port, NESTED, "/app/tally/", extra=CF)
    assert r.status == 404 and r.body == _nested_missing(web)
    assert not (web.tmp / "tally-seen.log").exists(), "the app is never called"


def _gone_for_the_owner(web):
    _start(web, "look")
    cookie = web.owner_cookie("look")
    r = ask(web.port, f"look.{WEB}", "/", extra=CF + f"Cookie: {cookie}\r\n")
    assert r.status == 404 and b"handoff" not in r.body
    assert ask(web.port, flat_host("look"), "/", extra=CF + f"Cookie: {cookie}\r\n").status == 200


def _gone_handoff(web):
    code = _code()
    r = ask(web.port, NESTED, f"/.ech0/handoff?code={code}", extra=CF)
    assert r.status == 404 and "set-cookie" not in r.headers
    r = ask(web.port, flat_host("site"), f"/.ech0/handoff?code={code}", extra=CF)
    assert r.status == 302 and "set-cookie" in r.headers, "the code was good: only the nested host refused it"


def _gone_report(web):
    cookie = web.owner_cookie("site")
    assert _post_report(web, NESTED, cookie) == 403 and web.presence.views() == []
    assert _post_report(web, flat_host("site"), cookie) == 204 and len(web.presence.views()) == 1


def _gone_router_marker(web):
    web.publish("site")
    _refused(browse(web.port, ROUTER, "/", extra=_marker(NESTED)))


def _control_path_mode(web):
    _start(web, "tally")
    web.publish("tally")
    r = ask(web.port, WEB, "/app/tally/", extra=CF)
    assert r.status == 200 and echoed(r)["path"] == "/app/tally/"


def _control_lan(web):
    web.p.set_lan(True)
    web.p._peer = lambda writer: "192.168.1.20"
    assert ask(web.port, f"site.{LAN}", "/css/a.css").status == 200


def _control_mac(web):
    assert ask(web.port, f"site.localhost:{web.port}", "/css/a.css").status == 200


def _control_flat(web):
    web.publish("site")
    r = browse(web.port, flat_host("site"), "/", extra=CF)
    assert r.status == 200 and r.body == _flat_body(web)


NESTED_GONE_ROWS = {
    "a nested Host through the tunnel": _gone_with_cf,
    "a nested Host without the tunnel's header": _gone_without_cf,
    "a nested Host in upper case, a trailing dot and a port": _gone_normalised,
    "a public app's path on a nested Host": _gone_path_mode,
    "a valid owner cookie on a nested Host": _gone_for_the_owner,
    "a valid hand-off code on a nested Host": _gone_handoff,
    "an owner's report on a nested Host": _gone_report,
    "the router's marker naming a nested Host": _gone_router_marker,
    "control: path mode on the panel's host": _control_path_mode,
    "control: the LAN name": _control_lan,
    "control: the Mac name": _control_mac,
    "control: the flat name": _control_flat,
}


@pytest.mark.parametrize("row", list(NESTED_GONE_ROWS.values()), ids=list(NESTED_GONE_ROWS))
def test_the_two_level_form_is_gone(web, row):
    row(web)


# ── S-024-g: an app without a folder artifact answers its flat name ─────────
# `serve start` with a cwd registers an app whose folder is no artifact (no
# artifact.json): its flat name reaches it on the web and the Mac like a
# folder artifact's; the LAN never shows it (the narrower exposure). Since
# S-033 such an app is a pointer (a folder artifact holding only its
# manifest, its cwd outside), and a pointer keeps that exposure.

APP_ONLY_HOST = "ana--plana.nix-ai.com"
APP_ONLY_INDEX = b"<!doctype html><p>plana, an app with no folder artifact</p>\n"


def _plain_app(web, name="plana", inside=False):
    """A plain folder (index.html, no artifact.json, no .git) served by
    `http.server` as the app `name`, its cwd outside the store (a pointer)
    or in another plain folder of the store (a pointer too)."""
    folder = (web.root / "plain-folders" if inside else web.tmp / "outside") / name
    folder.mkdir(parents=True)
    (folder / "index.html").write_bytes(APP_ONLY_INDEX)
    web.g.start(name, f'"{PY}" -m http.server $PORT --bind 127.0.0.1', str(folder), strip_prefix=True)
    assert sorted(os.listdir(web.root / name)) == [".git", "artifact.json"]
    return folder


def _app_only_page(web, r, host=APP_ONLY_HOST, scheme="https"):
    """The app's index as the bridge serves a proxied page: the ECH0 layer's
    tag appended with the fresh nonce this answer carries (vcp.py)."""
    nonces = re.findall(rb'nonce="([^"]+)"', r.body)
    assert len(nonces) == 1, r.body
    return APP_ONLY_INDEX + vcp.tag(f"{scheme}://{host}/.ech0/vcp.js", web.panels.split(" "),
                                 nonces[0].decode()).encode()


def _app_only_through_the_router(web):
    _plain_app(web)
    web.publish("plana")
    r = browse(web.port, ROUTER, "/", extra=_marker(APP_ONLY_HOST))
    assert r.status == 200 and r.body == _app_only_page(web, r), r.raw[:400]


def _app_only_direct(web):
    _plain_app(web)
    web.publish("plana")
    r = browse(web.port, APP_ONLY_HOST, "/", extra=CF)
    assert r.status == 200 and r.body == _app_only_page(web, r), r.raw[:400]


def _app_only_private(web):
    _plain_app(web)
    r = browse(web.port, APP_ONLY_HOST, "/", extra=CF)
    assert r.status == 404 and r.body == web_missing("plana", panels=web.panels), r.raw[:400]


def _app_only_stopped(web):
    _plain_app(web)
    web.publish("plana")
    web.g.stop("plana")
    r = browse(web.port, APP_ONLY_HOST, "/", extra=CF)
    assert r.status == 503 and r.body == layered(bridge.page("offline", "plana", "plana", "en").body, APP_ONLY_HOST,
                                                 "https", web.panels), r.raw[:400]


def _plain_folder_without_an_app(web):
    (web.root / "plana").mkdir()
    (web.root / "plana" / "index.html").write_bytes(APP_ONLY_INDEX)
    r = browse(web.port, APP_ONLY_HOST, "/", extra=CF)
    assert r.status == 404 and r.body == web_missing("plana", panels=web.panels), r.raw[:400]
    r = browse(web.port, f"plana.localhost:{web.port}", "/")
    assert r.status == 404 and r.body == layered(bridge.page("missing", "plana", None, "en").body,
                                                 f"plana.localhost:{web.port}", panels=web.panels), r.raw[:400]


def _app_only_inside_the_store(web):
    _plain_app(web, inside=True)
    web.publish("plana")
    r = browse(web.port, APP_ONLY_HOST, "/", extra=CF)
    assert r.status == 200 and r.body == _app_only_page(web, r), r.raw[:400]


def _app_only_for_the_owner(web):
    _plain_app(web)
    cookie = web.owner_cookie("plana")
    r = browse(web.port, APP_ONLY_HOST, "/", extra=CF + f"Cookie: {cookie}\r\n")
    assert r.status == 200 and r.body == _app_only_page(web, r), r.raw[:400]
    assert browse(web.port, APP_ONLY_HOST, "/", extra=CF).status == 404, "without the cookie, a visitor"


def _app_only_on_the_mac(web):
    _plain_app(web)
    host = f"plana.localhost:{web.port}"
    r = browse(web.port, host, "/")
    assert r.status == 200 and r.body == _app_only_page(web, r, host, "http"), r.raw[:400]


def _app_only_not_on_the_lan(web):
    _plain_app(web)
    web.publish("plana")
    web.p.set_lan(True)
    web.p._peer = lambda writer: "192.168.1.20"
    host = f"plana.{LAN}:{web.port}"
    r = browse(web.port, host, "/")
    assert r.status == 404 and r.body == layered(bridge.page("missing", "plana", None, "en").body, host,
                                                 panels=web.panels), r.raw[:400]
    assert ask(web.port, f"site.{LAN}:{web.port}", "/css/a.css").status == 200, "the LAN still serves a folder"


def _app_only_path_mode(web):
    _plain_app(web)
    web.publish("plana")
    r = ask(web.port, WEB, "/app/plana/", extra=CF)
    assert r.status == 200 and r.body.startswith(APP_ONLY_INDEX), r.raw[:400]


APP_ONLY_ROWS = {
    "(a) published, through the router": _app_only_through_the_router,
    "(b) published, its flat Host through the tunnel": _app_only_direct,
    "(c) private: missing": _app_only_private,
    "(d) registered but stopped: the offline page titled with its label": _app_only_stopped,
    "(e) a plain folder and no app: missing": _plain_folder_without_an_app,
    "(f) its cwd in a plain folder of the store": _app_only_inside_the_store,
    "(g) the owner through the hand-off while private": _app_only_for_the_owner,
    "the Mac name": _app_only_on_the_mac,
    "(h) the LAN stays missing": _app_only_not_on_the_lan,
    "(i) path mode stays": _app_only_path_mode,
}


@pytest.mark.parametrize("row", list(APP_ONLY_ROWS.values()), ids=list(APP_ONLY_ROWS))
def test_an_app_without_a_folder_artifact_answers_its_flat_name(web, row):
    row(web)
