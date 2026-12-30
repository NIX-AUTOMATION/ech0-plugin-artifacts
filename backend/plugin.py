"""Artefactos put together in its one process (Plugin API 4): the engine, the contract, the AI's tools, the HTTP routes
behind Entrada, the edge on 8767, and the events.

Boot order (as the core's panel did in main()): the artifacts folder, the migration (its public flags go to
nix-publish), the sweeps (visibility, power approvals), the keeper (it boots every approved `always` app), then the
edge, and the LAN names when the LAN is on. Stop: the keeper stops, every app stops, the edge and the LAN names close.
"""

from __future__ import annotations

import inspect
import os
import threading
from typing import Any

from ech0_plugin.errors import Failed, Invalid, Refused
from ech0_plugin.platform import door, journal

from .adapters import exports, file_ports
from .adapters import lan as lan_names
from .adapters import publications_binding
from .adapters.files import loose_files
from .adapters.peers import Peers
from .adapters.store_pages import MarketplacePages
from .contract_v1 import handler as contract_v1
from .domain import rules
from .domain.events import ArtifactDeleted
from .engine import Engine
from . import sync_provider
from .features.delete.handler import announce_deletion
from .features.actions.handler import Actions
from .features.panel.handler import PanelService
from .features.owner_handoff import handler as owner_handoff
from .http_routes import PREFIXES, Routes
from .lib.bus import bus

ARTIFACTS = ("nix.artifacts", 1)
PUBLISH = ("nix.publish", 1)
ACCOUNT = ("nix.account", 1)
MARKETPLACE = ("nix.marketplace", 1)
DOMAIN = ("nix.domain", 1)
ENTRY = ("nix.entry", 1)
# The operations only the AI (through its tools) or another plugin asks: the core's machine door answered them.
MACHINE_ONLY = frozenset({"apps.agent", "view.ask", "view.present"})
# The operations only the owner's own click asks (docs/plugin-api.md §7: a publish), as their HTTP routes required.
OWNER_CLICK = frozenset({"artifacts.fold"})
EDGE_PORT_ENV = rules.EDGE_PORT_ENV


def setup(ctx: Any) -> None:
    Plugin(ctx).begin()


