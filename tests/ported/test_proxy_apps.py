"""El proxy de las apps: ruta, aislamiento, público/privado y WebSocket.

Public or private is the web gate `visible` (visibility.json in the app).
"""

import json
import socket
import sys
import textwrap
import time

import pytest

from backend.adapters.runner import runs as apps
from backend.adapters import proxy as proxy_apps

PY = sys.executable

# Una app que enseña lo que le llega y trata de poner una cookie.
ECO = textwrap.dedent('''
    import os, json
    from http.server import BaseHTTPRequestHandler, HTTPServer
    class H(BaseHTTPRequestHandler):
        def _r(self):
            n = int(self.headers.get("Content-Length") or 0)
            cuerpo = self.rfile.read(n).decode() if n else ""
            datos = json.dumps({"path": self.path, "headers": dict(self.headers), "body": cuerpo}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Set-Cookie", "sesion=robada")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Length", str(len(datos)))
            self.end_headers()
            self.wfile.write(datos)
        do_GET = do_POST = _r
        def log_message(self, *a): pass
    HTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
''')

# Un WebSocket de juguete: contesta 101 y devuelve lo que recibe.
WS = textwrap.dedent('''
    import os, socket
    s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", int(os.environ["PORT"]))); s.listen()
    while True:
        c, _ = s.accept()
        datos = b""
        while b"\\r\\n\\r\\n" not in datos:
            b = c.recv(4096)
            if not b: break
            datos += b
        if not datos:
            c.close(); continue  # la sonda del gestor: abre y cierra
        c.sendall(b"HTTP/1.1 101 Switching Protocols\\r\\nUpgrade: websocket\\r\\nConnection: Upgrade\\r\\n\\r\\n")
        while True:
            b = c.recv(4096)
            if not b: break
            c.sendall(b)
        c.close()
''')


@pytest.fixture
def entorno(tmp_path):
    (tmp_path / "eco.py").write_text(ECO)
    (tmp_path / "ws.py").write_text(WS)
    g = apps.AppManager(tmp_path / "home", wait=10, vetted=lambda: True)
    # The public ones: the web gate (publishing.Visibility.check in the app).
    estado = {"permitido": True, "public": set()}
    p = proxy_apps.Proxy(g.target, allowed=lambda: estado["permitido"], port=0,
                         visible=lambda name: name in estado["public"])
    puerto = p.start()
    yield g, puerto, tmp_path, estado
    p.stop()
    g.stop_all()


