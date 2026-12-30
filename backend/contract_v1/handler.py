"""contract_v1: artifacts as the provider of the `nix.artifacts` contract, version 1 (its connector.json).

One function per operation, each the body the panel's route had (the same handler calls, the same journal line),
returning plain JSON values in the panel's own shapes. The runtime (`rt`) is the engine (engine.py: the folders, the
addresses, the presenter, the journal) with the owner's organization; the public/private state is nix-publish's,
through `rt.peers`. A name that is not there is a LookupError with the panel's text (`invalid` on the wire); the
context's other errors pass through.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..adapters import exports
from ..adapters.git import store

from ..adapters.git import folders
from ..domain.model import Busy, NameHeld, NotShowable, RemoveFailed
from ..features.layer import handler as vcp
from ..features.power_modes import handler as power
from ..features.serve import handler as serve
from ..features.serve import status as serve_status
from ..lib import contracts
from ..features.browse import handler as browse
from ..features.create import handler as create
from ..features.delete import handler as delete
from ..features.export import handler as export
from ..features.organize import handler as organize
from ..features.show import handler as show
from ..features.write import handler as write

LOGS_LINES = 200

Operations = dict[str, Callable[..., object]]


def provider(rt: Any) -> Operations:
    """The table of `nix.artifacts` v1, in the order the core has always listed it."""
    ops = {**_artifact_operations(rt), **_group_operations(rt), **_app_operations(rt), **_view_operations(rt),
           **_engine_operations(rt)}
    order = ("artifacts.list", "artifacts.delete", "apps.list", "apps.logs", "artifacts.present", "artifacts.reveal",
             "apps.start", "apps.stop", "apps.set_mode", "apps.reveal", "artifacts.pin", "artifacts.set_group",
             "artifacts.groups.list", "artifacts.groups.create", "artifacts.groups.rename", "artifacts.groups.delete",
             "canvas.get", "apps.remove", "apps.wake", "apps.agent", "view.ask", "view.present", "artifacts.create",
             "artifacts.write", "artifacts.show",
             # Added in 2.0.0, when the engine left the core (seams/artifacts.md).
             "view.limits", "lan.get", "lan.set", "edge.info", "artifacts.review_target", "artifacts.exists",
             "apps.row", "store.slug_error", "store.import_package", "store.remove_package", "store.committed_files",
             "address.owner_host",
             # 2.7.2: the Share card folds a loose file by itself before it goes public (Hector, 21-dec-2026).
             "artifacts.fold")
    return {name: ops[name] for name in order}


def _names(rt: Any) -> list[str]:
    return [a.name for a in browse.list_artifacts(rt.ARTEFACTOS)]


def _name(raw: object) -> str:
    if not isinstance(raw, str) or not raw:
        raise ValueError("falta el nombre del artifact")
    return raw


def _flag(raw: object, what: str) -> bool:
    if not isinstance(raw, bool):
        raise ValueError(f"{what}: it has to be true or false")  # 0.35.0's words (tests/golden)
    return raw


def _reveal(rt: Any, target: object, missing: str) -> dict:
    if target is None:
        raise LookupError(missing)
    failure = rt._mostrar_en_carpeta(target)
    if failure:
        raise contracts.refused(failure, 500)
    return {"ok": True}


def _artifact_operations(rt: Any) -> Operations:
    def artifacts_list() -> list[dict]:
        # Every artifact; a folder artifact with its addresses and its public/private state. `remote_url` is where
        # the owner opens it away from this computer, never the path form. A loose file has no public address.
        rows = [a.to_dict() for a in browse.list_artifacts(rt.ARTEFACTOS)]
        presented = rt.VCP.presenter()
        folders_ = [a["name"] for a in rows if a.get("kind") == "folder"]
        decorated = rt.peers.decorate(folders_) if folders_ else {}
        for a in rows:
            if a.get("kind") == "folder":
                a["address"] = rt._address(a["name"])
                a["lan_address"] = rt._lan_address(a["name"])
                rt._with_visibility(a, decorated)
                a["presenting"] = a["name"] == presented
        # The owner's order, added inside v1: `pinned` and `group` (a group's id or None), for every row.
        return organize.decorate(rows, organize.snapshot(rt.ORGANIZATION, [r["name"] for r in rows]))

    def artifacts_delete(name: object = "") -> dict:
        name = str(name)
        # ValueError (a store package: only the store's uninstall removes it) passes through.
        try:
            removed = delete.delete_from_panel(rt.ARTEFACTOS, name)
        except OSError as err:
            raise RemoveFailed(str(err)) from err
        if not removed:
            raise LookupError("no existe ese artifact")
        # Its public or private state and its power mode go with it, through the bus (app/http.py). Outside the try
        # above: what drops them raises to the caller, as it did before the bus.
        delete.announce_deletion(name)
        rt.diario.append("panel", f"artifact borrado: {name[:80]}")
        return {"ok": True}

    def artifacts_present(name: object = "", on: object = None) -> dict:
        # POST /artifacts/<name>/present: everyone watching it follows the owner's view; on needs the owner's live view
        # of it (a 409 otherwise) and ends any other presentation, off ends only its own.
        name = str(name)
        if not vcp.is_presentable(rt.ARTEFACTOS, name):
            raise LookupError("no existe ese artifact")
        parsed = _flag(on, "on")
        status, _label = rt.VCP.set_presenter(name, parsed)
        if status != "ok":
            raise contracts.refused("Open it in a tab first, then present it with ECH0.", 409)
        rt.diario.append("panel", f"{name[:80]}: presenter {'on' if parsed else 'off'}")
        return {"name": name, "presenting": rt.VCP.presenter() == name}

    def artifacts_fold(name: object = "") -> dict:
        # A loose file into a folder artifact, so it can go public at its own address: the same fold as POST
        # /artifacts/<name>/fold (migration.fold_loose). The Share card does it by itself when the owner picks «Cualquiera
        # con el enlace» on a loose file (Hector, 21-dec-2026: «¿no se supone que automáticamente sea listo para
        # compartir?»), then publishes the folder; it starts private. Only the owner's click (plugin.py OWNER_CLICK).
        from ..adapters import migration

        name = _name(name)
        if not migration.is_loose_file(rt.ARTEFACTOS, name):
            raise LookupError("no existe ese artifact")
        try:
            folded = migration.fold_loose(rt.RAIZ, name, rt.peers.owner_slug(), visibility=rt.peers.publications())
        except Busy as err:
            raise contracts.refused(str(err), 409) from err
        except OSError as err:
            raise contracts.refused(f"no pude: {err}", 500) from err
        rt.diario.append("panel", f"artifact folded: {name[:80]} into {folded['name']}")
        return {"name": folded["name"], "siblings": list(folded["siblings"])}

    def artifacts_reveal(name: object = "") -> dict:
        # POST /artifacts/<name>/reveal: a folder artifact's folder, or the loose file, in the file manager.
        return _reveal(rt, show.reveal_target(rt.ARTEFACTOS, str(name)), "no existe ese artifact")

    def artifacts_pin(name: object = "", pinned: object = None) -> dict:
        # Pinned artifacts stay on top of the owner's list; metadata only.
        name, pinned = _name(name), _flag(pinned, "pinned")
        organize.pin(rt.ORGANIZATION, _names(rt), name, pinned)
        rt.diario.append("panel", f"{name[:80]}: {'fijado' if pinned else 'ya no está fijado'}")
        return {"name": name, "pinned": pinned}

    def artifacts_set_group(name: object = "", group: object = None) -> dict:
        # Into one group (its id) or out of every group (null); the artifact's files stay where they are.
        name = _name(name)
        if group is not None and not isinstance(group, str):
            raise ValueError("group tiene que ser el id de un grupo o null")
        organize.set_group(rt.ORGANIZATION, _names(rt), name, group)
        rt.diario.append("panel", f"{name[:80]}: {'en un grupo' if group else 'sin grupo'}")
        return {"name": name, "group": group}

    def canvas_get() -> dict:
        # GET /canvas: what the AI last asked the canvas to show (artifacts_show), or {}.
        return show.leer_mostrar(rt.CANVAS_PATH)

    # Added inside v1 (plan-refactor-98 phase 3): what NIX MCP 1.3.1 wrote into this context's files itself. With a
    # page (MCP always hands its own), create leaves byte for byte what MCP made: that page, the manifest and one
    # commit «Create <name>»; without one, ECH0's template as the AI's artifacts_create. A write is one commit even
    # when the file did not change, as MCP's was.
    def artifacts_create(name: object = "", title: object = "", page: object = None, language: object = "es") -> dict:
        name = _name(name)
        # A name a deleted artifact's public or private choice still holds is refused (nix-publish says which).
        try:
            made = create.create_artifact(rt.ARTEFACTOS, name, title, held=rt.peers.holds_entry,
                                          lang="en" if language == "en" else "es",
                                          page=page if isinstance(page, str) and page.strip() else None)
        except NameHeld as err:
            raise contracts.refused(f"the name '{err}' is taken: pick another") from err
        return {"name": made.name, "title": made.title, "commit": made.sha}

    def artifacts_write(name: object = "", path: object = "", content: object = "", message: object = "") -> dict:
        name = _name(name)
        if not isinstance(path, str) or not isinstance(content, str):
            raise ValueError("path and content are text")
        message = message if isinstance(message, str) and message.strip() else f"Write {path}"
        return {"name": name, "path": path, "commit": write.write_one(rt.ARTEFACTOS, name, path, content, message)}

    def artifacts_show(name: object = "") -> dict:
        try:
            located = show.show_in_canvas(rt.ARTEFACTOS, rt.CANVAS_PATH, _name(name))
        except NotShowable as err:
            raise contracts.refused(f"'{err.name}' has nothing the Canvas shows") from err
        if located is None:
            raise LookupError("no existe ese artifact")
        return {"name": located.name}

    return {"artifacts.list": artifacts_list, "artifacts.delete": artifacts_delete,
            "artifacts.present": artifacts_present, "artifacts.reveal": artifacts_reveal, "artifacts.fold": artifacts_fold,
            "artifacts.pin": artifacts_pin, "artifacts.set_group": artifacts_set_group, "canvas.get": canvas_get,
            "artifacts.create": artifacts_create, "artifacts.write": artifacts_write, "artifacts.show": artifacts_show}


def _group_operations(rt: Any) -> Operations:
    def groups_list() -> list[dict]:
        return organize.groups(rt.ORGANIZATION, _names(rt))

    def groups_create(name: object = "") -> dict:
        made = organize.create_group(rt.ORGANIZATION, _names(rt), name)
        rt.diario.append("panel", f"grupo nuevo: {made['name'][:80]}")
        return made

    def groups_rename(id: object = "", name: object = "") -> dict:  # noqa: A002 - the contract's argument
        done = organize.rename_group(rt.ORGANIZATION, _names(rt), id, name)
        rt.diario.append("panel", f"grupo renombrado: {done['name'][:80]}")
        return done

    def groups_delete(id: object = "") -> dict:  # noqa: A002 - the contract's argument
        organize.delete_group(rt.ORGANIZATION, _names(rt), id)
        rt.diario.append("panel", "grupo borrado (sus artifacts siguen)")
        return {"ok": True}

    return {"artifacts.groups.list": groups_list, "artifacts.groups.create": groups_create,
            "artifacts.groups.rename": groups_rename, "artifacts.groups.delete": groups_delete}


def _app_operations(rt: Any) -> Operations:
    def apps_list() -> list[dict]:
        return rt._apps_estado()

    def apps_logs(name: object = "") -> dict:
        name = str(name)
        try:
            return {"name": name, "logs": serve_status.logs(rt.APPS, name, LOGS_LINES)}
        except ValueError as err:
            raise LookupError(str(err)) from err

    def apps_reveal(name: object = "") -> dict:
        # POST /apps/<name>/reveal: an app's folder in the file manager, as an artifact's.
        return _reveal(rt, serve.folder_of(str(name), rt._artifact_folder), "no existe esa app")

    def app_action(name: object, action: str) -> dict:
        # POST /apps/<name>/{start,stop}: the app's row with its addresses (ValueError, a 400, for no such app).
        done = serve.panel_action(rt.APPS, rt.APPROVALS, str(name), action, rt.diario.append)
        return rt._con_urls(done.to_row())

    def apps_set_mode(name: object = "", mode: object = None) -> dict:
        # POST /apps/<name>/mode: always, on_demand or manual (ValueError, a 400, for anything else or no app).
        status = power.change_mode(rt.APPS, rt.APPROVALS, rt.KEEPER, str(name), mode, rt.diario.append)
        return rt._con_urls(status.to_row())

    def apps_remove(name: object = "") -> dict:
        # POST /apps/<name>/remove: the app leaves the list with its log (ValueError, a 400, for no such app).
        serve.panel_action(rt.APPS, rt.APPROVALS, str(name), "remove", rt.diario.append)
        return {"ok": True}

    def apps_wake(name: object = "") -> dict:
        # POST /apps/<name>/wake: starts an app its approved mode lets the owner start (the canvas's open).
        status, woken = power.wake(rt.APPS, rt.KEEPER, str(name))
        return {**rt._con_urls(status.to_row()), "woken": woken}

    def apps_agent(request: object = None) -> dict:
        # POST /apps/agent (MACHINE_ONLY): the AI's serve, serve_status and serve_remove; publishing is not here.
        return rt._apps_agente(request)

    return {"apps.list": apps_list, "apps.logs": apps_logs,
            "apps.start": lambda name="": app_action(name, "start"), "apps.stop": lambda name="": app_action(name, "stop"),
            "apps.set_mode": apps_set_mode, "apps.reveal": apps_reveal, "apps.remove": apps_remove,
            "apps.wake": apps_wake, "apps.agent": apps_agent}


def _view_operations(rt: Any) -> Operations:
    def view_ask(request: object = None) -> dict:
        # POST /vcp/ask (MACHINE_ONLY): the owner's active view is asked to see or to do, up to vcp.ASK_WAIT_S. A "do"
        # reaches only vcp.go_origins of the active view: the panel's origins, the folder artifacts, the view's own.
        parsed = vcp.parse_ask(request)
        if isinstance(parsed, str):
            raise contracts.refused(parsed, 400)
        panel = sorted(rt._origenes_ok())
        zone = rt._web_zone()
        slugs = [row["name"] for row in folders.list_folders(rt.ARTEFACTOS)] if parsed["kind"] == "do" else []
        status, answer = rt.VCP.ask(parsed, origins=lambda active: vcp.go_origins(
            active["tier"], active["host"], panel, zone, slugs))
        if status == "refused":
            text = answer["reason"]
        else:
            text = vcp.present(answer) if answer is not None else None
        return {"status": status, "text": text}

    def view_present(request: object = None) -> dict:
        # POST /vcp/present (MACHINE_ONLY): presenter mode on or off by voice; the body is exactly {"on": true|false}.
        on = vcp.parse_presenter(request)
        if isinstance(on, str):
            raise contracts.refused(on, 400)
        status, label = rt.VCP.presenter_of_active(on)
        if status == "ok":
            text = vcp.PRESENTING.format(label=label) if on else vcp.STOPPED
        elif status == "refused":
            text = vcp.REFUSALS["presenter"]
        else:
            text = None
        rt.diario.append("vcp", f"presenter {'on' if on else 'off'} by voice: {status}")
        return {"status": status, "text": text}

    return {"view.ask": view_ask, "view.present": view_present}


def _engine_operations(rt: Any) -> Operations:
    """What other plugins called in the core's process before 2.0.0: the ECH0 view's limits (nix-ui's ech0_view), the
    LAN switch (was ech0.system), the edge's address, what nix-publish reads of an artifact, and the store's
    packages (nix-marketplace, plugin-maker). Bytes never travel as JSON: a clean export is a folder on disk."""

    def view_limits() -> dict:
        return {"ops": list(vcp.OPS), "directions": list(vcp.DIRECTIONS), "type_max": vcp.TYPE_MAX}

    def lan_get() -> dict:
        return rt._lan_state()

    def lan_set(on: object = None) -> dict:
        return rt.lan_set(on)

    def edge_info() -> dict:
        return rt.edge_info()

    def review_target(name: object = "", app: object = False) -> dict:
        return rt.review_target(_name(name), app=bool(app))

    def exists(names: object = None) -> dict:
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            raise ValueError("names tiene que ser una lista de nombres")
        return {"folders": [n for n in names if store.is_folder(rt.ARTEFACTOS, n)]}

    def owner_host(label: object = "") -> dict | None:
        return rt.owner_host(label)

    def apps_row(name: object = "") -> dict | None:
        return rt.app_row(_name(name))

    def slug_error(name: object = "", owner: object = None) -> dict:
        error = store.slug_error(name, owner if isinstance(owner, str) and owner else None)
        if not error and isinstance(name, str) and os.path.lexists(rt.ARTEFACTOS / name):
            error = f"an artifact called {name} already exists on this computer"
        return {"error": error or None}

    def import_package(name: object = "", source: object = "", manifest: object = None, author: object = "",
                       message: object = "") -> dict:
        if not isinstance(source, str) or not os.path.isabs(source) or not os.path.isdir(source):
            raise ValueError("source tiene que ser la ruta completa de una carpeta")
        if not isinstance(manifest, dict) or not isinstance(author, str) or not isinstance(message, str):
            raise ValueError("manifest, author y message hacen falta")
        rt.ARTEFACTOS.mkdir(parents=True, exist_ok=True)
        sha = store.import_package(rt.ARTEFACTOS, name, Path(source), manifest, author, message)
        rt.diario.append("artifacts", f"store package installed as an artifact: {str(name)[:80]}")
        return {"commit": sha}

    def remove_package(name: object = "") -> dict:
        removed = store.remove_package(rt.ARTEFACTOS, name)
        if removed:
            delete.announce_deletion(str(name))
        return {"removed": bool(removed)}

    def committed_files(name: object = "", files_max: object = 0, bytes_max: object = 0) -> dict:
        if not isinstance(files_max, int) or not isinstance(bytes_max, int) or files_max <= 0 or bytes_max <= 0:
            raise ValueError("files_max y bytes_max tienen que ser enteros positivos")
        # The copy leaves ECH0: the Graphite it uses goes inside it, frozen (2.12.0, features/export).
        manifest, files = export.committed_files(rt.ARTEFACTOS, name, files_max, bytes_max)
        folder = exports.write(rt.exports_dir, files)
        return {"manifest": manifest, "folder": str(folder), "files": sorted(files)}

    return {"view.limits": view_limits, "lan.get": lan_get, "lan.set": lan_set, "edge.info": edge_info,
            "artifacts.review_target": review_target, "artifacts.exists": exists, "apps.row": apps_row,
            "store.slug_error": slug_error, "store.import_package": import_package,
            "store.remove_package": remove_package, "store.committed_files": committed_files,
            "address.owner_host": owner_host}
