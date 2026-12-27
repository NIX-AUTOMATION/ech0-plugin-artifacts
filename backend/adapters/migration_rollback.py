"""Undoing migration v2 (`rollback_v2`): what it created goes to the trash, the loose files and manifests come back,
and the record says so. migration.py keeps exporting every name of this module.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from dulwich.errors import NotGitRepository

from ech0_plugin.platform import portable
from .git import store as artifact_store
from .files import loose_files as artifacts
from . import publications_binding as publishing
from .migration_v1 import RECORD, STORE, WORK, _load_record, _lock, _save_record


V2 = "v2"


POINTER_MESSAGE = "Point at the app's folder"
UNDO_MESSAGE = "Undo: record how it starts"


UNDO_STRIP_MESSAGE = "Undo: drop run keys"


def _v2(raiz: Path) -> Path:
    return raiz / WORK / V2


def _committed(folder: Path, message: str) -> bool:
    """Whether `folder` is a folder artifact (named as its folder) whose
    history holds a commit `message`: one this migration made."""
    try:
        log = artifact_store.history(folder.parent, folder.name, limit=artifact_store.HISTORY_MAX)
    except (ValueError, OSError, KeyError, NotGitRepository):
        return False
    return any(c["message"] == message for c in log)


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def _trash_created(store: Path, slug: str, message: str, conflicts: list[str]) -> None:
    if _committed(store / slug, message):
        artifact_store.trash(store, slug)
    elif os.path.lexists(store / slug):
        conflicts.append(f"artifacts/{slug} is no longer the folder the migration made: left as it is")


def _restore(backup: Path, target: Path, conflicts: list[str], raiz: Path) -> None:
    if not os.path.lexists(backup):
        return
    if os.path.lexists(target):
        conflicts.append(f"{target.relative_to(raiz)} exists again: its backup stays at {backup}")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    os.rename(backup, target)


def _undo_manifest(store: Path, slug: str, original: str, written: str, message: str,
                   conflicts: list[str]) -> None:
    """Commit `original` back as the manifest of `slug`, unless it is there
    already or the manifest is no longer what the migration `written`."""
    folder = store / slug
    try:
        current = portable.read_utf8(folder / artifact_store.MANIFEST)
    except (OSError, ValueError):
        # ValueError: not text (not UTF-8, nor the code page on Windows): not what the migration wrote, so it stays.
        current = None
    if current == original:
        return
    if current != written:
        conflicts.append(f"artifacts/{slug}/artifact.json changed since the migration: left as it is")
        return
    artifact_store.write(store, slug, [{"path": artifact_store.MANIFEST, "content": original}], message,
                         allow_run_keys=True)


def rollback_v2(raiz: Path, visibility=None) -> dict:
    """Undo migration v2 from its record, newest step first: the registries
    and every original come back from the backup (a path that exists
    again is reported, never overwritten), canvas.json is written back
    step by step (unless it changed since), each amended manifest gets its
    recorded bytes back in a commit "Undo: record how it starts" and each
    stripped one in a commit "Undo: drop run keys" (unless it changed
    since), each folder the migration made moves to `artifacts-trash`, the
    visibility names it adopted (and its marker) are forgotten, and then
    the leftover entries it dropped come back. The record becomes
    `rolled_back` and v2 stays off. Every file outside the artifacts'
    `.git` folders, `artifacts-trash` and the v2 work folder is then as
    before v2, conflicts aside. After it this version lists no app
    (`run_keys_vetted` is false): only an older version, or v2 again,
    starts them. Only one writer of visibility.json at a time: run it with
    the panel stopped (`main` refuses while the panel answers).
    {"status": "rolled_back" | "conflicts" | "busy" | "no_record",
    "conflicts": [...]}; a second rollback is `rolled_back` again and
    writes nothing."""
    raiz = Path(os.path.abspath(raiz))
    if visibility is None:
        visibility = publishing.open_publications(raiz / "visibility.json")
    store = raiz / STORE
    record_path = _v2(raiz) / RECORD
    if not os.path.lexists(record_path):
        return {"status": "no_record", "conflicts": []}
    with _lock(raiz) as held:
        if not held:
            return {"status": "busy", "conflicts": ["another process holds the migration lock"]}
        record = _load_record(record_path)
        if record.get("version") != 2:
            return {"status": "no_record", "conflicts": []}
        if record.get("status") == "rolled_back":
            return {"status": "rolled_back", "conflicts": []}
        conflicts: list[str] = []
        for row in reversed(record.get("registries", [])):
            _restore(Path(row["backup"]), raiz / row["name"], conflicts, raiz)
        for step in reversed(record.get("canvas") or []):
            path = raiz / "canvas.json"
            try:
                current = path.read_bytes()
            except OSError:
                current = None
            if current == step["after"].encode():
                _write_atomic(path, step["before"].encode())
            elif current != step["before"].encode():
                conflicts.append("canvas.json changed since the migration: left as it is")
                break
        for item in reversed(record.get("loose", [])):
            if item["kind"] == "fold" and item["state"] in ("placed", "done"):
                _trash_created(store, item["slug"], item["message"], conflicts)
            if item["kind"] in ("fold", "backup"):
                _restore(Path(item["backup"]), store / item["name"], conflicts, raiz)
        for item in reversed(record.get("apps", [])):
            if item["kind"] == "amend" and item["original"] is not None:
                _undo_manifest(store, item["slug"], item["original"], item["manifest"], UNDO_MESSAGE, conflicts)
            elif item["kind"] == "pointer" and item["state"] in ("placing", "done"):
                _trash_created(store, item["slug"], POINTER_MESSAGE, conflicts)
            elif item["kind"] == "import" and item["state"] in ("placing", "done"):
                # Before its renames the plain folder is still the original: nothing to undo.
                if _committed(store / item["slug"], f"Import {item['name']}"):
                    artifact_store.trash(store, item["slug"])
                _restore(Path(item["backup"]), store / item["slug"], conflicts, raiz)
        for item in reversed((record.get("run_keys") or {}).get("items", [])):
            if item.get("result") == "stripped":
                _undo_manifest(store, item["slug"], item["original"], item["stripped"], UNDO_STRIP_MESSAGE,
                               conflicts)
        shutil.rmtree(_v2(raiz) / "staging", ignore_errors=True)
        vis = record.get("visibility", {})
        if not visibility.drop(vis.get("adopted", []), unmark_flags=bool(vis.get("marker_ours"))
                               and bool(vis.get("flags_done"))):
            conflicts.append("visibility.json cannot be read: the adopted names stay")
        elif vis.get("dropped") and visibility.restore(vis["dropped"]) is None:
            conflicts.append("visibility.json cannot be read: the dropped entries stay in the record")
        record.update(status="rolled_back", finished=False, conflicts=conflicts)
        _save_record(record_path, record)
    return {"status": "conflicts" if conflicts else "rolled_back", "conflicts": conflicts}
