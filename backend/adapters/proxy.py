"""The proxy of the running apps: `/app/<name>/…` → the app on its port.

It listens on 127.0.0.1:8767. This computer's Canvas uses it and, for the
published apps, the tunnel (tunnel.py sends `/app/…` here).

It is also ECH0's bridge (bridge.py): a request whose Host is
`<artifact>.<zone>` (`localhost`, the LAN name while the LAN is on, the
account's hostname through the tunnel's wildcard route) or the flat
`<user>--<artifact>.<domain>` is routed by that Host instead of by path. A
request whose Host is tunnel.ROUTER_HOST (the router's, through the
tunnel's catch-all) takes its Host from `x-ech0-host` when
`bridge.router_host` trusts it, and is ECH0's 404 page otherwise, never
path mode. Host mode serves a static artifact's files from
its folder, the built-in viewer of a folder artifact with no entry page and no
way to run (`bridge.serve_viewer`, off the loop), proxies a running app exactly as path mode would reach it
(`/app/<name>` + the path, websockets included), and answers ECH0's offline
page when the artifact is off or not answering. An app that is off is
first offered to `wake(label, viewer, tier)` (control._wake, power.py):
when its approved power mode lets that opener start it, the answer is
ECH0's starting page instead, and so is a failed forward to an app the
keeper is still starting (`starting(label)`). Path mode never wakes an
app. Every forward, in both modes, counts its connection open and closed
(`activity(name, +1/-1)`), so an idle app can be stopped. There the
artifact has its own origin, so it gets no sandbox and no
`Access-Control-Allow-Origin: *`, cookies and `Authorization` pass both
ways, and a `Set-Cookie` with a
`Domain` attribute is dropped (it would reach every artifact). It listens on
loopback (127.0.0.1 and, best effort, ::1 on the same port), and on every
interface only while the user turned the LAN on (`set_lan`).

On the web a visitor only reaches a public artifact whose ECH0 review
passes on that very request (`visible`, publishing.py, run in the review
threads, never on the event loop); a static file is read whole and sent
only when its SHA-256 is the one the review saw (`clean_digest`), and then
exactly those bytes (the built-in viewer's page text and raw file too, a
range sliced from them); a proxied app never gets a path with a dot segment
from a visitor. `GET /.ech0/handoff` on the web redeems the owner's
one-time code and sets the host-only owner cookie (owner_handoff.py).

Every head, the request's and the app's answer, goes through one closed
allowlist before anything is routed or forwarded (`_parse_head`): lines end
in CRLF only, names are RFC 9110 tokens, values hold HTAB, visible ASCII,
space or bytes 0x80-0xFF only. A request that breaks it answers 400 and
nothing goes upstream; an app's answer that breaks it is a 502 (the offline
page in host mode). Every forwarded request, in both modes, carries exactly
one `X-ECH0-Viewer: owner|visitor` the proxy sets (any `X-ECH0-*` the
client sent is dropped) and never the owner cookie; an app's `Set-Cookie`
for that cookie is dropped. On an upgrade, nothing more of the client's
reaches the app until it answered 101.

The old control addresses of the retired custom tools are closed in both
modes, for every method and on an upgrade, before any connection to the
app (`bridge.control_route`): a path holding an exec token (`__voice`)
answers 403 to every viewer, the owner included, and one holding a command
token (`__cmd`, `__reply`, `/api/control`) answers 403 to anyone but the
owner.

Every HTML page it answers to a document request, in both modes and every
tier, carries the ECH0 layer (vcp.py), but the 404 page of a router request
it refused (`_refuse_router`, its Host is no page's origin): one script tag appended to the
body, loaded from `/.ech0/vcp.js` on the page's own host (served here in
every tier and both modes). A document request is one whose single
`Sec-Fetch-Dest` is `document`, `iframe` or `frame`
(`vcp.document_request`); no header, no layer. A static page is read whole
for it; an app's page is read whole, before its first byte goes out, when
its framing allows (`vcp.framing`: one Content-Length, `chunked` alone, or
close-delimited; no compression; at most `vcp.INJECT_MAX`, each read
within `vcp.BODY_WAIT`), so a streamed page arrives all at once; it goes
with a new Content-Length, no Transfer-Encoding or Trailer, and its
Content-Security-Policy amended so the script runs (`vcp.amend_csp`); a
document request asks the app for `Accept-Encoding: identity`. A HEAD of
such a page gets GET's head without its Content-Length. Every answer whose
body depends on the destination carries `Vary: Sec-Fetch-Dest`. Any other
page goes byte for byte as before. `POST /.ech0/vcp/report` takes the owner's report of what the
page shows (`Proxy._report`): only from the page's own origin, only the
owner on this Mac or the web (never the LAN), and path mode only on this
Mac. The down channel ("see") passes the same gate (`Proxy._layer_post`):
`POST /.ech0/vcp/next` is the active view's poll, held on the event loop
up to `vcp.NEXT_WAIT_S` (never in a thread), and `POST /.ech0/vcp/result`
its answer to the command it took. A report is stored with its artifact's
label (host mode; none in path mode or for a reserved label).

Presenter mode (vcp.py): `POST /.ech0/vcp/follow` on an artifact's host
(`Proxy._follow`; path mode answers 404) gives every view of the artifact
the owner presents the owner's view of it. It passes only from the page's
own origin, on this Mac or the web (never the LAN), for an artifact label
that is not reserved, with one Content-Length of at most `vcp.NEXT_MAX` and
no Transfer-Encoding, and for anyone but the owner when the artifact is
`visible` (403 otherwise; a body `vcp.parse_follow` refuses is a 400).
It answers `{"present": null}` at once while that artifact is not
presented, else it is held on the loop up to `vcp.FOLLOW_WAIT_S` until the
state changes; past `vcp.FOLLOW_MAX` held follows it answers 503. The gate
(the owner check and `visible`, `Proxy._may_follow`) is checked when a
follow comes in and again right before each answer; a follow whose check
fails by then gets 403. Nothing a follow brings is stored.

It is a byte proxy with the headers rewritten, not a full HTTP server: it
reads the request's head, decides, rewrites, and from there copies bytes both
ways. So a page, a large POST, an event stream or a WebSocket (after the `101`)
all pass the same way, with no new libraries.
The one exception is an HTML page that can carry the ECH0 layer: it is read
whole first (see above).

One request per connection (`Connection: close` on both sides): it keeps
everything simple, and the cost (opening another loopback connection) does not
show.

An agent wrote the app. While it lives at the same address as the panel it is
served ISOLATED, like an artifact: no cookies or `Authorization` towards it, no
`Set-Cookie` back, and `Content-Security-Policy: sandbox`, which takes its
origin away. So its JavaScript cannot use the panel's session.

EXCEPT ON THIS MAC, where the sandbox carries `allow-same-origin`. Without an
origin an app has no IndexedDB or localStorage (they throw SecurityError), and
the apps that use them come up blank: CodeCharta, for one. On loopback the app
lives at 127.0.0.1:8767, another origin than the panel's (8766): it cannot read
the panel's answers, the panel's cookie is HttpOnly, and the panel refuses what
does not arrive with `Sec-Fetch-Site: same-origin`. Through the tunnel it is
different: the app shares hostname and origin with the panel, and there it
still has no origin.

An app reached on a Unix socket (its `target` is a `ServedSocket`) is never
served in path mode, where every app
shares 127.0.0.1:8767 and the local sandbox carries `allow-same-origin`: that
address answers 404. It is served only in host mode, on an origin of its own
(`<name>.localhost:8767`, `<user>--<name>.<domain>`), and each of its answers
but a 101 carries the package CSP too (`package_csp`, package-format.md, «An
artifact package»), which the browser enforces alongside the app's own. Its
granted domains are not in it yet: a package's page loads only from its own
origin. The same holds for a store package of static files and for one shown
through the built-in viewer (`store_package`: any name with an install
record): each of their host-mode answers carries the package CSP (the
viewer's page, its one hashed script too). No store page gets the ECH0 layer
(its inline script would not run under that CSP anyway), and the layer's
routes on a store package's host answer 404: a third-party page never
reports to the agent nor receives its commands.
"""