class Plugin:
    def __init__(self, ctx: Any) -> None:
        from . import wiring

        self.ctx = ctx
        self.peers = Peers(ctx, log=lambda text: journal.append(ctx, "artifacts", text))
        self.pages = MarketplacePages(self.peers.store_page_state)
        # The adapters every feature reaches the outside through, before anything runs; a store package's pages are
        # the marketplace's to judge.
        wiring.connect(file_ports(), store_pages=self.pages)
        # Every Graphite release ECH0 ships is kept here as it is seen, so a pinned artifact keeps its own (2.12.0).
        self.graphite = wiring.keep_graphite(ctx.data_dir / "graphite")
        self.engine = Engine(ctx.home, self.peers, lambda kind, text: journal.append(ctx, kind, text))
        self.engine.exports_dir = ctx.data_dir / "exports"
        # The panel beside the chat (2.6.0): the person's permissions and the calls the chat page relays for a tab.
        self.panel = PanelService(ctx, lambda: self.engine.ARTEFACTOS, self.engine.PANEL_GRANTS,
                                  log=lambda text: journal.append(ctx, "artifacts", f"panel: {text}"))
        # The artifacts' actions (2.9.0, plan-panel-ia step 4): what each lists in its artifact.json, as the AI's tools.
        self.actions = Actions(ctx, lambda: self.engine.ARTEFACTOS, lambda: ctx.data_dir)

    # ── the whole start ────────────────────────────────────────────────────────────────────────────────────────────
    def begin(self) -> None:
        ctx, engine = self.ctx, self.engine
        publications_binding.bind(lambda _path: self.peers.publications())
        ctx.on_stop(lambda: publications_binding.bind(None))
        loose_files.asegurar(engine.ARTEFACTOS)
        self.peers.refresh_account()
        self.peers.refresh_origins()
        exports.sweep(engine.exports_dir)
        # The Graphite ECH0 ships now, read and kept off the start's path (the first request would do it too).
        threading.Thread(target=self.graphite.versions, daemon=True, name="artifacts-graphite").start()

        unsubscribe = bus.subscribe(ArtifactDeleted, self._tell_others)
        ctx.on_stop(unsubscribe)
        ctx.on_stop(engine.stop)

        ctx.provide(*ARTIFACTS, self._operations())
        # nix.sync@1 (Orbit E5): the artifacts the person chooses to have on all their devices.
        sync_provider.provide(ctx, engine.ARTEFACTOS, announce_deletion)
        self._tools()
        # The routes call the operations themselves (not through the wire's four kinds): a missing name stays 404 and
        # a store package's delete 409, as 0.35.0's panel answered (tests/golden).
        routes = Routes(contract_v1.provider(_Runtime(engine)), engine,
                        requester=lambda headers: door.requester(ctx, headers), panel_hosts=self._panel_hosts)
        for prefix in PREFIXES:
            ctx.serve(prefix, routes.handle)
        self._events()

        engine.migrate()
        engine.sweep_history()
        engine.sweep_visibility()
        engine.start_keeper()
        self._edge()
        ctx.log.info(f"artifacts {ctx.version}: the edge on port {engine.PROXY.port if engine.PROXY else '-'}")

    # ── the contract ───────────────────────────────────────────────────────────────────────────────────────────────
    def _operations(self) -> dict:
        table = {**contract_v1.provider(_Runtime(self.engine)), **self.panel.table(), **self.actions.table()}
        return {name: self._wrap(name, fn) for name, fn in table.items()}

    def _wrap(self, name: str, fn: Any) -> Any:
        """The operation with the wire's error kinds (seams/artifacts.md: a missing name (LookupError) is `invalid`,
        a refusal the panel answered with 4xx `refused`, one it answered 500 `failed`), each with the panel's words;
        a machine-only one is refused to a person's requester."""
        ctx = self.ctx

        def operation(**arguments: Any) -> Any:
            if name in MACHINE_ONLY:
                # The requester as believed (SEAMS.md 14:28 and 14:52, the shared helper): the door's word, a lowering
                # word from anyone, the owner's only with the door's confirmed proof.
                who = door.asked_by(ctx).get("who")
                if who not in (None, "agent", "plugin"):
                    raise Refused(f"{name} is for the AI and the plugins, not for a screen")
            if name in OWNER_CLICK:
                found = door.asked_by(ctx)
                if found.get("who") != "owner" or found.get("click") is not True:
                    raise Refused("only the owner can publish an artifact")
            try:
                return fn(**arguments)
            except Refused as err:
                status = getattr(err, "status", 403)
                if isinstance(status, int) and status >= 500:
                    raise Failed(str(err)) from err
                raise
            except LookupError as err:
                # A KeyError's str() quotes its words: the words alone, as the panel wrote them.
                words = err.args[0] if isinstance(err, KeyError) and err.args else err
                raise Invalid(str(words)) from err

        try:
            operation.__signature__ = inspect.signature(fn)  # type: ignore[attr-defined]
        except (TypeError, ValueError):
            pass
        operation.__name__ = getattr(fn, "__name__", name)
        return operation

    # ── the AI's tools ─────────────────────────────────────────────────────────────────────────────────────────────
    def _tools(self) -> None:
        from . import serve_tools, tools

        ctx, engine = self.ctx, self.engine
        for tool in tools.TOOLS:
            ctx.add_tool(tool.name, tool.description or "", _schema(tool), self._artifact_tool(tool.name),
                         annotations=_annotations(tool))
        for tool in serve_tools.TOOLS:
            ctx.add_tool(tool.name, tool.description or "", _schema(tool),
                         lambda arguments, name=tool.name: _answer(serve_tools.llamar(
                             dict(arguments), ask=engine._apps_agente, nombre=name)),
                         annotations=_annotations(tool))
        ctx.add_instructions(tools.instruccion())
        ctx.add_instructions(tools.instruccion_panel())
        ctx.add_instructions(tools.instruccion_graphite())
        ctx.add_instructions(
            "Artifacts' actions: a folder artifact may list in its artifact.json `actions` "
            '([{"name", "description", "inputSchema", "readOnly", "needs_screen"}]) and register the same ones in its page '
            "with WebMCP (`document.modelContext.registerTool({name, description, inputSchema, execute})`, after "
            '`<script src="/.ech0/panel.js">`). Each becomes your tool <artifact>_<action>; it runs in the page, beside '
            "the chat when needs_screen is true, and one that is not readOnly asks the user first.")
        self.actions.start()

    def _artifact_tool(self, name: str) -> Any:
        from . import tools

        ctx, engine, peers = self.ctx, self.engine, self.peers

        def run(arguments: dict) -> dict:
            answer = _answer(tools.call(name, dict(arguments), lambda: engine.ARTEFACTOS, lambda: engine.CANVAS_PATH,
                                        peers.owner_slug, peers.holds_entry))
            if name == "artifacts_show" and not answer["isError"]:
                _say_shown(ctx, engine.CANVAS_PATH)
            return answer

        return run

    # ── events ─────────────────────────────────────────────────────────────────────────────────────────────────────
    def _tell_others(self, event: ArtifactDeleted) -> None:
        """After this process dropped what it keeps (engine.py): the other plugins hear it, and nix-publish forgets
        the name's public or private choice (idempotent; the start's sweep covers a call that did not arrive)."""
        self.ctx.publish("ArtifactDeleted", {"name": event.name})
        threading.Thread(target=self.peers.forget, args=([event.name],), daemon=True,
                         name="artifacts-forget").start()

    def _events(self) -> None:
        """Each event is believed only from the principal provider of its contract (SEAMS.md 14:33, 16:37: the one
        the directory names, while it is ready; the runtime's `from_contract`); anything else is dropped without a
        word."""
        ctx, peers, engine = self.ctx, self.peers, self.engine

        def publication_changed(payload: dict) -> None:
            name = payload.get("name") if isinstance(payload, dict) else None
            peers.forget_visible(name if isinstance(name, str) else None)

        def deleted_elsewhere(payload: dict) -> None:
            # Another provider of nix.artifacts (the principal, when it is not this one) removed an artifact: drop its
            # pin and its approval here. Never this one's own echo.
            name = payload.get("name") if isinstance(payload, dict) else None
            if ctx.caller() != ctx.name and isinstance(name, str) and name:
                engine._drop_deleted(ArtifactDeleted(name))

        def account_changed(_payload: dict) -> None:
            peers.forget_owners()
            threading.Thread(target=peers.refresh_account, daemon=True, name="artifacts-account").start()

        def domain_changed(_payload: dict) -> None:
            # The owner's own domain changed (own-domain): Entrada's panel origins, which the layer may relay to, did.
            threading.Thread(target=peers.refresh_origins, daemon=True, name="artifacts-origins").start()

        def store_changed(_payload: dict) -> None:
            self.pages.forget()

        ctx.on_event("PublicationChanged", publication_changed, from_contract=PUBLISH)
        # nix-marketplace publishes both after an install, an update, an uninstall or a revocation (seams/
        # nix-marketplace.md): either drops the store pages' answers.
        ctx.on_event("PackageChanged", store_changed, from_contract=MARKETPLACE)
        ctx.on_event("PluginsChanged", store_changed, from_contract=MARKETPLACE)
        ctx.on_event("ArtifactDeleted", deleted_elsewhere, from_contract=ARTIFACTS)
        ctx.on_event("OwnDomainChanged", domain_changed, from_contract=DOMAIN)
        for name in ("OwnerSignedIn", "OwnerSignedOut", "PlanChanged"):
            ctx.on_event(name, account_changed, from_contract=ACCOUNT)
        ctx.on_directory(self._directory_changed)

    def _directory_changed(self, _directory: dict) -> None:
        """A provider appeared or changed (SEAMS.md 14:00): what was filled at setup is filled again. The account and
        the panel's origins are asked again when the provider the directory names for them is new (or named again
        after a restart); the start's publication work (the migration's public flags, the visibility sweep) runs once
        nix-publish is named, if it could not run at setup. While nobody is named nothing is refilled: every peer
        answer of this plugin then takes its closed side (adapters/peers.py), never a "without it" path."""
        ctx = self.ctx
        seen = {key: ctx.principal(*contract) for key, contract in
                (("account", ACCOUNT), ("entry", ENTRY), ("publish", PUBLISH))}
        before, self._seen = getattr(self, "_seen", {}), seen
        if seen["account"] and seen["account"] != before.get("account"):
            self.peers.forget_owners()
            self.peers.refresh_account()
        if seen["entry"] and seen["entry"] != before.get("entry"):
            self.peers.forget_owners()
            self.peers.refresh_origins()
        if seen["publish"] and seen["publish"] != before.get("publish"):
            self.peers.forget_visible()
            self.engine.publications_ready()

    # ── the edge ───────────────────────────────────────────────────────────────────────────────────────────────────
    def _edge(self) -> None:
        """The subdomain edge and the apps' proxy on 8767 (`ECH0_BRIDGE_PORT`; 0 = a free port), as the core's panel
        opened it: visitor or owner by `cf-connecting-ip` and a loopback peer, the web gate asked of nix-publish (fail
        closed), the owner's cookie and hand-off asked of Entrada."""
        from .adapters import proxy

        engine, peers = self.engine, self.peers
        port = _edge_port()

        def owner(label: str, headers: Any) -> bool:
            return peers.owner(label, owner_handoff.owner_token(headers))

        edge = proxy.Proxy(
            engine.APPS.target, allowed=peers.apps_allowed, port=port,
            warn=lambda m: engine.diario.append("apps", m), artifacts_root=engine.ARTEFACTOS, manager=engine.APPS,
            web_zone=peers.web_zone, lan_zone=lan_names.lan_zone, lan=engine._read_lan(),
            # An app is asked of nix-publish on every request (security PUBLIC-2); a folder artifact's files are
            # digest-checked each time, so its answer may be kept a little (peers.py).
            visible=lambda name: peers.visible(name, engine._artifact_folder(name),
                                               cache=engine.APPS.registered(name) is None),
            clean_digest=peers.clean_digest, owner=owner, redeem=peers.redeem, presence=engine.VCP,
            panel_origins=peers.panel_origins, wake=engine.wake, activity=engine.KEEPER.activity,
            starting=engine.KEEPER.state, billing=peers.billing, store_package=engine.APPS.store_installed,
            panel_hosts=self._panel_hosts,
        )
        engine.PROXY = edge
        rules.edge_bound(edge.start())
        self.ctx.on_stop(lambda: rules.edge_bound(None))
        if edge.lan:
            engine._lan_names(True)


    def _panel_hosts(self, name: str) -> tuple[str, ...] | None:
        """The edge's question for an artifact's own address (2.6.0): None when nothing of the panel applies to it,
        else the internet names it may reach (maybe none). A page with any permission is served with the package
        CSP, those names in its connect-src, and no ECH0 layer."""
        found = self.panel.applies(name) if isinstance(name, str) else None
        return None if found is None else tuple(found["hosts"])