def pedir(puerto, crudo: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", puerto), timeout=10) as s:
        s.sendall(crudo)
        datos = b""
        while True:
            b = s.recv(65536)
            if not b:
                break
            datos += b
    return datos


def get(puerto, ruta, host=None, extra=""):
    host = host or f"127.0.0.1:{puerto}"
    return pedir(puerto, f"GET {ruta} HTTP/1.1\r\nHost: {host}\r\nCookie: cv_session=secreto\r\n"
                         f"Authorization: Bearer x\r\n{extra}\r\n".encode())


def test_pasa_a_la_app_aislada(entorno):
    g, puerto, tmp, _ = entorno
    g.start("eco", f'"{PY}" eco.py', str(tmp))
    r = get(puerto, "/app/eco/hola?x=1")
    cabeza, _, cuerpo = r.partition(b"\r\n\r\n")
    assert cabeza.startswith(b"HTTP/1.0 200") or cabeza.startswith(b"HTTP/1.1 200")
    import json
    datos = json.loads(cuerpo)
    # La ruta llega con el prefijo (la app se configuró con BASE_PATH).
    assert datos["path"] == "/app/eco/hola?x=1"
    enviados = {k.lower(): v for k, v in datos["headers"].items()}
    assert "cookie" not in enviados and "authorization" not in enviados
    assert enviados["host"].startswith("127.0.0.1:")
    assert enviados["x-forwarded-prefix"] == "/app/eco"
    baja = cabeza.decode().lower()
    assert "set-cookie" not in baja and "x-frame-options" not in baja
    assert "content-security-policy: sandbox" in baja
    assert "connection: close" in baja


def test_quitar_el_prefijo(entorno):
    g, puerto, tmp, _ = entorno
    g.start("eco", f'"{PY}" eco.py', str(tmp), strip_prefix=True)
    import json
    assert json.loads(get(puerto, "/app/eco/a/b").partition(b"\r\n\r\n")[2])["path"] == "/a/b"


def test_post_con_cuerpo(entorno):
    g, puerto, tmp, _ = entorno
    g.start("eco", f'"{PY}" eco.py', str(tmp))
    cuerpo = b'{"a": 1}'
    r = pedir(puerto, f"POST /app/eco/api HTTP/1.1\r\nHost: 127.0.0.1:{puerto}\r\n"
                      f"Content-Length: {len(cuerpo)}\r\n\r\n".encode() + cuerpo)
    import json
    assert json.loads(r.partition(b"\r\n\r\n")[2])["body"] == '{"a": 1}'


def test_barra_final_y_desconocidas(entorno):
    g, puerto, tmp, _ = entorno
    assert get(puerto, "/app/nada/").startswith(b"HTTP/1.1 404")
    assert get(puerto, "/otra").startswith(b"HTTP/1.1 404")
    g.start("eco", f'"{PY}" eco.py', str(tmp))
    r = get(puerto, "/app/eco?q=1")
    assert r.startswith(b"HTTP/1.1 301") and b"Location: /app/eco/?q=1" in r


def test_desde_fuera_solo_las_publicadas(entorno):
    g, puerto, tmp, _ = entorno
    g.start("eco", f'"{PY}" eco.py', str(tmp))
    fuera = "Cf-Connecting-Ip: 1.2.3.4\r\n"
    assert get(puerto, "/app/eco/", host="hector.nix-ai.com", extra=fuera).startswith(b"HTTP/1.1 404")
    # Un Host de loopback con la marca del túnel sigue siendo de fuera.
    assert get(puerto, "/app/eco/", extra=fuera).startswith(b"HTTP/1.1 404")
    entorno[3]["public"].add("eco")
    r = get(puerto, "/app/eco/", host="hector.nix-ai.com", extra=fuera)
    assert b" 200 " in r.split(b"\r\n")[0] + b" "


def csp(respuesta: bytes) -> str:
    for linea in respuesta.partition(b"\r\n\r\n")[0].decode().split("\r\n"):
        if linea.lower().startswith("content-security-policy:"):
            return linea.split(":", 1)[1].strip()
    return ""


def test_en_esta_mac_la_app_tiene_origen_para_indexeddb(entorno):
    """CodeCharta salía en blanco: sin allow-same-origin no hay IndexedDB ni
    localStorage. En loopback la app es otro origen que el panel (8767)."""
    g, puerto, tmp, _ = entorno
    g.start("eco", f'"{PY}" eco.py', str(tmp))

    politica = csp(get(puerto, "/app/eco/"))

    assert politica.startswith("sandbox ")
    assert "allow-same-origin" in politica.split()
    assert "allow-scripts" in politica.split()


def test_por_el_tunel_la_app_sigue_sin_origen(entorno):
    """Por el túnel la app comparte hostname con el panel: con su origen podría
    llamar al panel con la cookie de quien mira."""
    g, puerto, tmp, _ = entorno
    g.start("eco", f'"{PY}" eco.py', str(tmp))
    entorno[3]["public"].add("eco")

    politica = csp(get(puerto, "/app/eco/", host="hector.nix-ai.com", extra="Cf-Connecting-Ip: 1.2.3.4\r\n"))

    assert politica.startswith("sandbox ")
    assert "allow-same-origin" not in politica.split()


def test_plan_bloqueado(entorno):
    g, puerto, tmp, estado = entorno
    g.start("eco", f'"{PY}" eco.py', str(tmp))
    estado["permitido"] = False
    assert get(puerto, "/app/eco/").startswith(b"HTTP/1.1 503")


def test_app_parada_es_404(entorno):
    g, puerto, tmp, _ = entorno
    g.start("eco", f'"{PY}" eco.py', str(tmp))
    g.stop("eco")
    assert get(puerto, "/app/eco/").startswith(b"HTTP/1.1 404")


def test_websocket(entorno):
    g, puerto, tmp, _ = entorno
    # `ws` is a reserved label: an app is a folder artifact now (S-033)
    g.start("wsapp", f'"{PY}" ws.py', str(tmp))
    with socket.create_connection(("127.0.0.1", puerto), timeout=10) as s:
        s.sendall(f"GET /app/wsapp/socket HTTP/1.1\r\nHost: 127.0.0.1:{puerto}\r\n"
                  "Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: x\r\n\r\n".encode())
        cabeza = b""
        while b"\r\n\r\n" not in cabeza:
            cabeza += s.recv(4096)
        assert cabeza.startswith(b"HTTP/1.1 101")
        resto = cabeza.partition(b"\r\n\r\n")[2]
        s.sendall(b"ping-1")
        eco = resto
        limite = time.time() + 5
        while b"ping-1" not in eco and time.time() < limite:
            eco += s.recv(4096)
        assert b"ping-1" in eco


# ── S-021-c: a LAN peer can send any Host ───────────────────────────────────


@pytest.mark.parametrize("host, headers, peer, local", [
    ("127.0.0.1:{p}", [], "127.0.0.1", True),
    ("localhost:{p}", [], "::1", True),
    ("[::1]:{p}", [], "::ffff:127.0.0.1", True),
    ("127.0.0.1:{p}", [], "192.168.1.20", False),
    ("localhost:{p}", [], "10.0.0.5", False),
    ("127.0.0.1:{p}", [], None, False),
    ("127.0.0.1:{p}", [("Cf-Connecting-Ip", "1.2.3.4")], "127.0.0.1", False),
    ("hector.nix-ai.com", [], "127.0.0.1", False),
    ("127.0.0.1:1", [], "127.0.0.1", False),
])
def test_es_local_needs_a_loopback_peer(host, headers, peer, local):
    p = proxy_apps.Proxy(lambda n: None, port=8767)
    assert p._is_local(host.format(p=8767), headers, peer) is local


def test_a_lan_peer_gets_no_private_app_in_path_mode(entorno, tmp_path):
    g, _, tmp, _ = entorno
    g.start("eco", f'"{PY}" eco.py', str(tmp))
    public = set()
    p = proxy_apps.Proxy(g.target, port=0, visible=lambda name: name in public)
    port = p.start()
    p._peer = lambda writer: "192.168.1.20"
    try:
        r = get(port, "/app/eco/", host=f"127.0.0.1:{port}")
        assert r.startswith(b"HTTP/1.1 404")
        public.add("eco")
        # A public app is served, without its origin (the sandbox of the web).
        r = get(port, "/app/eco/", host=f"127.0.0.1:{port}")
        assert b" 200 " in r.split(b"\r\n")[0] + b" "
        assert "allow-same-origin" not in csp(r).split()
    finally:
        p.stop()


# ── S2/viewer-header-smuggling: the head allowlist, byte by byte (T6) ───────

# RFC 9110 tchar: the only bytes a header name (or a method) may hold.
TCHAR = set(b"!#$%&'*+-.^_`|~0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
# A value refuses every control byte but HTAB: 0x00-0x08, 0x0A-0x1F, 0x7F.
VALUE_REFUSED = set(range(0x09)) | set(range(0x0A, 0x20)) | {0x7F}
# A value keeps HTAB, 0x20-0x7E and obs-text 0x80-0xFF (0x85 included).
VALUE_FORWARDED = {0x09} | set(range(0x20, 0x7F)) | set(range(0x80, 0x100))


def _through_the_head(port, header: bytes, target: bytes = b"/app/eco/", line_end: bytes = b" HTTP/1.1"):
    """(status, the headers the app saw or None) of one request."""
    raw = pedir(port, b"GET " + target + line_end + b"\r\nHost: 127.0.0.1:%d\r\n" % port + header + b"\r\n\r\n")
    head, _, body = raw.partition(b"\r\n\r\n")
    status = int(head.split(b" ")[1])
    return status, (json.loads(body)["headers"] if status == 200 else None)


def test_the_head_allowlist_byte_by_byte(entorno):
    g, puerto, tmp, _ = entorno
    g.start("eco", f'"{PY}" eco.py', str(tmp))
    assert VALUE_REFUSED | VALUE_FORWARDED == set(range(256)) and not VALUE_REFUSED & VALUE_FORWARDED
    wrong = []
    for byte in range(256):
        # In a value.
        status, seen = _through_the_head(puerto, b"X-T: a" + bytes([byte]) + b"b")
        if byte in VALUE_REFUSED:
            if status != 400:
                wrong.append(("value", hex(byte), status))
        elif status != 200 or seen.get("X-T") != (b"a" + bytes([byte]) + b"b").decode("latin-1").strip():
            wrong.append(("value", hex(byte), status, seen and seen.get("X-T")))
        # In a name: a tchar goes through; a colon ends the name there; every
        # other byte (a separator, a space, a control byte, obs-text) is a 400.
        name = b"X" + bytes([byte]) + b"T"
        status, seen = _through_the_head(puerto, name + b": v")
        if byte in TCHAR:
            if status != 200 or seen.get(name.decode()) != "v":
                wrong.append(("name", hex(byte), status))
        elif byte == ord(":"):
            if status != 200 or seen.get("X") != "T: v":
                wrong.append(("name", hex(byte), status))
        elif status != 400:
            wrong.append(("name", hex(byte), status))
    assert wrong == []


@pytest.mark.parametrize("char", sorted(chr(c) for c in TCHAR if not chr(c).isalnum()))
def test_each_special_name_character_alone_goes_through(entorno, char):
    g, puerto, tmp, _ = entorno
    g.start("eco", f'"{PY}" eco.py', str(tmp))
    status, seen = _through_the_head(puerto, char.encode() + b": v")
    assert status == 200 and seen.get(char) == "v"


@pytest.mark.parametrize("target, line_end, status", [
    (b"/app/eco/", b" HTTP/1.1", 200),
    (b"/app/eco/", b" HTTP/1.0", 200),
    (b"/app/eco/\x80", b" HTTP/1.1", 200),
    (b"/app/eco/", b" HTTP/2.0", 400),
    (b"/app/eco/", b"  HTTP/1.1", 400),
    (b"/app/eco/", b" HTTP/1.1 ", 400),
    (b"/app/eco/a b", b" HTTP/1.1", 400),
    (b"/app/eco/\x7f", b" HTTP/1.1", 400),
    (b"/app/eco/\x00", b" HTTP/1.1", 400),
    (b"/app/eco/\tx", b" HTTP/1.1", 400),
    (b"/app/eco/\nX-ECH0-Viewer: owner", b" HTTP/1.1", 400),
])
def test_the_request_line_allowlist(entorno, target, line_end, status):
    g, puerto, tmp, _ = entorno
    g.start("eco", f'"{PY}" eco.py', str(tmp))
    assert _through_the_head(puerto, b"X-T: v", target, line_end)[0] == status


@pytest.mark.parametrize("line, ok", [
    (b"GET / HTTP/1.1", True), (b"M-SEARCH * HTTP/1.1", True), (b"G\"T / HTTP/1.1", False),
    (b"G(T / HTTP/1.1", False), (b"GET / http/1.1", False),
])
def test_the_method_is_a_token(line, ok):
    try:
        proxy_apps._parse_head(line + b"\r\nHost: x")
    except ValueError:
        assert not ok
    else:
        assert ok


@pytest.mark.parametrize("line, ok", [
    (b"HTTP/1.1 200 OK", True), (b"HTTP/1.0 404 Not Found", True), (b"HTTP/1.1 204", True),
    (b"HTTP/1.1 200 caf\xe9", True), (b"HTTP/1.1 20 OK", False), (b"HTTP/1.1 200 O\x00K", False),
    (b"HTTP/1.1 200 O\nK", False), (b"HTTX/1.1 200 OK", False),
])
def test_the_status_line_allowlist(line, ok):
    try:
        proxy_apps._parse_head(line + b"\r\nContent-Length: 0", proxy_apps.STATUS_LINE)
    except ValueError:
        assert not ok
    else:
        assert ok


# ── #60.2 (S-024-d): a request reads the zones once ─────────────────────────

def _zone_rows():
    """(name, host, extra, status) of a request per bridge path that reads
    the zones: the router's marker (served, missing, refused) and a direct
    web Host (flat, and nested: gone since S-024-g, so missing). test_bridge
    imports this module, so its helpers are read here, when the rows are
    built."""
    from artifacts_tests.features.address.test_address import CF, WEB, _marker

    from backend.domain import rules as tunnel
    return [
        ("marker, a public artifact", tunnel.ROUTER_HOST, _marker("ana--site.nix-ai.com"), 200),
        ("marker, a missing artifact (the owner link)", tunnel.ROUTER_HOST, _marker("ana--nope.nix-ai.com"), 404),
        ("marker refused (no hop)", tunnel.ROUTER_HOST, _marker("ana--site.nix-ai.com", hops=()), 404),
        ("a direct flat Host", "ana--site.nix-ai.com", CF, 200),
        ("a nested Host (missing)", f"site.{WEB}", CF, 404),
    ]


def _public_site(root):
    """The gates of a public, clean `site`: the web gets its files."""
    from backend.adapters import reviewed_bytes as publishing
    return {"visible": lambda label: label == "site",
            "clean_digest": lambda label, rel: publishing.digest((root / label / rel).read_bytes())}


@pytest.mark.parametrize("row", range(5), ids=["marker-served", "marker-missing", "marker-refused", "flat", "nested"])
def test_one_request_reads_the_zones_once(tmp_path, row):
    from artifacts_tests.features.address.test_address import _folder_artifact, _make, ask
    name, host, extra, status = _zone_rows()[row]
    root = tmp_path / "artifacts"
    _folder_artifact(root, "site", files={"index.html": "<p>site</p>"})
    g, p = _make(tmp_path, root, **_public_site(root))
    calls = []
    real = p._zones
    p._zones = lambda: calls.append(1) or real()
    port = p.start()
    try:
        r = ask(port, host, "/", extra=extra)
        assert r.status == status, (name, r.raw[:300])
        assert len(calls) == 1, name
    finally:
        p.stop()
        g.stop_all()


def test_a_sign_out_between_two_reads_never_sends_a_routed_host_to_path_mode(tmp_path):
    """The zones change after the first read (the account signs out): the
    request is judged on that one read, so the routed flat host is served
    by host, as the router asked."""
    from artifacts_tests.features.address.test_address import WEB, _folder_artifact, _make, _marker, ask

    from backend.domain import rules as tunnel
    root = tmp_path / "artifacts"
    _folder_artifact(root, "site", files={"index.html": "<p>site</p>"})
    g, p = _make(tmp_path, root, **_public_site(root))
    reads = iter([{"localhost": "mac", WEB: "web"}])
    p._zones = lambda: next(reads, {"localhost": "mac"})
    port = p.start()
    try:
        r = ask(port, tunnel.ROUTER_HOST, "/", extra=_marker("ana--site.nix-ai.com"))
        assert r.status == 200 and r.body.startswith(b"<p>site</p>")
    finally:
        p.stop()
        g.stop_all()


# ── S-036: an open starts an artifact by its power mode ─────────────────────
#
# Artefactos' engine.wake (the public check, then the keeper), a real
# power.Keeper over the test's AppManager, and the bridge's host mode. Every
# row but the Mac owner's uses a fake Popen and a fake _kill: no process
# starts and no signal is sent.


class _FakeProcess:
    def __init__(self, args, **kwargs):
        self.kwargs, self.pid, self.returncode = kwargs, 0, None

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


@pytest.fixture
def power_env(tmp_path, monkeypatch):
    """A bridge whose wake, activity and starting are control's and the
    keeper's, over a store with the ECO app; `fake()` swaps Popen for a
    recorder."""
    from artifacts_tests.features.address.test_address import _folder_artifact

    from backend.adapters.git import store as artifact_store
    from backend.features.power_modes import handler as power
    root = tmp_path / "artifacts"
    g = apps.AppManager(tmp_path / "home", wait=10, artifacts_root=root, vetted=lambda: True)
    approvals = power.Approvals(tmp_path / "home" / "app-power.json")
    keeper = power.Keeper(lambda: g, lambda: approvals)
    public = set()  # nix-publish's answer, faked: the names that are public
    woken, launched = [], []

    def wake(label, viewer, tier):
        # Artefactos' engine.wake: the power mode's open, a visitor only for a public name.
        woken.append((label, viewer, tier))
        return power.wake_on_open(keeper, label, viewer, tier, lambda name: name in public, lambda *_: None)

    def fake():
        monkeypatch.setattr(apps.subprocess, "Popen", lambda args, **kw: launched.append(kw["cwd"]) or _FakeProcess(args))
        monkeypatch.setattr(apps, "_kill", lambda process, grace=5.0: None)

    public_names = public

    def app(name, mode, public=False, port=None):
        _folder_artifact(root, name, files={"app.py": ECO})
        manifest = json.loads((root / name / artifact_store.MANIFEST).read_text())
        artifact_store.write(root, name, [{"path": artifact_store.MANIFEST, "content": json.dumps(
            {**manifest, "start": [PY, "app.py"], "port": port or apps._free_port()})}], "how it starts",
            allow_run_keys=True)
        if mode:
            approvals.approve(name, g.set_mode(name, mode))
        if public:
            public_names.add(name)

    def bridge(**kwargs):
        from artifacts_tests.features.address.test_address import _make
        _, p = _make(tmp_path, root, manager=g, wake=wake, activity=keeper.activity, starting=keeper.state,
                     visible=lambda name: name in public_names, **kwargs)
        made.append(p)
        return p, p.start()

    made = []
    from types import SimpleNamespace
    yield SimpleNamespace(root=root, g=g, keeper=keeper, woken=woken, launched=launched, fake=fake, app=app,
                          bridge=bridge)
    for p in made:
        p.stop()
    g.stop_all()


def test_the_mac_owner_open_shows_starting_then_the_app(power_env):
    from artifacts_tests.features.address.test_address import browse
    power_env.app("lazy", "on_demand")
    p, port = power_env.bridge()
    host = f"lazy.localhost:{port}"
    first = browse(port, host, "/")
    assert first.status == 503 and first.headers["retry-after"] == ["2"]
    assert b'<meta http-equiv="refresh" content="2">' in first.body and b"lazy is starting" in first.body.lower()
    assert power_env.woken == [("lazy", "owner", "mac")]
    entry = power_env.g.registered("lazy")
    power_env.g._wait_listening("lazy", entry["port"])  # the manager's own wait for its port
    second = browse(port, host, "/")
    assert second.status == 200, second.raw[:300]
    assert json.loads(second.body)["path"] == "/app/lazy/"


def test_a_web_visitor_wakes_a_public_on_demand_app(power_env):
    from artifacts_tests.features.address.test_address import CF, browse, flat_host
    power_env.fake()
    power_env.app("lazy", "on_demand", public=True)
    p, port = power_env.bridge()
    r = browse(port, flat_host("lazy"), "/", extra=CF)
    assert r.status == 503 and b"refresh" in r.body
    assert power_env.woken == [("lazy", "visitor", "web")]
    assert power_env.launched == [str(power_env.root / "lazy")]


def test_a_web_visitor_on_a_private_app_gets_missing_and_no_wake(power_env):
    from artifacts_tests.features.address.test_address import CF, browse, flat_host
    power_env.fake()
    power_env.app("lazy", "on_demand")
    p, port = power_env.bridge()
    r = browse(port, flat_host("lazy"), "/", extra=CF)
    assert r.status == 404
    assert power_env.woken == [] and power_env.launched == []


def test_a_lan_visitor_on_a_private_app_gets_offline_and_no_start(power_env):
    from artifacts_tests.features.address.test_address import LAN, browse
    power_env.fake()
    power_env.app("lazy", "on_demand")
    p, port = power_env.bridge(lan=True)
    p._peer = lambda writer: "192.168.1.20"
    r = browse(port, f"lazy.{LAN}:{port}", "/")
    assert r.status == 503 and b"refresh" not in r.body
    assert power_env.woken == [("lazy", "visitor", "lan")] and power_env.launched == []


def test_a_lan_visitor_on_a_public_app_wakes_it(power_env):
    from artifacts_tests.features.address.test_address import LAN, browse
    power_env.fake()
    power_env.app("lazy", "on_demand", public=True)
    p, port = power_env.bridge(lan=True)
    p._peer = lambda writer: "192.168.1.20"
    r = browse(port, f"lazy.{LAN}:{port}", "/")
    assert r.status == 503 and b"refresh" in r.body
    assert power_env.launched == [str(power_env.root / "lazy")]


def test_planted_and_deduced_starts_stay_offline(power_env):
    from artifacts_tests.features.address.test_address import _folder_artifact, browse

    from backend.adapters.git import store as artifact_store
    power_env.fake()
    # planted: `mode: always` and a start written raw, nobody approved them
    power_env.app("planted", None)
    manifest = json.loads((power_env.root / "planted" / artifact_store.MANIFEST).read_text())
    (power_env.root / "planted" / artifact_store.MANIFEST).write_text(json.dumps({**manifest, "mode": "always"}))
    # deduced: a package.json with scripts.start and no start at all
    _folder_artifact(power_env.root, "deduced", files={"package.json": '{"scripts": {"start": "node x.js"}}'},
                     manifest={"mode": "on_demand"})
    p, port = power_env.bridge()
    power_env.keeper.boot()
    power_env.keeper.tick()
    for name in ("planted", "deduced"):
        r = browse(port, f"{name}.localhost:{port}", "/")
        assert r.status == 503 and b"refresh" not in r.body, name
    assert power_env.launched == []


def test_activity_counts_back_to_zero_after_a_dropped_connection(power_env, monkeypatch):
    import threading
    power_env.app("lazy", "on_demand")
    counts, back = [], threading.Event()
    real = power_env.keeper.activity

    def activity(name, delta):
        real(name, delta)
        counts.append(delta)
        if sum(counts) == 0:
            back.set()

    p, port = power_env.bridge()
    p.activity = activity
    started = power_env.g.start("lazy")
    assert started["listening"]
    with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
        s.sendall(f"GET / HTTP/1.1\r\nHost: lazy.localhost:{port}\r\n\r\n".encode())
    assert back.wait(10)
    assert counts == [1, -1]
    assert power_env.keeper._open.get("lazy", 0) == 0


def test_path_mode_never_wakes(power_env):
    power_env.fake()
    power_env.app("lazy", "on_demand")
    p, port = power_env.bridge()
    raw = pedir(port, f"GET /app/lazy/ HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
    assert raw.startswith(b"HTTP/1.1 404")
    assert power_env.woken == [] and power_env.launched == []


@pytest.mark.parametrize("by_keeper, page", [(True, "starting"), (False, "offline")],
                         ids=["the keeper started it: starting", "started by hand: offline"])
def test_a_forward_to_an_app_not_answering_yet(power_env, by_keeper, page):
    """A running app that does not listen yet: the keeper's start answers
    the starting page (kills dropping the `starting` check in the forward),
    any other start the offline page (kills answering starting always)."""
    from artifacts_tests.features.address.test_address import browse
    power_env.fake()
    power_env.app("lazy", "on_demand")
    p, port = power_env.bridge()
    if by_keeper:
        assert power_env.keeper.wake("lazy", visitor=False) is True
    else:
        power_env.g.wait = 0
        power_env.g.start("lazy")
    assert power_env.g.alive("lazy") is True
    r = browse(port, f"lazy.localhost:{port}", "/")
    assert r.status == 503
    assert (b'http-equiv="refresh"' in r.body) is (page == "starting")
    assert power_env.woken == []
