"""The panel the route tests drive (`panel`, `dos_cuentas`, `pedir`, `post_json`), as artifacts answers it: the plugin's own routes (http_routes.py `Routes`) over an engine on the test's home,
behind a stand-in for the door (Entrada).

What changed with the move, and stays written here: the door decides who asks. A request the door did not forward
(no session, or a program that found the plugin's port) is refused by the plugin with 404; the session's 401 is the
door's own answer now (nix-tunnel's tests). `panel` is a computer with no account (nothing is forwarded as anyone's);
`dos_cuentas` one with accounts, where a request from this computer is the owner's, as 0.35.0 read it.
`cookie_owner` is the door's owner; `cookie_otro` another person the door let in (`who: outside`).

`pedir(port, method, path, headers)` and `post_json(port, path, body)` answer an object with `status`,
`getheader(name)` and `read()`, as `http.client` did. `port` is the key `dos_cuentas["puerto"]` gives.
"""

from __future__ import annotations

import itertools
import json

import pytest

from backend.contract_v1 import handler as contract_v1
from backend.engine import Engine
from backend.http_routes import Routes

HOST = "localhost:8766"
OWNER = {"who": "owner", "via": "panel", "click": True}
OTHER = {"who": "outside", "via": "panel", "click": False}
_WHO = {"owner": OWNER, "otro": OTHER}
_panels: dict[int, Routes] = {}
_ports = itertools.count(1)


class Peers:
    """artifacts' peers as a signed-out computer with Entrada's two panel origins."""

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

    def account(self):
        return None

    def web_zone(self):
        return None

    def publications(self):
        return None


class _Request:
    def __init__(self, method, path, headers, body=b""):
        target, _, query = path.partition("?")
        self.method, self.path, self.body = method, target, body
        self.query = query
        self.headers = {"host": HOST, **{k.lower(): v for k, v in (headers or {}).items()}}

    def header(self, name, default=None):
        return self.headers.get(name.lower(), default)

    def json(self):
        return json.loads(self.body) if self.body else None


class _Response:
    def __init__(self, status, headers, body):
        self.status = status
        self._headers = {k.lower(): v for k, v in dict(headers).items()}
        self._body = body if isinstance(body, bytes) else bytes(body or b"")

    def getheader(self, name, default=None):
        return self._headers.get(name.lower(), default)

    def read(self):
        return self._body


def _door(default):
    """The door's word: `X-Test-Who: owner|otro`, else `default` (the owner on this computer once an account exists,
    as 0.35.0 read a loopback request; nobody before)."""

    def word(headers):
        who = headers.get("x-test-who") if headers else None
        found = _WHO.get(who, default)
        return dict(found) if found is not None else None

    return word


# An engine a test's `control` already stands for (control_for), so a panel the test asks for later is the same one,
# as 0.35.0's one `control` module was.
_engines: dict[str, Engine] = {}


def _open(home, default=None) -> tuple[int, Engine]:
    engine = _engines.pop(str(home), None) or Engine(home, Peers(), lambda kind, text: None)
    engine._origenes_ok = engine.peers.panel_origins
    port = next(_ports)
    _panels[port] = Routes(contract_v1.provider(engine), engine, requester=_door(default))
    return port, engine


def pedir(port, method, path, headers=None, body=b""):
    routes = _panels[port]
    status, answer, data = routes.handle(_Request(method, path, headers, body))
    return _Response(status, answer, data)


def post_json(port, path, body, headers=None):
    return pedir(port, "POST", path, {**dict(cookie("owner")), **dict(headers or {})},
                 json.dumps(body).encode("utf-8"))


def cuerpo_json(response):
    return json.loads(response.read())


def cookie(who):
    return {"X-Test-Who": who}


def layered(body: bytes) -> bytes:
    """`body` as the panel serves an HTML artifact: the ECH0 layer's one tag appended, its script on the panel's host,
    relaying to the panel's origins."""
    panels = " ".join(sorted(Peers().panel_origins()))
    return body + (f'<script src="http://{HOST}/.ech0/vcp.js" data-ech0-panel="{panels}" defer></script>').encode()


@pytest.fixture
def panel(tmp_path):
    port, engine = _open(tmp_path)
    yield port
    engine.close()
    _panels.pop(port, None)


@pytest.fixture
def dos_cuentas(tmp_path):
    port, engine = _open(tmp_path, OWNER)
    yield {"puerto": port, "cookie_owner": cookie("owner"), "cookie_otro": cookie("otro"), "engine": engine}
    engine.close()
    _panels.pop(port, None)


# ── 0.35.0's `control`, as the plugin's engine ───────────────────────────────────────────────────────────────────────
class EngineAsControl:
    """The engine under 0.35.0's `control` names: attributes read and set go to the engine (0.35.0's private names
    `_wake`, `_start_keeper`, `_sweep_power` are its public ones); `sys` and `lan_names` are the engine module's."""

    ALIASES = {"_wake": "wake", "_start_keeper": "start_keeper", "_sweep_power": "sweep_power"}

    def __init__(self, engine) -> None:
        import backend.engine as module

        object.__setattr__(self, "_engine", engine)
        object.__setattr__(self, "sys", module.sys)
        object.__setattr__(self, "lan_names", module.lan_names)

    def __getattr__(self, name):
        return getattr(self._engine, self.ALIASES.get(name, name))

    def __setattr__(self, name, value):
        setattr(self._engine, self.ALIASES.get(name, name), value)

    def __delattr__(self, name):
        delattr(self._engine, name)


def control_for(request, monkeypatch, tmp_path, module) -> None:
    """Set `module.control` to the engine behind the test's panel (`dos_cuentas` or `panel`), else a fresh one."""
    if "dos_cuentas" in request.fixturenames:
        engine = _panels[request.getfixturevalue("dos_cuentas")["puerto"]].rt
    elif "panel" in request.fixturenames:
        engine = _panels[request.getfixturevalue("panel")].rt
    else:
        engine = Engine(tmp_path, Peers(), lambda kind, text: None)
        _engines[str(tmp_path)] = engine
        request.addfinalizer(lambda: (_engines.pop(str(tmp_path), None), engine.close()))
    from artifacts_tests.features.address.web_peers import Diary

    engine.diario = Diary(tmp_path / "journal.jsonl")
    monkeypatch.setattr(module, "control", EngineAsControl(engine))


def mark_elsewhere(namespace: dict, rows) -> None:
    """Skip each test of `namespace` whose source names a word of `rows` ((word, whose it is now)), with that reason."""
    import inspect

    for name, fn in list(namespace.items()):
        if not name.startswith("test_") or not callable(fn):
            continue
        try:
            source = inspect.getsource(fn)
        except (OSError, TypeError):
            continue
        for word, reason in rows:
            if word in source:
                namespace[name] = pytest.mark.skip(reason=reason)(fn)
                break
