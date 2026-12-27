"""The artifacts engine as one object: what app/http.py held as globals for the artifacts (the folder, the apps, the
power approvals, the keeper, the owner's live views, the edge, the LAN names) and what app/panel_artifacts.py did with
them (addresses, the LAN switch, the apps' rows, the sweeps at start, the file manager). Crossings to other plugins go
through `peers` (adapters/peers.py); nothing here imports ECH0's core.

`nix.artifacts` v1 (contract_v1/handler.py), the AI's tools and the plugin's HTTP routes all read this object; its
attribute names are the ones the contract's code always read on the panel's runtime (`ARTEFACTOS`, `VCP`, `_address`…).
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ech0_plugin.platform import opener

from .adapters import lan as lan_names
from .adapters.files.organization import OrganizationFile
from .adapters.files.panel_grants import FILE_NAME as PANEL_GRANTS, PanelGrants
from .adapters.git import store as artifact_store
from .adapters.runner import runs
from .application.approvals import OpenApprovals, approvals_of
from .domain import rules
from .domain.events import ArtifactDeleted
from .domain.model import RunStatus
from .features.address import handler as bridge
from .features.layer import handler as vcp
from .features.power_modes import handler as power
from .features.serve import handler as serve_handler
from .features.serve import status as serve_status
from .features.visibility import handler as visibility
from .lib.bus import bus

ORGANIZATION = "artifact-organization.json"

HISTORY_START = "Start the history of this artifact"


class Journal:
    """`append(kind, text)`, what the core's `diario.append` was: the journal through `log(kind, text)`."""

    def __init__(self, log: Callable[[str, str], None]) -> None:
        self._log = log

    def append(self, kind: str, text: str) -> None:
        try:
            self._log(kind, text)
        except Exception:  # noqa: BLE001 - a journal line never breaks what it reports
            pass


def keeper_timings(env) -> dict[str, float]:
    """The keeper's idle stop and tick from ECH0_APPS_IDLE_STOP and ECH0_APPS_TICK (seconds, only when > 0): what
    0.35.0's scripts/e2e_power_modes.py set in process, for the end-to-end scenarios now that the plugin is its own
    process. Ignored in a built app, where the defaults (rules.IDLE_STOP, rules.TICK) always hold."""
    from ech0_plugin.platform import paths

    if paths.bundled():
        return {}
    found = {}
    for key, name in (("ECH0_APPS_IDLE_STOP", "idle_stop"), ("ECH0_APPS_TICK", "tick")):
        try:
            value = float(env.get(key, ""))
        except ValueError:
            continue
        if value > 0:
            found[name] = value
    return found


