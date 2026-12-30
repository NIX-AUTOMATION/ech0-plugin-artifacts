"""Artefactos' own HTTP routes, behind Entrada (the panel's door on 8766): what the core's panel answered for the
artifacts (contexts/artifacts/routes.py, app/artifact_file_route.py), with the same paths, answers and statuses.

Entrada forwards the prefixes the ficha lists (`/artifacts`, `/apps`, `/canvas`, `/lan`, `/.ech0/vcp.js`, `/.ech0/vcp`)
with `ECH0-Caller: <plugin> <credential>` and `ECH0-Requester: <base64url JSON>` (seams/nix-tunnel.md). Both are read
through the shared check `ech0_plugin.platform.door.requester` (audit A09, A30): the caller must verify with this
plugin's key AND be the principal provider of `nix.entry@1` (SEAMS.md 14:28). Any other request is refused (404),
except the layer's public script: this listener is on loopback, and nothing but the chosen door may speak for a
person. The requester decides what the core's checks decided:
`who: owner` is `_solo_owner`, a request that came through the tunnel (`via: tunnel` or `off_computer`) is what
`_no_es_loopback` refused.

Each route calls the same operation of `nix.artifacts` v1 the panel's route called (contract_v1/handler.py), in this
process.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from typing import Any

from ech0_plugin.errors import Refused

from .adapters.files import loose_files
from .adapters.proxy_http import package_csp
from .domain.model import Busy, RemoveFailed
from .features.graphite import handler as graphite
from .features.layer import handler as vcp
from .features.panel import helper as panel_helper
from .features.preview import handler as preview

Response = tuple[int, Mapping[str, str], Any]

PREFIXES = ("/artifacts", "/apps", "/canvas", "/lan", "/.ech0/vcp.js", "/.ech0/vcp", "/.ech0/panel.js",
            "/.ech0/graphite")
_ACTIONS = {"start": "apps.start", "stop": "apps.stop", "remove": "apps.remove"}


def _json(body: Any, status: int = 200, headers: Mapping[str, str] | None = None) -> Response:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    return status, {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store",
                    **dict(headers or {})}, data


def _no_content() -> Response:
    return 204, {"Cache-Control": "no-store"}, b""


def _missing() -> Response:
    return _json({"error": "no existe esa ruta"}, 404)


class Who:
    """Who is behind a forwarded request, as the principal door said. `requester` is None when the door did not
    forward it."""

    def __init__(self, requester: Mapping[str, Any] | None) -> None:
        self.requester = dict(requester) if requester is not None else {}
        self._forwarded = requester is not None

    @property
    def forwarded(self) -> bool:
        return self._forwarded

    @property
    def owner(self) -> bool:
        return self.forwarded and self.requester.get("who") == "owner"

    @property
    def clicked(self) -> bool:
        """The owner's own click at the panel (SEAMS 14:33, also on a plugin's own routes): what every write here asks,
        so the AI's shell, which can reach the door as the owner, cannot write (security PUBLIC-5)."""
        return self.owner and self.requester.get("click") is True

    @property
    def remote(self) -> bool:
        """Through the tunnel or otherwise off this computer: what `_no_es_loopback` refused."""
        return self.requester.get("via") == "tunnel" or self.requester.get("off_computer") is True

    @property
    def scheme(self) -> str:
        return "https" if self.requester.get("via") == "tunnel" else "http"