class _Runtime:
    """The engine as the contract reads it (`rt`)."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def __getattr__(self, name: str) -> Any:
        return getattr(self._engine, name)


def _edge_port() -> int:
    raw = os.environ.get(EDGE_PORT_ENV, "").strip()
    if raw.isdigit() and int(raw) < 65536:
        return int(raw)
    return rules.EDGE_PORT


def _schema(tool: Any) -> dict:
    return dict(getattr(tool, "inputSchema", None) or getattr(tool, "input_schema", None) or {"type": "object"})


def _annotations(tool: Any) -> dict | None:
    notes = getattr(tool, "annotations", None)
    return notes.model_dump(by_alias=True, exclude_none=True) if notes is not None else None


def _say_shown(ctx: Any, canvas: Any) -> None:
    """artifacts_show put one in front (2.5.0): the live channel says which (`nix.artifacts` `show`, its name), so the
    screen the person is on can open it, Chat's beside the chat (agent 2.9.0). Only the name, and only a short plain
    one (the live channel drops any other id: the screen then hears only that Artifacts changed). Never raises."""
    from ech0_plugin.platform import live

    from .features.show.handler import leer_mostrar

    try:
        shown = leer_mostrar(canvas).get("show")
    except Exception:  # noqa: BLE001 - the echo never fails the tool
        return
    if isinstance(shown, str) and shown:
        live.push(ctx, "nix.artifacts", "show", shown)


def _answer(result: Any) -> dict:
    """An MCP result as ctx.add_tool's handler returns it: its content items and whether it is an error."""
    content = [item.model_dump(by_alias=True, exclude_none=True) for item in result.content]
    return {"content": content, "isError": bool(getattr(result, "is_error", getattr(result, "isError", False)))}