class Engine:
    """Everything the artifacts piece keeps alive in its process. `home` is ECH0's home; `peers` the other plugins;
    `journal(kind, text)` the journal."""

    def __init__(self, home: Path, peers: Any, journal: Callable[[str, str], None],
                 edge_port: int | None = None) -> None:
        self.home = Path(home)
        self.peers = peers
        self.diario = Journal(journal)
        self.RAIZ = self.home
        self.ARTEFACTOS = self.home / "artifacts"
        self.CANVAS_PATH = self.home / "canvas.json"
        self.LAN_PATH = self.home / "lan.json"
        self.POWER_PATH = self.home / "app-power.json"
        self.edge_port = int(edge_port or rules.EDGE_PORT)
        self.KEEPER_STOP = threading.Event()
        self.PROXY: Any = None
        self.RESPONDER: Any = None
        self._lan_lock = threading.Lock()
        self.VCP = vcp.Presence(log=lambda m: self.diario.append("vcp", m))
        self.ORGANIZATION = OrganizationFile(self.home / ORGANIZATION, log=lambda m: self.diario.append("artifacts", m))
        self.APPROVALS = OpenApprovals(power.Approvals(self.POWER_PATH, log=lambda m: self.diario.append("apps", m)))
        # The person's panel permissions (2.6.0, features/panel): what an artifact beside the chat may see and use.
        self.PANEL_GRANTS = PanelGrants(self.home / PANEL_GRANTS, log=lambda m: self.diario.append("artifacts", m))
        from .wiring import store_start_refusal

        self.APPS = runs.AppManager(self.RAIZ, owner=peers.owner_slug, forget=self._forget_app,
                                    store_refusal=store_start_refusal)
        self.KEEPER = power.Keeper(lambda: self.APPS, lambda: self.APPROVALS, allowed=peers.apps_allowed,
                                   log=lambda m: self.diario.append("apps", m), **keeper_timings(os.environ))
        self._unsubscribe = bus.subscribe(ArtifactDeleted, self._drop_deleted)

    # ── what a deleted artifact leaves ─────────────────────────────────────────────────────────────────────────────
    def _drop_deleted(self, event: ArtifactDeleted) -> None:
        """Its power approval, its place in the owner's order and its panel permissions go now, in this process; its
        public or private choice is nix-publish's, told by `peers.forget` (and by the event the plugin publishes)."""
        approvals_of(self.APPROVALS).drop([event.name])
        self.ORGANIZATION.forget(event.name)
        self.PANEL_GRANTS.drop([event.name])
        self.peers.forget_visible(event.name)

    def _forget_app(self, name: str) -> bool:
        """A new app's name starts private and manual: what a deleted artifact of that name left in both registries."""
        told = self.peers.forget([name])
        return bool(approvals_of(self.APPROVALS).drop([name])) and told

    def close(self) -> None:
        self._unsubscribe()

    # ── the LAN switch ─────────────────────────────────────────────────────────────────────────────────────────────
    def _read_lan(self) -> bool:
        """The saved LAN switch. No file is off; a file that cannot be read, or is not a JSON object, is off too."""
        try:
            data = json.loads(self.LAN_PATH.read_text())
        except FileNotFoundError:
            return False
        except (OSError, ValueError) as err:
            self.diario.append("panel", f"lan.json could not be read: {err}; the LAN stays off")
            return False
        if not isinstance(data, dict):
            self.diario.append("panel", "lan.json could not be read: not a JSON object; the LAN stays off")
            return False
        return data.get("on") is True

    def _save_lan(self, on: bool) -> None:
        tmp = self.LAN_PATH.with_name(self.LAN_PATH.name + f".tmp{os.getpid()}.{secrets.token_hex(4)}")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps({"on": bool(on)}) + "\n")
        os.replace(tmp, self.LAN_PATH)

    def _apply_lan(self, on: bool) -> None:
        """Open the edge to the LAN (or close it) and start (or stop) the LAN names responder with it."""
        if self.PROXY is not None:
            self.PROXY.set_lan(on)
            on = self.PROXY.lan  # a failed wide bind leaves the LAN off
        self._lan_names(on)

    def _lan_names(self, on: bool) -> None:
        if self.RESPONDER is not None:
            self.RESPONDER.stop()
            self.RESPONDER = None
        zone = lan_names.lan_zone()
        if on and zone:
            responder = lan_names.Responder(zone, log=lambda m: self.diario.append("panel", m))
            try:
                responder.start()
            except OSError as err:
                self.diario.append("panel", f"the LAN names could not start: {err}")
                return
            self.RESPONDER = responder

    def _lan_on(self) -> bool:
        return self.PROXY.lan if self.PROXY is not None else self._read_lan()

    def _lan_state(self) -> dict:
        zone = lan_names.lan_zone()
        return {"on": self._lan_on(), "zone": zone,
                "names": self.RESPONDER is not None and self.RESPONDER.serving,
                "example": f"http://<artifact>.{zone}:{rules.edge_port()}/" if zone else None}

    def lan_set(self, on: Any) -> dict:
        """The owner's LAN switch (was ech0.system `lan.set`): it opens private artifacts to the network with no
        sign-in. Refused where this computer has no name on its network (no `.local` name off a Mac)."""
        from .lib import contracts

        if not isinstance(on, bool):
            raise contracts.refused("on tiene que ser true o false", 400)
        if on and not (sys.platform == "darwin" or self._lan_state().get("zone") is not None):
            raise contracts.refused("esta computadora no tiene nombre en la red local", 409)
        with self._lan_lock:
            try:
                self._save_lan(on)
            except OSError as err:
                raise contracts.refused(f"no pude guardarlo: {err}", 500) from err
            self._apply_lan(on)
        self.diario.append("panel", "LAN: " + ("on" if on else "off"))
        return self._lan_state()

    # ── addresses ──────────────────────────────────────────────────────────────────────────────────────────────────
    def _address(self, slug: str) -> str | None:
        """The address of a folder artifact on this computer, or None."""
        if slug in rules.RESERVED or not artifact_store.is_folder(self.ARTEFACTOS, slug):
            return None
        return f"http://{slug}.{bridge.MAC_ZONE}:{rules.edge_port()}/"

    def _lan_address(self, slug: str) -> str | None:
        zone = lan_names.lan_zone() if self._lan_on() else None
        if not zone or self._address(slug) is None:
            return None
        return f"http://{slug}.{zone}:{rules.edge_port()}/"

    def edge_info(self) -> dict:
        return {"port": rules.edge_port(), "mac_zone": bridge.MAC_ZONE, "lan_zone": lan_names.lan_zone(),
                "lan": self._lan_on()}

    # ── what nix-publish asks ──────────────────────────────────────────────────────────────────────────────────────
    def _artifact_folder(self, name: Any) -> Path | None:
        """The folder the review reads for `name`: an app's cwd outside `ARTEFACTOS/<name>` first, else the folder
        artifact, else None."""
        entry = self.APPS.registered(name) if isinstance(name, str) else None
        return runs.review_folder(entry, self.ARTEFACTOS, name)

    def _artifact_publishable(self, name: Any) -> bool:
        return isinstance(name, str) and visibility.is_publishable(self.ARTEFACTOS, name)

    def _web_name(self, slug: Any) -> bool:
        """Whether `slug` names something the web reaches at its flat name: a folder artifact or a registered app."""
        if not isinstance(slug, str) or slug in rules.RESERVED or not rules.SLUG.match(slug):
            return False
        return artifact_store.is_folder(self.ARTEFACTOS, slug) or self.APPS.registered(slug) is not None

    def owner_host(self, label: Any) -> dict | None:
        """`address.owner_host`: the flat host `<user>--<label>.<domain>` the owner's hand-off sends them to (Entrada's
        `GET /ech0/handoff`, app/artifact_handoff_route.py of 0.35.0), or None when `label` is no valid name, the web
        does not reach it at its flat name (`_web_name`), nobody is signed in, or it does not fit one DNS label."""
        if not isinstance(label, str) or rules.slug_error(label) or not self._web_name(label):
            return None
        hostname = self.peers.web_zone()
        host = bridge.flat_host(label, hostname) if hostname else None
        return {"host": host} if host else None

    def review_target(self, name: Any, app: bool = False) -> dict:
        folder = self._artifact_folder(name)
        return {"folder": None if folder is None else str(folder), "publishable": self._artifact_publishable(name),
                "web_name": self._web_name(name)}

    def _origenes_ok(self) -> list[str]:
        """The panel's origins the layer may relay to (Entrada's)."""
        return self.peers.panel_origins()

    def _web_zone(self) -> str | None:
        return self.peers.web_zone()

    # ── rows ───────────────────────────────────────────────────────────────────────────────────────────────────────
    def _with_visibility(self, row: dict, decorated: dict | None = None) -> dict:
        """A folder artifact or app row with its public/private state and its web addresses (nix-publish's)."""
        name = row["name"]
        facts = (decorated or {}).get(name) or self.peers.decorate([name]).get(name) or {}
        row["public"] = facts.get("public") is True
        row["scan"] = facts.get("scan")
        row["web_url"] = facts.get("web_url")
        row["public_address"] = facts.get("public_address") if row["public"] else None
        row["remote_url"] = row["public_address"] if row["public"] else row["web_url"]
        return row

    def _con_urls(self, app: dict, decorated: dict | None = None) -> dict:
        """An app with its addresses and its power: `local_url`, `remote_url`, `approved`, `power`, `auto`,
        `address`, `lan_address`."""
        self._with_visibility(app, decorated)
        name = app["name"]
        app["approved"] = self.APPS.approved_mode(name, approvals_of(self.APPROVALS).digest_of(name)) is not None
        app["power"] = self.KEEPER.state(name)
        app["auto"] = app["approved"] and app["power"] not in ("failed", "held")
        app["local_url"] = f"http://127.0.0.1:{rules.edge_port()}{app['path']}"
        public_url = (self.peers.account() or {}).get("public_url")
        app["public_url"] = f"{public_url}{app['path']}" if app["public"] and isinstance(public_url, str) else None
        app["address"] = self._address(name)
        app["lan_address"] = self._lan_address(name)
        return app

    def _apps_estado(self) -> list[dict]:
        names = [row["name"] for row in self.APPS.list_apps() if isinstance(row.get("name"), str)]
        decorated = self.peers.decorate(names) if names else {}
        return serve_status.listing(self.APPS, lambda row: self._con_urls(row, decorated))

    def app_row(self, name: Any) -> dict | None:
        if not isinstance(name, str) or self.APPS.registered(name) is None:
            return None
        return self._con_urls(RunStatus.from_row(self.APPS.current_state(name)).to_row())

    def _apps_agente(self, body: Any) -> dict:
        """What the AI asks with `serve`, `serve_status` and `serve_remove`. Publishing is not here."""
        return serve_handler.agent_request(self.APPS, self.APPROVALS, body, self._apps_estado, self._con_urls,
                                           self.diario.append)

    # ── the file manager ───────────────────────────────────────────────────────────────────────────────────────────
    def _mostrar_en_carpeta(self, path: Path) -> str | None:
        """Show `path` in this computer's file manager. None when it worked, else "no pude: <why>". Under
        `ECH0_NO_DESKTOP=1` (the tests and the checks, SEAMS.md 16:41) it answers as if shown and shows nothing."""
        from ech0_plugin.platform import desktop

        path = Path(path)
        if not desktop.allowed():
            return None
        try:
            if sys.platform == "darwin":
                for command in (["open", "-R", str(path)], ["open", "-b", "com.apple.finder"]):
                    done = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.PIPE, timeout=10, check=False)
                    if done.returncode != 0:
                        said = (done.stderr or b"").decode("utf-8", "replace").strip()
                        raise OSError(said or f"{command[0]} {command[1]} exited {done.returncode}")
            else:
                folder = path if path.is_dir() else path.parent
                if sys.platform.startswith("win"):
                    command = ["explorer", "/select," + str(path)]
                else:
                    tool = opener.command()
                    if tool is None:
                        return f"no pude: esta computadora no tiene pantalla donde abrir la carpeta; está en {folder}"
                    command = [*tool, str(folder)]
                opener.start_for_the_person(command)
        except (OSError, subprocess.TimeoutExpired) as err:
            self.diario.append("panel", f"could not show {path.name} in the file manager: {err}")
            return f"no pude: {err}"
        return None

    # ── start: migration, sweeps, keeper ───────────────────────────────────────────────────────────────────────────
    def migrate(self) -> None:
        """The old artifacts into the store and one artifact type, before any app starts; the old apps' public flags
        into nix-publish's registry. A failure is logged and the plugin starts anyway."""
        from .adapters import migration

        try:
            migration.migrate(self.RAIZ, Path.home(), log=lambda m: self.diario.append("artifacts", m),
                              owner=self.peers.owner_slug(), visibility=self.peers.publications())
        except (OSError, ValueError) as err:
            self.diario.append("artifacts", f"the artifact migration failed: {err}")

    def sweep_history(self) -> None:
        """Every folder artifact keeps its own git (Hector, 18-dic-2026): one with no `.git` (made by hand, or copied
        in) gets its history now, one commit of what it holds (artifact_store.start_history). A store package is the
        store's (read-only here) and is left as it is. Once migration v2 is `finished`, so nothing is folded twice. A
        failure is logged per artifact and the plugin starts anyway."""
        from .adapters import migration

        try:
            if migration.v2_status(self.RAIZ) != "finished" or not self.ARTEFACTOS.is_dir():
                return
            names = sorted(p.name for p in self.ARTEFACTOS.iterdir())
        except (OSError, ValueError) as err:
            self.diario.append("artifacts", f"the history sweep failed: {err}")
            return
        for slug in names:
            if not artifact_store.is_folder(self.ARTEFACTOS, slug) or os.path.lexists(self.ARTEFACTOS / slug / ".git"):
                continue
            if artifact_store.store_package_error(self.ARTEFACTOS, slug):
                continue
            try:
                artifact_store.start_history(self.ARTEFACTOS, slug, HISTORY_START)
                self.diario.append("artifacts", f"{slug} has its own history now")
            except (OSError, ValueError) as err:
                self.diario.append("artifacts", f"{slug} has no history yet: {err}")

    def sweep_visibility(self) -> None:
        """Forget every public/private entry whose artifact is gone (once migration v2 is `finished`), so a new
        artifact of that name never inherits it: nix-publish's `publications.sweep` with every name that exists."""
        from .adapters import migration

        try:
            if migration.v2_status(self.RAIZ) != "finished":
                return
            existing = sorted({a["name"] for a in _folders(self.ARTEFACTOS)} | {row['name'] for row in self.APPS.list_apps() if isinstance(row.get('name'), str)})
            gone = self.peers.sweep(existing)
            if gone:
                self.diario.append("artifacts", f"visibility entries of deleted artifacts forgotten: {', '.join(gone)[:400]}")
        except (OSError, ValueError) as err:
            self.diario.append("artifacts", f"the visibility sweep failed: {err}")

    def publications_ready(self) -> None:
        """nix-publish appeared after setup (SEAMS.md 14:00: a start's work that needed it runs when it comes): the
        migration again while v2 is not `finished` (it is idempotent and takes its own lock; nothing of the person's
        is written twice), then the visibility sweep. Off the directory's thread."""
        from .adapters import migration

        def work() -> None:
            try:
                status = migration.v2_status(self.RAIZ)
            except (OSError, ValueError):
                status = None
            if status not in ("finished", "rolled_back"):
                self.migrate()
            self.sweep_visibility()

        threading.Thread(target=work, daemon=True, name="artifacts-publications-ready").start()

    def sweep_power(self) -> None:
        power.forget_gone(self.APPS, self.APPROVALS, self.diario.append)

    def start_keeper(self) -> None:
        power.start_keeper(self.KEEPER, self.sweep_power, self.KEEPER_STOP, self.diario.append)

    def wake(self, label: str, viewer: str, tier: Any) -> bool:
        return power.wake_on_open(self.KEEPER, label, viewer, tier, self.peers.is_public, self.diario.append)

    def stop(self) -> None:
        """The plugin stops: no power mode starts anything from now on, every app stops, the edge and the LAN names
        close."""
        self.KEEPER_STOP.set()
        try:
            self.APPS.stop_all()
        finally:
            if self.RESPONDER is not None:
                self.RESPONDER.stop()
                self.RESPONDER = None
            if self.PROXY is not None:
                self.PROXY.stop()
            self.close()


def _folders(root: Path) -> list[dict]:
    from .adapters.git import folders

    try:
        return folders.list_folders(root)
    except OSError:
        return []