from __future__ import annotations

import asyncio
import functools
import json
import re
import secrets  # noqa: F401 — tests stub its token_urlsafe through this module
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs

from . import reviewed_bytes as publishing
from ..domain import rules as artifact_rules
from ..features.address import handler as bridge
from ..features.layer import handler as vcp
from ..features.owner_handoff import handler as owner_handoff
from ..features.graphite import handler as graphite
from ..features.panel import helper as panel_helper
from .git import folders as artifact_folders
from . import proxy_http as _proxy_http
from .proxy_http import _parse_head, _open_app, _plain_response  # noqa: F401 — _open_app: tests open an app through here
from .proxy_layer import LayerEndpoints
from .proxy_forward import Forwarding

PORT = artifact_rules.EDGE_PORT
# The 503 body while the account is locked: with billing on it names the
# expired plan, with billing off (launch mode) no plan.
APPS_LOCKED_BODY = "Las apps no están disponibles con el plan vencido."
APPS_PAUSED_BODY = "Las apps no están disponibles ahora para esta cuenta."
APP_ROUTE = re.compile(r"^/app/([a-z0-9][a-z0-9-]{0,39})(/.*)?$")
# Where the owner's one-time hand-off code is redeemed on an artifact's host.
HANDOFF_PATH = "/.ech0/handoff"
# Threads for the ECH0 review a web visitor's request waits on, so a slow
# review never holds the event loop (a request that needs no review never
# waits on one).
REVIEW_WORKERS = 2