class Routes:
    """`handle(request)` for every prefix of PREFIXES. `ops` is the `nix.artifacts` v1 table; `rt` the engine;
    `requester(headers)` the shared door check (`ech0_plugin.platform.door.requester` with this plugin's context):
    the requester the principal door forwarded, or None."""

    def __init__(self, ops: Mapping[str, Callable[..., Any]], rt: Any,
                 requester: Callable[[Mapping[str, str]], Mapping[str, Any] | None],
                 panel_hosts: Callable[[str], tuple | None] = lambda name: None) -> None:
        self.ops = ops
        self.rt = rt
        self._requester = requester
        # A folder artifact with panel permissions (2.6.0): None when nothing applies, else the internet names it may
        # reach. Its files go with the package CSP and no layer, as on its own address.
        self._panel_hosts = panel_hosts

    # ── who ────────────────────────────────────────────────────────────────────────────────────────────────────────
    def who(self, request: Any) -> Who:
        try:
            found = self._requester(request.headers)
        except Exception:  # noqa: BLE001 - a check that breaks is nobody
            found = None
        return Who(found)

    # ── the dispatch ───────────────────────────────────────────────────────────────────────────────────────────────
    def handle(self, request: Any) -> Response:
        path, method = request.path, request.method
        if path == vcp.SCRIPT_PATH:
            return self.vcp_script(method)
        if path == panel_helper.SCRIPT_PATH:
            return self.panel_script(method)
        if path.startswith(graphite.PREFIX):
            return self.graphite(path, method, request)
        who = self.who(request)
        if not who.forwarded:
            return _missing()
        if method in ("GET", "HEAD"):
            return self._get(path, request, who)
        if method == "POST":
            return self._post(path, request, who)
        return _json({"error": "método no permitido"}, 405)

    def _get(self, path: str, request: Any, who: Who) -> Response:
        if path == "/artifacts":
            return self._through("artifacts.list")
        if path == "/canvas":
            return self._through("canvas.get")
        if path == "/lan":
            return self._through("lan.get")
        if path == "/apps":
            return self._through("apps.list")
        if path.startswith("/apps/") and path.endswith("/logs") and path.count("/") == 3:
            return self._through("apps.logs", {"name": path[len("/apps/"):-len("/logs")]}, missing=404)
        if path.startswith("/artifacts/"):
            return self.artifact_file(path, request, who)
        return _missing()

    def _post(self, path: str, request: Any, who: Who) -> Response:
        if path in (vcp.REPORT_PATH, vcp.NEXT_PATH, vcp.RESULT_PATH):
            return self.vcp_post(path, request, who)
        if path == "/lan/toggle":
            if not who.clicked:
                return self._only_owner("open the artifacts to the local network")
            return self._through("lan.set", {"on": _body(request).get("on")})
        if path.startswith("/artifacts/") and path.count("/") == 3:
            _, _, name, action = path.split("/")
            return self.artifact_action(name, action, request, who)
        if path.startswith("/apps/") and path.count("/") == 3:
            _, _, name, action = path.split("/")
            return self.app_action(name, action, request, who)
        return _missing()

    # ── calls ──────────────────────────────────────────────────────────────────────────────────────────────────────
    def _through(self, operation: str, arguments: Mapping[str, Any] | None = None, *, missing: int = 404,
                 bad: int = 400) -> Response:
        """The operation's answer as the panel's route gave it: a refusal with its status, a missing name 404, bad
        arguments 400, a failure of this computer 500."""
        try:
            return _json(self.ops[operation](**dict(arguments or {})))
        except Refused as err:
            details = getattr(err, "details", {}) or {}
            return _json({"error": str(err), **details}, getattr(err, "status", 403))
        except RemoveFailed as err:
            return _json({"error": f"no pude: {err}"}, 500)
        except Busy as err:
            return _json({"error": str(err)}, 409)
        except LookupError as err:
            return _json({"error": str(err)}, missing)
        except ValueError as err:
            return _json({"error": str(err)}, bad)
        except OSError as err:
            return _json({"error": f"no pude: {err}"}, 500)

    @staticmethod
    def _only_owner(what: str) -> Response:
        """0.35.0's `_solo_owner(what)` refusal, word for word (the panel's i18n.js translates these lines)."""
        return _json({"error": f"only the owner can {what}"}, 403)

    # ── /artifacts/<name>/<action> ─────────────────────────────────────────────────────────────────────────────────
    def artifact_action(self, name: str, action: str, request: Any, who: Who) -> Response:
        if action == "reveal":
            # Only on this computer: from the tunnel it would open a window nobody there sees.
            if who.remote:
                return _missing()
            if not who.clicked:
                return self._only_owner("show an artifact's folder")
            return self._through("artifacts.reveal", {"name": name})
        if action not in ("present", "fold", "delete"):
            return _missing()
        if not who.clicked:
            return self._only_owner({"present": "present an artifact", "delete": "delete an artifact",
                                     "fold": "publish an artifact"}[action])
        if action == "present":
            # The body is exactly {"on": true|false} (0.35.0's parse_presenter, its words, 400), once the artifact is
            # one that can be presented (else the operation's 404, as 0.35.0 checked that first).
            body = _body(request)
            parsed = vcp.parse_presenter(body)
            if isinstance(parsed, str) and vcp.is_presentable(self.rt.ARTEFACTOS, name):
                return _json({"error": parsed}, 400)
            return self._through("artifacts.present", {"name": name, "on": body.get("on")})
        if action == "delete":
            # A store package's artifact: only the store's uninstall removes it (409, as before).
            return self._through("artifacts.delete", {"name": name}, bad=409)
        return self.fold(name)

    def fold(self, name: str) -> Response:
        """A loose file into a folder artifact, so it can go public at its own address (migration.fold_loose)."""
        from .adapters import migration

        rt = self.rt
        if not migration.is_loose_file(rt.ARTEFACTOS, name):
            return _json({"error": "no existe ese artifact"}, 404)
        try:
            folded = migration.fold_loose(rt.RAIZ, name, rt.peers.owner_slug(), visibility=rt.peers.publications())
        except Busy as err:
            return _json({"error": str(err)}, 409)
        except LookupError:
            return _json({"error": "no existe ese artifact"}, 404)
        except ValueError as err:
            return _json({"error": str(err)}, 400)
        except OSError as err:
            return _json({"error": f"no pude: {err}"}, 500)
        rt.diario.append("panel", f"artifact folded: {name[:80]} into {folded['name']}")
        return _json({"name": folded["name"], "siblings": folded["siblings"]})

    # ── /apps/<name>/<action> ──────────────────────────────────────────────────────────────────────────────────────
    def app_action(self, name: str, action: str, request: Any, who: Who) -> Response:
        if action == "reveal":
            if who.remote:
                return _missing()
            if not who.clicked:
                return self._only_owner("show an app's folder")
            return self._through("apps.reveal", {"name": name})
        if action == "publish":
            # nix-publish's: the screens call nix.publish v1 `publications.set` with `app: true`.
            return _missing()
        if action in ("mode", "wake"):
            if not who.clicked:
                return self._only_owner("change an app's power")
            if action == "mode":
                return self._through("apps.set_mode", {"name": name, "mode": _body(request).get("mode")})
            return self._through("apps.wake", {"name": name})
        operation = _ACTIONS.get(action)
        if operation is None:
            return _missing()
        if not who.clicked:
            # 0.35.0 asked no owner here (any signed-in person reached it); 2.0.0's owner writes need `who: owner`
            # (seams/artifacts.md, HTTP), so a visitor the door let in is refused before the app is looked up.
            return self._only_owner("start or stop an app")
        return self._through(operation, {"name": name})

    # ── GET /artifacts/<name>: the owner's preview ─────────────────────────────────────────────────────────────────
    def artifact_file(self, path: str, request: Any, who: Who) -> Response:
        """An artifact's file for the panel's sandboxed frame (app/artifact_file_route.py), with the layer injected
        in a document request."""
        rt = self.rt
        name = path[len("/artifacts/"):]
        target = preview.locate_preview(rt.ARTEFACTOS, name, rt.APPS.store_installed)
        if target.own_address is not None:
            # A store package: only its own address serves it, with its package CSP and the kill switch's check.
            return 302, {"Location": vcp.own_address(target.own_address), "Cache-Control": "no-store"}, b""
        if target.redirect is not None:
            return 302, {"Location": f"/artifacts/{target.redirect}/", "Cache-Control": "no-cache"}, b""
        file = target.file
        if file is None:
            return _json({"error": "no existe ese artifact"}, 404)
        try:
            data = loose_files.read(rt.ARTEFACTOS, file)
        except OSError:
            return _json({"error": "no existe ese artifact"}, 404)
        content_type = loose_files.tipo_de(file)
        hosts = self._granted_hosts(name)
        candidate = hosts is None and vcp.media_type(content_type) == "text/html" and len(data) <= vcp.INJECT_MAX
        headers = list(request.headers.items())
        if candidate and vcp.document_request(headers):
            script = f"{who.scheme}://{browser_host(request, who)}{vcp.SCRIPT_PATH}"
            data = vcp.inject(data, content_type, script, sorted(rt._origenes_ok()))
        answer = {"Content-Type": content_type, "Content-Security-Policy": loose_files.SANDBOX,
                  "X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache"}
        if hosts is not None:
            # Both policies hold: the sandbox, and the package CSP with the names it may reach (2.6.0).
            answer["Content-Security-Policy"] += ", " + package_csp(sorted(rt._origenes_ok()), (), hosts)
        if candidate:
            answer["Vary"] = vcp.VARY_ON
        return 200, answer, data

    def _granted_hosts(self, path: str) -> tuple | None:
        """The panel's answer for the folder artifact `path` is in (its first segment), or None. A lookup that breaks
        is the stricter answer: permissions, no internet name."""
        slug = path.split("/", 1)[0]
        try:
            return self._panel_hosts(slug)
        except Exception:  # noqa: BLE001 - a broken lookup never opens a page wider
            return ()

    # ── the ECH0 layer of the panel's own page ─────────────────────────────────────────────────────────────────────
    def vcp_script(self, method: str) -> Response:
        """The layer's script: the same public, static file for anyone."""
        if method not in ("GET", "HEAD"):
            return _missing()
        body = vcp.script()
        return 200, dict(vcp.script_headers(len(body))), body

    def panel_script(self, method: str) -> Response:
        """The panel's helper (2.6.0): the same public, static file for anyone, as the layer's script."""
        if method not in ("GET", "HEAD"):
            return _missing()
        body = panel_helper.script()
        return 200, dict(panel_helper.script_headers(len(body))), body

    def graphite(self, path: str, method: str, request: Any) -> Response:
        """ECH0's Graphite (2.12.0): public and static, as the panel's helper. On the panel's own address no artifact
        is behind it, so the latest answers unless the path names a release."""
        served = graphite.answer(path, method, request.header("if-none-match", None))
        return served.status, dict(served.headers), served.body

    @staticmethod
    def _vcp_gate(request: Any, who: Who, cap: int) -> tuple[str, str, bytes] | None:
        """(tier, Host, body), or None for the 403: only the owner, from the page's own origin, with a body of at most
        `cap`."""
        tier = "web" if who.remote else "mac"
        host = browser_host(request, who)
        if (not who.owner or not vcp.same_origin(list(request.headers.items()), "https" if tier == "web" else "http",
                                                 host) or len(request.body) > cap):
            return None
        return tier, host, request.body

    def vcp_post(self, path: str, request: Any, who: Who) -> Response:
        rt = self.rt
        cap = {vcp.REPORT_PATH: vcp.REPORT_MAX, vcp.NEXT_PATH: vcp.NEXT_MAX, vcp.RESULT_PATH: vcp.RESULT_MAX}[path]
        gated = self._vcp_gate(request, who, cap)
        if gated is None:
            return _json({"error": "only the owner's own page reports"}, 403)
        tier, host, body = gated
        log = lambda m: rt.diario.append("vcp", m)  # noqa: E731
        if path == vcp.REPORT_PATH:
            data = vcp.parse_report(body, log)
            if data is None:
                return _json({"error": "not a report"}, 400)
            rt.VCP.report(host, tier, "owner", data, label=None)
            return _no_content()
        if path == vcp.NEXT_PATH:
            view = vcp.parse_next(body, log)
            if view is None:
                return _json({"error": "not a poll"}, 400)
            deadline = time.monotonic() + vcp.NEXT_WAIT_S
            while True:
                state, command = rt.VCP.take(host, view)
                if state == "stop":
                    return _no_content()
                if state == "command" or time.monotonic() >= deadline:
                    return _json({"command": command})
                time.sleep(vcp.NEXT_TICK_S)
        data = vcp.parse_result(body, log)
        if data is None:
            return _json({"error": "not an answer"}, 400)
        if not rt.VCP.result(host, data["view"], data):
            return _json({"error": "no such command"}, 409)
        return _no_content()


def browser_host(request: Any, who: Who) -> str:
    """The Host the browser asked for. Behind the door (a request it forwarded) the `Host` header is this plugin's own
    endpoint and the browser's is the first `X-Forwarded-Host` (Entrada sets it from a Host it already held to the
    panel's own, nix-tunnel `features/door/server.py`); anything else keeps `Host`."""
    if who.forwarded:
        forwarded = request.header("x-forwarded-host", "") or ""
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
    return request.header("host", "") or ""


def _body(request: Any) -> dict:
    try:
        data = request.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}