# Moved to proxy_http.py; still this door's names.
AUTHORITY = _proxy_http.AUTHORITY
HEAD_MAX = _proxy_http.HEAD_MAX
HEADER_NAME = _proxy_http.HEADER_NAME
HEADER_VALUE = _proxy_http.HEADER_VALUE
NEVER_DOWN = _proxy_http.NEVER_DOWN
NEVER_UP = _proxy_http.NEVER_UP
ORIGIN = _proxy_http.ORIGIN
REQUEST_LINE = _proxy_http.REQUEST_LINE
SCRIPT_HASH = _proxy_http.SCRIPT_HASH
STATUS_LINE = _proxy_http.STATUS_LINE
TCHAR = _proxy_http.TCHAR
UNFRAMED = _proxy_http.UNFRAMED
package_csp = _proxy_http.package_csp
sandbox = _proxy_http.sandbox


class Proxy(LayerEndpoints, Forwarding):
    """`target(name)` → (port, strip_prefix, public) or None (apps.AppManager); `port` is a port, or a
    `ServedSocket` (capabilities/runner/process: its `path` and `peer_ok`) for an app that listens on a Unix socket.
    `allowed()` → False while the plan is blocked.
    `billing()` → True while the control plane bills the account (Account.billing); it picks the locked 503 body.

    Host mode needs `artifacts_root` (the store) and `manager` (its `target`
    and `registered`); `web_zone()` and `lan_zone()` return the account's
    hostname and this Mac's LAN zone, or None; `lan` is the LAN switch.

    The web's gates: `visible(name)` (public and its review passes now),
    `clean_digest(name, rel)` (the SHA-256 of the bytes the review saw),
    `owner(label, headers)` (a valid artifact session) and `redeem(code,
    label)` (the owner cookie's token for a good hand-off code, or None).
    Their defaults show nothing to anyone on the web. `visible` and the
    static file check run in `reviews` (REVIEW_WORKERS threads), never on
    the event loop.

    The ECH0 layer (vcp.py): `presence` (a vcp.Presence) keeps the owner's
    reports, and none are taken without it; `panel_origins()` lists the
    panel's origins a framed page's layer relays to.

    The power modes (power.py): `wake(label, viewer, tier)` starts an app
    that is off when its mode lets that opener (True: it is starting),
    `activity(name, delta)` hears every forward open and close, and
    `starting(name)` says "starting" while the keeper's start does not
    answer yet. Their defaults start nothing."""

    def __init__(self, target, allowed=lambda: True, port: int = PORT, warn=lambda m: None,
                 artifacts_root=None, manager=None, web_zone=lambda: None, lan_zone=lambda: None,
                 lan: bool = False, visible=lambda name: False, clean_digest=lambda name, rel: None,
                 owner=lambda label, headers: False, redeem=lambda code, label: None,
                 presence: vcp.Presence | None = None, panel_origins=list,
                 wake=lambda label, viewer, tier: False, activity=lambda name, delta: None,
                 starting=lambda name: None, billing=lambda: False,
                 store_package=lambda name: False, panel_hosts=lambda name: None) -> None:
        self.target = target
        # An artifact with panel permissions (2.6.0): None when nothing applies to it, else the internet names it may
        # reach. Blocking: asked off the loop, as `store_package`.
        self.panel_hosts = panel_hosts
        # Whether `name` has a store install record (blocking: asked off the loop).
        self.store_package = store_package
        self.billing = billing
        self.wake = wake
        self.activity = activity
        self.starting = starting
        # The owner's live views (vcp.py), and the panel's origins a framed
        # page's layer may relay to.
        self.presence = presence
        self.panel_origins = panel_origins
        # (app, reason) pairs already told: a page that cannot carry the
        # layer is told once per app and reason.
        self._layer_skips: set[tuple[str, str]] = set()
        self._panel_error: str | None = None
        # The follows held now (presenter mode), at most vcp.FOLLOW_MAX.
        self._follows = 0
        self.visible = visible
        self.clean_digest = clean_digest
        self.reviews = ThreadPoolExecutor(max_workers=REVIEW_WORKERS, thread_name_prefix="ech0-review")
        # `store_package` runs here, not in `reviews`: a slow review never holds the Mac's own pages.
        self.lookups = ThreadPoolExecutor(max_workers=4, thread_name_prefix="ech0-store")
        self.owner = owner
        self.redeem = redeem
        self.allowed = allowed
        self.port = port
        # Whom to tell that the port is taken (the panel's journal).
        self.warn = warn
        self.artifacts_root = artifacts_root
        self.manager = manager
        self.web_zone = web_zone
        self.lan_zone = lan_zone
        self.lan = bool(lan)
        self._ready = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._servers: list = []
        # The last error each zone read gave, so each is told once.
        self._zone_errors: dict[str, str] = {}

    # ── start in a thread ────────────────────────────────────────────────────
    RETRY_S = 5.0

    def start(self, wait: float = 3.0) -> int:
        threading.Thread(target=self._run, daemon=True, name="proxy-apps").start()
        self._ready.wait(wait)
        return self.port

    def bind_hosts(self) -> tuple[str, str]:
        """Where it listens: loopback, or every interface while the LAN is on.
        The second address is best effort."""
        return ("0.0.0.0", "::") if self.lan else ("127.0.0.1", "::1")

    async def _listen(self, host: str, port: int):
        return await asyncio.start_server(self._serve_connection, host, port, limit=HEAD_MAX)

    async def _open(self, port: int) -> list:
        """Listen on both bind hosts on `port`. The second one is best
        effort: without it the first still serves, and `warn` says so."""
        first, second = self.bind_hosts()
        servers = [await self._listen(first, port)]
        port = servers[0].sockets[0].getsockname()[1]
        try:
            servers.append(await self._listen(second, port))
        except OSError as err:
            self.warn(f"the bridge could not listen on {second} port {port}: {err}; {first} only")
        return servers

    def _run(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        # A port taken for a moment (another process half closed, an old copy
        # of the panel) cannot leave the apps without a proxy until the next
        # start: it is retried, and said once.
        warned = False
        while not self._servers:
            try:
                self._servers = self._loop.run_until_complete(self._open(self.port))
            except OSError as err:
                if not warned:
                    warned = True
                    self.warn(f"el proxy de las apps no pudo abrir el puerto {self.port}: {err}; reintentando")
                time.sleep(self.RETRY_S)
        self.port = self._servers[0].sockets[0].getsockname()[1]
        self._ready.set()
        if warned:
            self.warn(f"proxy de las apps en el puerto {self.port}")
        self._loop.run_forever()

    def set_lan(self, on: bool, wait: float = 10.0) -> None:
        """Turn the LAN on or off: close the listeners and open them again on
        the same port, on every interface or on loopback only. If the wide
        bind fails, it falls back to loopback with the LAN off."""
        self.lan = bool(on)
        if self._loop is None or not self._ready.is_set():
            return
        asyncio.run_coroutine_threadsafe(self._reopen(), self._loop).result(wait)

    async def _reopen(self) -> None:
        for server in self._servers:
            server.close()
        self._servers = []
        try:
            self._servers = await self._open(self.port)
        except OSError as err:
            self.warn(f"the bridge could not open the LAN on port {self.port}: {err}; loopback only")
            self.lan = False
            self._servers = await self._open(self.port)

    def stop(self) -> None:
        """Close the listeners (the port is free again when this returns) and end the loop."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return

        def close() -> None:
            for server in self._servers:
                server.close()
            self._servers = []
            loop.stop()

        done = threading.Event()
        try:
            loop.call_soon_threadsafe(lambda: (close(), done.set()))
        except RuntimeError:  # the loop is already closed
            return
        done.wait(5.0)

    # ── a request ─────────────────────────────────────────────────────────
    def _peer(self, writer) -> str | None:
        """The IP the connection comes from."""
        info = writer.get_extra_info("peername")
        return info[0] if info else None

    def _is_local(self, host: str, pairs, peer=None) -> bool:
        # cloudflared adds Cf-Connecting-Ip: with it the request comes from
        # outside, whatever the Host says. Without it, only the three loopback
        # aliases, and only from a loopback peer (a LAN peer can send any Host).
        if any(n.lower() == "cf-connecting-ip" for n, _ in pairs):
            return False
        if not bridge.is_loopback(peer):
            return False
        return host in {f"127.0.0.1:{self.port}", f"localhost:{self.port}", f"[::1]:{self.port}"}

    def _zones(self) -> dict[str, str]:
        """{zone: kind} for bridge.parse_host. The web zone is the account's
        hostname; the LAN zone exists only while the LAN is on. No zone
        (None) is left out. A zone that cannot be read is left out too,
        never a dropped connection, and `warn` says so once per distinct
        error (it runs on every request) until a read works again."""
        zones = {bridge.MAC_ZONE: "mac"}
        for kind, read, on in (("web", self.web_zone, True), ("lan", self.lan_zone, self.lan)):
            if not on:
                continue
            try:
                value = read()
                zone = None if value is None else value.lower()
            except (OSError, ValueError, AttributeError, TypeError) as err:  # a broken account: the Mac still serves
                if self._zone_errors.get(kind) != str(err):
                    self._zone_errors[kind] = str(err)
                    self.warn(f"the bridge has no {kind} zone: {err}")
                continue
            self._zone_errors.pop(kind, None)
            if zone is not None:
                zones[zone] = kind
        return zones

    async def _serve_connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await self._serve_one(reader, writer)
        except Exception:  # boundary: process — the peer's connection; a broken one never brings the proxy down
            pass
        finally:
            try:
                writer.close()
            except OSError:
                pass

    async def _serve_one(self, reader, writer) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
        except asyncio.LimitOverrunError:
            writer.write(_plain_response("431 Request Header Fields Too Large", "Cabeceras demasiado grandes."))
            await writer.drain()
            return
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError):
            return
        try:
            first_line, pairs = _parse_head(head[:-4])
            method, request_target, version = first_line.split(" ")
        except ValueError:
            writer.write(_plain_response("400 Bad Request", "Petición mal formada."))
            await writer.drain()
            return
        hosts = [v for n, v in pairs if n.lower() == "host"]
        host = hosts[0] if len(hosts) == 1 else ""
        peer = self._peer(writer)
        # The zones are read once per request (#60.2): a sign-out between two
        # reads could otherwise send a routed flat host to path mode.
        zones = self._zones() if self.manager is not None and self.artifacts_root is not None else None
        if bridge.is_router_host(host):
            # The router's request (tunnel.ROUTER_HOST): its flat host is
            # the Host from here on, or ECH0's 404 page. Never path mode.
            routed = None
            if self.manager is not None and self.artifacts_root is not None:
                routed = bridge.router_host(host, pairs, peer, zones)
            if routed is None:
                await self._refuse_router(writer, method, pairs)
                return
            host = routed
        local = self._is_local(host, pairs, peer)
        path, _, query = request_target.partition("?")
        query = "?" + query if query else ""

        if not self.allowed():
            body = APPS_LOCKED_BODY if self.billing() else APPS_PAUSED_BODY
            writer.write(_plain_response("503 Service Unavailable", body))
            await writer.drain()
            return
        if path == vcp.SCRIPT_PATH:
            await self._script(writer, method)
            return
        if path == panel_helper.SCRIPT_PATH:
            await self._panel_script(writer, method)
            return
        if path.startswith(graphite.PREFIX):
            await self._graphite(writer, method, path, pairs, host, zones)
            return
        if self.manager is not None and self.artifacts_root is not None:
            zone_hit = bridge.parse_host(host, zones)
            if zone_hit is not None:
                await self._by_host(reader, writer, method, path, query, version, pairs, host, peer, zone_hit,
                                    zones)
                return
        if path in LAYER_ROUTES:
            # Path mode reports and polls only on this Mac, where the viewer
            # is the owner.
            await LAYER_ROUTES[path](self, reader, writer, method, pairs, host, "mac" if local else None,
                                     "owner" if local else "visitor", None)
            return
        m = APP_ROUTE.match(path)
        if not m:
            writer.write(_plain_response("404 Not Found", "No existe esa app."))
            await writer.drain()
            return
        name, rest = m.group(1), m.group(2)
        if rest is None:
            writer.write(_plain_response("301 Moved Permanently", "", f"Location: /app/{name}/{query}\r\n"))
            await writer.drain()
            return
        target = self.target(name)
        # The web (anyone but this Mac) gets only a public app whose review
        # passes now (off the loop), and never a dot segment (`.git`, `.env`).
        if target is None or (not local and (bridge.has_dot_segment(rest)
                                              or not await self._off_loop(self.visible, name))):
            writer.write(_plain_response("404 Not Found", "No existe esa app."))
            await writer.drain()
            return
        port, drop, _ = target
        if not isinstance(port, int):
            # A store package's app: only in host mode, on its own origin (module docstring).
            writer.write(_plain_response("404 Not Found", "No existe esa app."))
            await writer.drain()
            return
        proto = "http" if local else "https"
        await self._forward(reader, writer, method, rest if drop else path, query, version, pairs,
                          host, port, name, proto=proto, local=local,
                          viewer="owner" if local else "visitor", layer=self._layer(proto, host),
                          document=vcp.document_request(pairs))

    async def _by_host(self, reader, writer, method, path, query, version, headers, host, peer, zone_hit,
                       zones) -> None:
        """Host mode (bridge.py): the artifact named by the Host's label;
        `zones` is the request's one read of `_zones`."""
        label, kind = zone_hit
        lang = bridge.language(headers)
        who = bridge.tier(peer, headers, kind)
        proto = "https" if who == "web" else "http"
        # A store package's host (module docstring): the package CSP on its pages, no layer, no layer routes.
        package = label is not None and bool(
            await asyncio.get_running_loop().run_in_executor(self.lookups, self.store_package, label))
        # An artifact with panel permissions (2.6.0) is served as a package is: the package CSP, with the internet
        # names it may reach in its connect-src, no layer, no layer routes.
        hosts = None if package or label is None else \
            await asyncio.get_running_loop().run_in_executor(self.lookups, self._panel_hosts, label)
        granted = hosts is not None
        package = package or granted
        hosts = tuple(hosts or ())
        if path in LAYER_ROUTES or path == vcp.FOLLOW_PATH:
            if package:
                writer.write(_plain_response("404 Not Found", "No existe esa app."))
                await writer.drain()
                return
            owner_ok = await self._owner_off_loop(who, label, headers)
            viewer = "visitor" if who is None else bridge.viewer_of(who, lambda: owner_ok)
            route = LAYER_ROUTES.get(path, Proxy._follow)
            await route(self, reader, writer, method, headers, host, who, viewer, label)
            return
        layer = None if package else self._layer(proto, host)
        document = vcp.document_request(headers)

        async def reply(answer: bridge.Reply, script_hashes=()) -> None:
            # Every answer on a store package's host carries the package CSP (`script_hashes`: the viewer's script).
            if package:
                csp = ("Content-Security-Policy", package_csp(self._panels(), script_hashes, hosts))
                answer = answer._replace(headers=[*answer.headers, csp])
            await self._reply(writer, answer, layer, label, document=document, method=method)

        web_host = self._web_host(zones) if who == "web" else None
        missing = bridge.page("missing", label, None, lang,
                              owner=bridge.owner_link(web_host, label, path) if web_host and label else None)
        if who is None or label is None:
            await reply(missing)
            return
        if path == HANDOFF_PATH:
            await self._handoff(writer, method, query, label, who, missing, reply)
            return
        owner_ok = await self._owner_off_loop(who, label, headers)
        viewer = bridge.viewer_of(who, lambda: owner_ok)
        # `resolve` asks `visible` only where it must (a web visitor, an
        # artifact that exists); the review itself runs off the loop.
        asked = []
        what = bridge.resolve(label, who, self.artifacts_root, self.manager, viewer,
                              lambda name: asked.append(name) or True)
        if asked and not await self._off_loop(self.visible, label):
            what = {"kind": "missing"}
        if what["kind"] == "missing":
            await reply(missing)
            return
        if what["kind"] == "reserved":
            await reply(bridge.page("reserved", label, None, lang))
            return
        if what["kind"] == "offline":
            # Its power mode may start it for this opener (power.py), off the loop.
            if await self._off_loop(self.wake, label, viewer, who):
                await reply(bridge.page("starting", label, what["title"], lang))
                return
            await reply(bridge.page("offline", label, what["title"], lang))
            return
        web_visitor = who == "web" and viewer != "owner"
        if what["kind"] == "viewer":
            # The built-in viewer reads its main file, off the loop. A web
            # visitor gets only the bytes the review saw clean (the page's
            # text and the raw file, a range sliced from them).
            reviewed = functools.partial(self._reviewed_body, label, what["folder"]) if web_visitor else None
            answer = await self._off_loop(bridge.serve_viewer, what, method, path, headers, reviewed)
            if answer is None:
                await reply(missing)
                return
            await reply(answer, SCRIPT_HASH.findall(bridge.VIEWER_CSP))
            return
        if what["kind"] == "static":
            if not web_visitor:
                await reply(bridge.serve_static(what["folder"], what["entry"], method, path))
                return
            # A web visitor gets exactly the bytes the review saw clean: read
            # whole, hashed, and those very bytes sent (HEAD: their length).
            page = bridge.serve_static(what["folder"], what["entry"], "GET" if method == "HEAD" else method, path)
            if page.file is not None:
                body = await self._off_loop(self._reviewed_body, label, what["folder"], page.file)
                if body is None:
                    await reply(missing)
                    return
                reviewed = [(n, str(len(body)) if n == "Content-Length" else v) for n, v in page.headers]
                page = bridge.Reply(page.status, reviewed, body if method == "GET" else b"")
            await reply(page)
            return
        if web_visitor and bridge.has_dot_segment(path):
            await reply(missing)
            return
        # A running app sees exactly what path mode would send it:
        # `/app/<name>` + the path (a page that builds its links from
        # BASE_PATH keeps working), or the bare path with strip_prefix.
        prefix = f"/app/{label}"
        inner = path[len(prefix):] if path == prefix or path.startswith(prefix + "/") else path
        inner = inner or "/"
        title = self._title(label)
        offline = self._with_layer(bridge.page("offline", label, title, lang), layer, label,
                                   document=document, method=method)
        starting = self._with_layer(bridge.page("starting", label, title, lang), layer, label,
                                    document=document, method=method)
        await self._forward(reader, writer, method, inner if what["strip"] else prefix + inner, query,
                          version, headers, host, what["port"], label,
                          proto=proto, offline=offline, viewer=viewer, layer=layer, document=document,
                          starting=starting, csp_hosts=hosts if granted else None)

    async def _refuse_router(self, writer, method, headers) -> None:
        """ECH0's missing page for a router request `bridge.router_host`
        refused. It carries no layer (None): ROUTER_HOST is no page's origin,
        and the flat host the request named was not trusted."""
        async def reply(answer: bridge.Reply) -> None:
            await self._reply(writer, answer, None, None, document=vcp.document_request(headers), method=method)

        await reply(bridge.page("missing", None, None, bridge.language(headers)))

    def _web_host(self, zones: dict[str, str]) -> str | None:
        """The panel's host on the web (the account's hostname) in the
        request's `zones`, for the owner link; None when there is no web
        zone."""
        for zone, kind in zones.items():
            if kind == "web":
                return zone
        return None

    async def _owner_off_loop(self, who, label, headers) -> bool:
        """Whether a web request carries a live owner session for `label`: Entrada's answer (`owner_session.check`,
        up to its timeout) asked in the lookup threads, so a slow door never stalls the loop. Only the web asks: this
        computer is the owner and the LAN a visitor without asking."""
        if who != "web" or label is None:
            return False
        return bool(await asyncio.get_running_loop().run_in_executor(self.lookups, self.owner, label, headers))

    async def _off_loop(self, fn, *args):
        """`fn(*args)` in the review threads, so the loop never waits on it."""
        return await asyncio.get_running_loop().run_in_executor(self.reviews, fn, *args)

    def _reviewed_body(self, label: str, folder, file) -> bytes | None:
        """The bytes of `file` a web visitor may get: read whole (no symlink,
        at most the review's byte cap) and equal, by SHA-256, to what the
        last clean review of `label` read. On a mismatch the review runs
        once more and the file is read again; a second mismatch, or a file
        that cannot be read, is None (missing)."""
        rel = file.relative_to(folder).as_posix()
        for attempt in range(2):
            data = publishing.read_reviewed(file)
            if data is None:
                return None
            if publishing.digest(data) == self.clean_digest(label, rel):
                return data
            if attempt == 0 and not self.visible(label):
                return None
        return None

    async def _handoff(self, writer, method, query, label, who, missing, reply) -> None:
        """`GET /.ech0/handoff?code=…&path=…` on the web: redeem the code once,
        set the owner cookie on this host only, go to the path. Anything else
        (another tier or method, two codes, a bad code) is the missing page,
        with the layer for a document request, and no cookie."""
        params = parse_qs(query[1:], keep_blank_values=True)
        codes = params.get("code", [])
        token = None
        if who == "web" and method == "GET" and len(codes) == 1:
            token = await asyncio.get_running_loop().run_in_executor(self.lookups, self.redeem, codes[0], label)
        if token is None:
            await reply(missing)
            return
        paths = params.get("path", [])
        target = owner_handoff.safe_path(paths[0] if len(paths) == 1 else "/")
        await self._reply(writer, bridge.Reply("302 Found", [
            ("Location", target),
            ("Set-Cookie", owner_handoff.cookie_header(token)),
            ("Cache-Control", "no-store"),
            ("Referrer-Policy", "no-referrer"),
            ("Content-Length", "0"),
        ]))

    async def _panel_script(self, writer, method: str) -> None:
        """The panel's helper (2.6.0, features/panel/helper.py), in every tier and both modes, as the layer's script."""
        if method not in ("GET", "HEAD"):
            writer.write(_plain_response("405 Method Not Allowed", "Only GET and HEAD.", "Allow: GET, HEAD\r\n"))
            await writer.drain()
            return
        body = panel_helper.script()
        await self._reply(writer, bridge.Reply("200 OK", panel_helper.script_headers(len(body)),
                                               body if method == "GET" else b""))

    async def _graphite(self, writer, method: str, path: str, headers, host: str, zones) -> None:
        """ECH0's Graphite (2.12.0, features/graphite): in every tier and both modes, as the panel's helper. On an
        artifact's own address its artifact.json says which release answers (read off the loop)."""
        hit = bridge.parse_host(host, zones) if zones is not None else None
        label = hit[0] if hit else None
        etag = next((v for n, v in headers if n.lower() == "if-none-match"), None)
        served = await self._off_loop(graphite.answer, path, method, etag, self.artifacts_root, label)
        status = {200: "200 OK", 304: "304 Not Modified", 404: "404 Not Found",
                  405: "405 Method Not Allowed"}.get(served.status, f"{served.status} Error")
        await self._reply(writer, bridge.Reply(status, served.headers, served.body))

    def _panel_hosts(self, label: str) -> tuple | None:
        """`panel_hosts(label)`, in the lookup threads. A lookup that breaks serves the page as one with permissions and
        no internet name (the stricter answer), and says why."""
        try:
            return self.panel_hosts(label)
        except Exception as err:  # noqa: BLE001 - a broken lookup never opens a page wider
            self.warn(f"the panel permissions of {label} could not be read: {err}")
            return ()

    def _title(self, label: str) -> str:
        manifest, _error = artifact_folders.read_manifest(self.artifacts_root / label)
        return manifest["title"] if manifest else label


    async def _json(self, writer, data) -> None:
        """A JSON answer of the layer's down channel, never cached."""
        body = json.dumps(data).encode()
        await self._reply(writer, bridge.Reply("200 OK", [
            ("Content-Type", "application/json"), ("Cache-Control", "no-store"), ("Content-Length", str(len(body))),
        ], body))


# The layer's posts, in both modes (`_serve_one`, `_by_host`). The follow
# (`Proxy._follow`) is host mode only.
LAYER_ROUTES = {vcp.REPORT_PATH: Proxy._report, vcp.NEXT_PATH: Proxy._next, vcp.RESULT_PATH: Proxy._result}


