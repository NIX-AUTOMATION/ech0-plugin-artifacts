"""The one-time moves of the old artifacts into the artifact store.

Two migrations run in order under one lock at every panel start (`migrate`):
the first (v1, below) moved the old apps and pages into the store; v2 then
makes every artifact one type, a folder with `artifact.json`: each app of
apps.json gets its start in a manifest, every loose file is folded into a
folder, and apps.json and publicados.json retire into
`artifacts-migration/v2/backup/` (`migrate`'s docstring has every step).
v2 keeps a record (`artifacts-migration/v2/record.json`) and a rollback
(`rollback_v2`, also `python -m backend
rollback-v2`: exit 0 restored, 1 conflicts, the lock held or the panel
running, 2 no v2 record or bad arguments). Until its first step is done no
manifest's run keys are trusted (`run_keys_vetted`, apps.AppManager). This
module is the only code that reads apps.json and publicados.json.

v1, in detail:

Before the store (artifact_store.py) an "artifact" lived in several places:
apps under `artefactos/<name>` or anywhere on disk (apps.json cwds), a few
known folders, and loose HTML files in `artifacts/`. `migrate_v1` turns each
into a folder artifact at `artifacts/<slug>` (manifest, git repo, a first
commit "Import <name>") so there is one artifacts folder.

It runs at every panel start and is idempotent:
- a record (`artifacts-migration/record.json`) says what it did; once it is
  `finished`, a run returns at once and writes nothing;
- each item is copied into `artifacts-migration/staging/<slug>`, committed
  there and only then renamed into the store, so a crash never leaves half
  an artifact in it, and a rerun completes what the record says was placed;
- nothing of the user's is deleted: an original inside the app data folder
  is renamed into `artifacts-migration/backup/<its path>` after its copy is
  committed, and a folder outside it (e.g. `~/Programming/...`) is copied and
  left as it was; a source that is a git repo keeps its history;
- anything it cannot import safely (a symlink or special file inside, a
  name git refuses anywhere below its top: a nested `.git` in any case or
  spelling, `git~1`, see `artifact_store.git_path_error`; too big, a foreign
  `artifact.json`, an app name already taken or reserved) is skipped with its reason and left
  where it is;
- an unreadable apps.json blocks the whole run (status `blocked`): nothing
  is written, and the next start tries again.

apps.json follows: each migrated app's cwd points into the store, and two
apps are renamed to the names their custom tools call (`RENAMES`).

The user's own data follows where it can: a folder moved out of the app
data folder has its absolute path rewritten in its own JSON files (one
commit "Point paths at the artifact folder"); any other mention of a moved
folder (another file type, another artifact, a custom tool) is only listed
in the record's `mentions`. A loose page a custom tool names, or one that
reads a sibling file of the artifacts folder, stays loose.
"""

from __future__ import annotations

import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

from ech0_plugin.platform import portable
from ..domain.model import Busy
from .git import store as artifact_store
from ..domain import rules as artifact_rules
from .files import loose_files as artifacts
from . import publications_binding as publishing
from .migration_v1 import (  # noqa: F401 — moved to migration_v1.py; still read from here
    EXTRAS,
    FIXUPS,
    ITEM_ERRORS,
    LEGACY,
    LINKS,
    LOCK,
    RECORD,
    REGISTRY,
    RENAMES,
    REPOINT_MESSAGE,
    STORE,
    TOOLS,
    WORK,
    _AFTER,
    _BEFORE,
    _CONTROL,
    _LINK,
    _LOOSE,
    _Run,
    _backup_of,
    _files,
    _git_top,
    _has_commits,
    _imported,
    _inventory,
    _item,
    _json_forms,
    _links,
    _load_record,
    _lock,
    _log_v1,
    _loose,
    _manifest_error,
    _mentions_path,
    _named_by_tools,
    _overrides,
    _read_registry,
    _repointed,
    _resolve,
    _save_record,
    _skip,
    _strings,
    _title,
    _token,
    _within,
    migrate_v1,
    slug_for,
)
from .migration_rollback import (  # noqa: F401 — moved to migration_rollback.py; still read from here
    POINTER_MESSAGE,
    UNDO_MESSAGE,
    UNDO_STRIP_MESSAGE,
    V2,
    _committed,
    _restore,
    _trash_created,
    _undo_manifest,
    _v2,
    _write_atomic,
    rollback_v2,
)


# ── v2: one artifact type ───────────────────────────────────────────────────

START_MESSAGE = "Record how it starts"
STRIP_MESSAGE = "Drop run keys no app registered"
_TEXT_LIMIT = 4 * 1024 * 1024  # bytes of a loose file read to find the siblings it names


def _v2_backup(raiz: Path, path: Path) -> Path:
    return _v2(raiz) / "backup" / path.relative_to(raiz)


def _rename_free(src: Path, dest: Path) -> None:
    """Rename `src` to `dest`, refusing (FileExistsError) when `dest` is taken."""
    if os.path.lexists(dest):
        raise FileExistsError(f"{dest.name} is already in the way")
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.rename(src, dest)


def _loose_names(store: Path) -> list[str]:
    """Every loose file the old listing showed: a name `artifacts.NOMBRE`
    accepts with an `artifacts.TIPOS` suffix, a regular file or a symlink."""
    if not store.is_dir():
        return []
    out = []
    for path in sorted(store.iterdir()):
        if not artifacts.NOMBRE.match(path.name) or path.suffix.lower() not in artifact_rules.TIPOS:
            continue
        if path.is_symlink() or path.is_file():
            out.append(path.name)
    return out


def _siblings(store: Path, name: str, candidates: list[str], target: str) -> list[str]:
    """The other loose files `name`'s text names as a whole token: they are
    copied into its folder so the page still finds them. A name that would
    land on the page itself or on the manifest is left out."""
    try:
        with open(store / name, "rb") as f:
            text = f.read(_TEXT_LIMIT).decode("utf-8", "replace")
    except OSError:
        return []
    blocked = {artifact_store._fold(target), artifact_store._fold(artifact_store.MANIFEST)}
    return [n for n in candidates if n != name and artifact_store._fold(n) not in blocked
            and not (store / n).is_symlink() and (store / n).is_file() and _token(n, text)]


def _loose_manifest(slug: str, name: str, target: str) -> dict:
    """A folded file's manifest: static always (a loose `package.json` is
    data, not a node app), with its file as the entry when the canvas shows
    that type."""
    manifest = {"name": slug, "title": _title(name), "runtime": "static"}
    if Path(target).suffix.lower() in artifact_rules.VISIBLES:
        manifest["entry"] = target
    return manifest


def _stage_loose(staging: Path, store: Path, item: dict) -> None:
    """A fresh staging folder for a loose file: the file under its target
    name, the siblings it names, its own manifest written over anything of
    that name (a loose file never brings its run keys in), and one
    commit."""
    if os.path.lexists(staging):
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    shutil.copy2(store / item["name"], staging / item["target"])
    for sibling in item["siblings"]:
        shutil.copy2(store / sibling, staging / sibling)
    artifact_store.write_manifest(staging, item["manifest"])
    artifact_store.import_folder(staging, item["manifest"], item["message"])


def _is_manifest_name(name: str) -> bool:
    """Whether `name` is the manifest's file name, the way APFS compares names."""
    return artifact_store._fold(name) == artifact_store._fold(artifact_store.MANIFEST)


def _without_run_keys(manifest: dict) -> dict:
    return {k: v for k, v in manifest.items() if k not in artifact_store.RUN_KEYS}


def _made(record: dict) -> set[str]:
    """The slugs of the apps v2 turns into folder artifacts."""
    return {i["slug"] for i in record["apps"] if i["kind"] in ("amend", "import", "pointer")}


class _RunV2:
    """Migration v2: every app of apps.json and every loose file becomes a
    folder artifact, and the two registries retire (see `migrate`)."""

    def __init__(self, raiz: Path, owner: str | None, visibility) -> None:
        self.raiz, self.owner, self.visibility = raiz, owner, visibility
        self.store = raiz / STORE
        self.work = _v2(raiz)
        self.staging = self.work / "staging"
        self.record_path = self.work / RECORD
        self.record: dict = {}

    def save(self) -> None:
        _save_record(self.record_path, self.record)

    # ── the inventory, once ──
    def _taken(self) -> set[str]:
        planned = [i["slug"] for i in self.record["apps"] + self.record["loose"] if i.get("slug")]
        return {*os.listdir(self.store), *planned}

    def _free(self, slug: str) -> bool:
        return artifact_store._fold(slug) not in {artifact_store._fold(t) for t in self._taken()}

    def _app(self, name, entry) -> dict:
        item = {"name": name, "kind": None, "slug": None, "cwd": None, "source": None, "additions": None,
                "keep": None, "port_dropped": None, "original": None, "manifest": None, "backup": None,
                "state": "new", "result": None, "reason": None}
        skip = {**item, "kind": "skip", "result": "skipped", "state": "done"}
        if not isinstance(entry, dict):
            return {**skip, "reason": f"app '{name}': its entry is not an object"}
        item["keep"] = entry.get("keep")
        command, cwd = entry.get("command"), entry.get("cwd")
        if not isinstance(command, str) or not command.strip():
            return {**skip, "reason": f"app '{name}': it has no command"}
        if not isinstance(cwd, str) or not cwd:
            return {**skip, "reason": f"app '{name}': it has no folder"}
        error = artifact_store.slug_error(name)
        if error:
            return {**skip, "reason": f"app '{name}': {error}"}
        src = Path(os.path.abspath(os.path.expanduser(cwd)))
        item["source"] = str(src)
        if not src.is_dir():
            return {**skip, "source": str(src), "reason": f"app '{name}': its folder does not exist"}
        additions = {"start": artifact_store.start_from_command(command)}
        port = entry.get("port")
        if port is not None and artifact_store.port_error(port) is None:
            additions["port"] = port
        elif port is not None:
            item["port_dropped"] = port
        if entry.get("strip_prefix") is True:
            additions["strip_prefix"] = True
        top = None
        if _within(src, self.store) and src != self.store:
            top = self.store / src.relative_to(self.store).parts[0]
        if top is not None and top.name == name and not top.is_symlink():
            sub = src.relative_to(top).as_posix()
            if sub != ".":
                additions["cwd"] = sub
            # A folder artifact with a history gets a manifest commit; one
            # with no `.git`, or a `.git` with no commit, is imported.
            amend = artifact_store.is_folder(self.store, name) and (top / ".git").is_dir() and _has_commits(top)
            kind = "amend" if amend else "import"
            return {**item, "kind": kind, "slug": name, "additions": additions,
                    "backup": str(_v2_backup(self.raiz, top)) if kind == "import" else None}
        if not self._free(name):
            return {**skip, "source": str(src), "reason": f"app '{name}': the name '{name}' is taken"}
        additions["cwd"] = str(src)
        return {**item, "kind": "pointer", "slug": name, "additions": additions}

    def _loose(self, name: str, links: dict[str, str], candidates: list[str]) -> dict:
        path = self.store / name
        item = {"name": name, "kind": None, "slug": None, "target": None, "siblings": [], "manifest": None,
                "message": f"Fold {name}", "link": None, "link_lost": None, "visibility": None, "backup": None,
                "state": "new", "result": None, "reason": None}
        if _is_manifest_name(name):
            # Folded, it would be the folder's manifest, run keys and all.
            return {**item, "kind": "skip", "result": "skipped", "state": "done",
                    "reason": "its name is the manifest's: it stays loose"}
        if path.is_symlink():
            return {**item, "kind": "skip", "result": "skipped", "state": "done", "reason": "the file is a symlink"}
        tool = _named_by_tools(self.raiz, name)
        if tool is not None:
            return {**item, "kind": "skip", "result": "skipped", "state": "done",
                    "reason": f"the custom tool '{tool}' names it: it stays loose"}
        backup = str(_v2_backup(self.raiz, path))
        for fixup in FIXUPS:
            copy = self.store / fixup["slug"] / fixup["page"]
            if (name == fixup["page"] and copy.is_file() and not copy.is_symlink()
                    and copy.read_bytes() == path.read_bytes()):
                return {**item, "kind": "backup", "slug": fixup["slug"], "backup": backup,
                        "reason": f"the same bytes are in {fixup['slug']}/{fixup['page']}"}
        link = next((k for k, v in sorted(links.items()) if v == name), None)
        slug = None
        if link is not None:
            error = artifact_store.slug_error(link, self.owner)
            if error is None and not self._free(link):
                error = f"the name '{link}' is taken"
            if error is None:
                slug = link
            else:
                item["link_lost"] = f"/p/{link} cannot become its name: {error}"
        if slug is None:
            slug = slug_for(Path(name).stem, self._taken(), self.owner)
        target = "index.html" if path.suffix.lower() in _LOOSE else name
        siblings = _siblings(self.store, name, candidates, target)
        if link is not None and siblings:
            # A copied sibling would go public with the page: never on its own.
            item["visibility"] = f"kept private: siblings {', '.join(siblings)}"
        return {**item, "kind": "fold", "slug": slug, "target": target, "link": link, "backup": backup,
                "siblings": siblings, "manifest": _loose_manifest(slug, name, target)}

    def _inventory(self, registry: dict) -> None:
        self.record = {"version": 2, "status": "incomplete", "finished": False, "apps": [], "loose": [],
                       "run_keys": {"state": "planned", "items": []},
                       "visibility": {"dropped": None, "leftovers_done": False, "flags_done": False,
                                      "flags_planned": None, "marker_ours": False, "links_planned": [],
                                      "adopted": []},
                       "canvas": [], "registries": []}
        for name in sorted(registry):
            self.record["apps"].append(self._app(name, registry[name]))
        links = _links(self.raiz)
        names = _loose_names(self.store)
        for name in names:
            self.record["loose"].append(self._loose(name, links, names))
        self.record["run_keys"]["items"] = self._strip_plan()

    def _strip_plan(self) -> list[dict]:
        """Every folder artifact of the store with a `.git` whose valid
        manifest holds a run key, but the ones an app amends: no app
        vouches for those keys (older versions let the agent write them)."""
        amended = {i["slug"] for i in self.record["apps"] if i["kind"] == "amend"}
        items = []
        for name in sorted(os.listdir(self.store)):
            folder = self.store / name
            if name in amended or not artifact_store.is_folder(self.store, name) or not (folder / ".git").is_dir():
                continue
            manifest, _error = artifact_store.read_manifest(folder)
            if manifest is None or not artifact_store._run_keys(manifest):
                continue
            items.append({"slug": name, "original": portable.read_utf8(folder / artifact_store.MANIFEST),
                          "stripped": artifact_store.manifest_text(_without_run_keys(manifest)),
                          "state": "new", "result": None, "reason": None})
        return items

    # ── step 0: run keys no app vouches for ──
    def _strip_one(self, item: dict) -> None:
        if artifact_store.is_folder(self.store, item["slug"]) and (self.store / item["slug"] / ".git").is_dir():
            artifact_store.write(self.store, item["slug"],
                                 [{"path": artifact_store.MANIFEST, "content": item["stripped"]}], STRIP_MESSAGE,
                                 allow_run_keys=True)
            item["result"] = "stripped"
        else:
            item["result"] = "gone"
        item["state"] = "done"
        self.save()

    def _strip(self) -> bool:
        keys = self.record["run_keys"]
        if keys["state"] == "done":
            return True
        ok = True
        for item in keys["items"]:
            if item["state"] != "done":
                item["result"] = None
                ok = self._guard(item, self._strip_one) and ok
        if ok:
            keys["state"] = "done"
            self.save()
        return ok

    # ── step 1a: entries of artifacts that are gone ──
    def _leftovers(self) -> bool:
        """Drop every visibility entry whose name is neither a folder
        artifact of the store nor an app v2 makes one: a new artifact of
        that name would inherit it. The entries go into the record first."""
        vis = self.record["visibility"]
        if vis["leftovers_done"]:
            return True
        if vis["dropped"] is None:
            known = self.visibility.known()
            if known is None:
                return False
            keep = {n for n in os.listdir(self.store) if artifact_store.is_folder(self.store, n)}
            entries = self.visibility.entries(sorted(n for n in known[0] if n not in keep | _made(self.record)))
            if entries is None:
                return False
            vis["dropped"] = entries
            self.save()
        if not self.visibility.drop(sorted(vis["dropped"])):
            return False
        known = self.visibility.known()
        if known is None:
            return False
        vis["links_planned"] = sorted(
            i["slug"] for i in self.record["loose"] if i["kind"] == "fold" and i["link"] is not None
            and not i["siblings"] and i["slug"] not in known[0])
        vis["leftovers_done"] = True
        self.save()
        return True

    # ── step 1: the old apps' public flags ──
    def _flags(self, registry: dict) -> bool:
        vis = self.record["visibility"]
        if vis["flags_done"]:
            return True
        if vis["flags_planned"] is None:
            known = self.visibility.known()
            if known is None:
                return False
            names, marked = known
            vis["marker_ours"] = not marked
            made = _made(self.record)
            vis["flags_planned"] = [] if marked else sorted(
                n for n, e in registry.items() if isinstance(n, str) and artifact_store.NOMBRE.match(n)
                and isinstance(e, dict) and e.get("public") is True and n not in names and n in made)
            self.save()
        if self.visibility.adopt_public(vis["flags_planned"], mark_flags=True) is None:
            return False
        vis["adopted"] = sorted({*vis["adopted"], *vis["flags_planned"]})
        vis["flags_done"] = True
        self.save()
        return True

    # ── step 2: the apps ──
    def _amend(self, item: dict) -> None:
        folder = self.store / item["slug"]
        if item["original"] is None:
            manifest, error = artifact_store.read_manifest(folder)
            if manifest is None:
                item.update(result="skipped", state="done", reason=f"its artifact.json is not valid: {error}")
                self.save()
                return
            wanted = {**_without_run_keys(manifest), **item["additions"]}
            item["original"] = portable.read_utf8(folder / artifact_store.MANIFEST)
            item["manifest"] = artifact_store.manifest_text(wanted)
            item["state"] = "amending"
            self.save()
        artifact_store.write(self.store, item["slug"],
                             [{"path": artifact_store.MANIFEST, "content": item["manifest"]}], START_MESSAGE,
                             allow_run_keys=True)
        item.update(result="amended", state="done")
        self.save()

    def _pointer(self, item: dict) -> None:
        dest = self.store / item["slug"]
        if not _committed(dest, POINTER_MESSAGE):
            staged = self.staging / item["slug"]
            if not _committed(staged, POINTER_MESSAGE):
                if os.path.lexists(staged):
                    shutil.rmtree(staged)
                manifest = {"name": item["slug"], "title": _title(item["name"]), **item["additions"]}
                artifact_store.create_bare(self.staging, item["slug"], manifest, POINTER_MESSAGE, allow_run_keys=True)
            item["state"] = "placing"
            self.save()
            _rename_free(staged, dest)
        item.update(result="pointer", state="done")
        self.save()

    def _import(self, item: dict) -> None:
        message = f"Import {item['name']}"
        dest = self.store / item["slug"]
        backup = Path(item["backup"])
        if not _committed(dest, message):
            staged = self.staging / item["slug"]
            if not _committed(staged, message):
                if not dest.is_dir() or dest.is_symlink():
                    raise FileNotFoundError("its folder is gone and nothing is staged")
                has_repo = (dest / ".git").is_dir() and _has_commits(dest)
                reason = artifact_store.scan_error(dest, skip_top_git=not has_repo)
                own = None
                if reason is None and os.path.lexists(dest / artifact_store.MANIFEST):
                    error = _manifest_error(dest / artifact_store.MANIFEST, item["slug"])
                    if error:
                        reason = f"its artifact.json is not a manifest for '{item['slug']}': {error}"
                    else:
                        own = json.loads(portable.read_utf8(dest / artifact_store.MANIFEST))
                if reason:
                    item.update(result="skipped", state="done", reason=reason)
                    self.save()
                    return
                if os.path.lexists(staged):
                    shutil.rmtree(staged)
                staged.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(dest, staged, symlinks=True,
                                ignore=None if has_repo else (lambda f, names: [".git"] if f == str(dest) else []))
                if own is not None:
                    # Its own manifest stays, but for run keys no app vouched for.
                    manifest = {**_without_run_keys(own), **item["additions"]}
                    artifact_store.write_manifest(staged, manifest)
                else:
                    manifest = {"name": item["slug"], "title": _title(item["name"]),
                                **_overrides(staged, item["additions"].get("cwd")), **item["additions"]}
                artifact_store.import_folder(staged, manifest, message)
            item["state"] = "placing"
            self.save()
            if os.path.lexists(dest):
                _rename_free(dest, backup)
            _rename_free(staged, dest)
        item.update(result="imported", state="done")
        self.save()

    # ── step 3: the loose files ──
    def _stage(self, item: dict) -> None:
        if _committed(self.store / item["slug"], item["message"]):
            item["state"] = "placed"
        elif not _committed(self.staging / item["slug"], item["message"]):
            _stage_loose(self.staging / item["slug"], self.store, item)
            item["state"] = "staged"
        else:
            item["state"] = "staged"
        self.save()

    def _place(self, item: dict) -> None:
        dest = self.store / item["slug"]
        if not _committed(dest, item["message"]):
            _rename_free(self.staging / item["slug"], dest)
        item["state"] = "placed"
        self.save()

    def _move_original(self, item: dict) -> None:
        src = self.store / item["name"]
        if os.path.lexists(src):
            _rename_free(src, Path(item["backup"]))
        item.update(state="done", result="folded" if item["kind"] == "fold" else "backup")
        self.save()

    def _guard(self, item: dict, step) -> bool:
        """Run one step of one item; a failure is recorded and never stops the others."""
        try:
            step(item)
            return True
        except ITEM_ERRORS as err:  # one broken item never stops the others
            item.update(result="failed", reason=f"{type(err).__name__}: {str(err)[:200]}")
            self.save()
            return False

    def _loose_files(self) -> bool:
        folds = [i for i in self.record["loose"] if i["kind"] == "fold"]
        ok = True
        for item in folds:
            if item["state"] in ("new", "staged"):
                item["result"] = None
                ok = self._guard(item, self._stage) and ok
        for item in folds:
            if item["state"] == "staged":
                ok = self._guard(item, self._place) and ok
        planned = set(self.record["visibility"]["links_planned"])
        placed = sorted(i["slug"] for i in folds if i["state"] in ("placed", "done") and i["slug"] in planned)
        if placed:
            if self.visibility.adopt_public(placed) is None:
                return False
            vis = self.record["visibility"]
            vis["adopted"] = sorted({*vis["adopted"], *placed})
            self.save()
        if not ok:
            # A page that failed may still need a sibling's original: none moves yet.
            return False
        for item in self.record["loose"]:
            if item["kind"] in ("fold", "backup") and item["state"] != "done":
                ok = self._guard(item, self._move_original) and ok
        return ok

    # ── step 4: the canvas ──
    def _canvas_write(self, step: dict) -> None:
        path = self.raiz / "canvas.json"
        try:
            current = path.read_bytes()
        except OSError:
            current = None
        if current != step["after"].encode():
            _write_atomic(path, step["after"].encode())
        step["state"] = "done"
        self.save()

    def _canvas(self) -> None:
        """canvas.json follows a file it shows that moved: one step per run
        that repoints it ({before, after, state}), whatever the apps did."""
        steps = self.record["canvas"]
        if steps and steps[-1]["state"] == "writing":
            self._canvas_write(steps[-1])
        path = self.raiz / "canvas.json"
        try:
            before = path.read_bytes()
            shown = json.loads(before.decode())
        except (OSError, ValueError):
            return
        if not isinstance(shown, dict) or not isinstance(shown.get("show"), str):
            return
        moved = {i["name"]: i["slug"] for i in self.record["loose"]
                 if i["kind"] in ("fold", "backup") and i["state"] == "done"}
        if shown["show"] not in moved:
            return
        after = json.dumps({**shown, "show": moved[shown["show"]]}).encode() + b"\n"
        steps.append({"before": before.decode(), "after": after.decode(), "state": "writing"})
        self.save()
        self._canvas_write(steps[-1])

    # ── step 5: the registries retire ──
    def _registries(self) -> None:
        """Each registry is recorded as `moving` before its rename, so a run
        that dies in between still knows where it went."""
        rows = self.record["registries"]
        for name in (REGISTRY, LINKS):
            src = self.raiz / name
            row = next((r for r in rows if r["name"] == name), None)
            if row is None:
                if not os.path.lexists(src):
                    continue
                row = {"name": name, "backup": str(_v2_backup(self.raiz, src)), "state": "moving"}
                rows.append(row)
                self.save()
            if row["state"] == "moving":
                if os.path.lexists(src):
                    _rename_free(src, Path(row["backup"]))
                row["state"] = "moved"
                self.save()

    def run(self) -> dict:
        previous = _load_record(self.record_path)
        if previous.get("status") == "finished":
            return {**previous, "status": "done"}
        if previous.get("status") == "rolled_back":
            return {**previous, "status": "rolled_back"}
        registry, error = _read_registry(self.raiz / REGISTRY)
        if error:
            return {"status": "blocked", "reason": error}
        self.store.mkdir(parents=True, exist_ok=True)
        self.work.mkdir(parents=True, exist_ok=True)
        if previous.get("version") == 2:
            self.record = previous
        else:
            self._inventory(registry)
            self.save()
        ok = self._strip()
        ok = self._leftovers() and ok
        if self.record["run_keys"]["state"] == "done" and self.record["visibility"]["leftovers_done"]:
            # Nothing new lands before every unvouched run key is gone and
            # every leftover entry is dropped.
            ok = self._flags(registry) and ok
            steps = {"amend": self._amend, "pointer": self._pointer, "import": self._import}
            for item in self.record["apps"]:
                if item["state"] != "done":
                    item["result"] = None
                    ok = self._guard(item, steps[item["kind"]]) and ok
            ok = self._loose_files() and ok
        else:
            ok = False
        try:
            self._canvas()
            if ok:
                self._registries()
        except OSError as err:
            self.record["reason"] = f"{type(err).__name__}: {str(err)[:200]}"
            ok = False
        if os.path.isdir(self.staging) and not os.listdir(self.staging):
            os.rmdir(self.staging)
        self.record.update(status="finished" if ok else "incomplete", finished=ok)
        if ok:
            self.record.pop("reason", None)
        self.save()
        return dict(self.record)


def _log_v2(log, result: dict) -> None:
    if not log or result["status"] in ("done", "rolled_back", "busy"):
        return
    if result["status"] == "blocked":
        log(f"artifacts migration v2 blocked: {result['reason']}; it runs again at the next start")
        return
    rows = result["apps"] + result["loose"]
    counts = {k: sum(1 for i in rows if i.get("result") == k)
              for k in ("amended", "pointer", "imported", "folded", "backup", "skipped", "failed")}
    log("artifacts migration v2: " + ", ".join(f"{n} {k}" for k, n in counts.items())
        + ("" if result["finished"] else "; it runs again at the next start"))


def migrate(raiz: Path, home: Path, log=None, owner: str | None = None, visibility=None) -> dict:
    """Every old artifact into the store, then one artifact type. Under one
    lock: the first migration (`migrate_v1`'s run) while v2 has not started,
    then v2, whatever v1's status. Returns v2's record with a `status` and
    v1's result under `v1` (None once v2 has started), or `{"status":
    "busy"}` (another process holds the lock: nothing written).

    v2 (record `artifacts-migration/v2/record.json`, `version: 2`; backup
    `artifacts-migration/v2/backup/<path below the app data folder>`):
    0. every run key (`artifact_store.RUN_KEYS`) of a store manifest with
       a `.git` that no app of apps.json amends is stripped, one commit
       "Drop run keys no app registered" each, the old and new bytes in
       the record (`run_keys`): older versions let the agent write them.
       Once all are gone (`run_keys.state` is `done`) apps.AppManager trusts
       the manifests (`run_keys_vetted`);
    1. every visibility entry whose name is neither a folder artifact of
       the store nor an app this run makes one is dropped, its entry in
       the record first (`visibility.dropped`): a new artifact of that
       name would inherit it. Nothing below runs before steps 0 and 1
       are done. Then the old apps' `public: true` flags become public in
       `visibility`, only for apps that become folder artifacts (once, the
       `migrated_app_flags` marker; a name already there keeps its
       choice);
    2. each app of apps.json becomes a folder artifact whose manifest says
       how it starts (`start`, `port`, `cwd`, `strip_prefix` only when
       true; `keep` is recorded, never mapped to `mode`; any run key the
       manifest held before is replaced): an app named after its folder
       artifact with a history in the store amends that manifest (one
       commit "Record how it starts"; files the user never committed stay
       so), one named after a plain folder in the store, or a folder
       artifact with no `.git` or no commit, imports it (staged and
       committed first, its own valid manifest kept, the original renamed
       into the backup before the copy goes in), and any other one, a
       folder outside the store included, becomes a pointer
       (`artifact_store.create_bare`, an absolute `cwd`; its folder is
       never written). An app whose folder is gone, whose name is no
       artifact name or is taken, is skipped with its reason;
    3. every loose file (`artifacts.NOMBRE` with an `artifacts.TIPOS`
       suffix) is folded into a folder artifact: a page becomes its
       `index.html`, any other file keeps its name (the entry, when the
       canvas shows its type), the loose files it names are copied in, and
       the original goes to the backup once every fold is in the store. Its
       name is its `/p/` link when that is a free artifact name (else its
       stem, with `link_lost` recorded), and a file that had a link is
       made public (unreviewed: the web gate reviews it first), unless it
       took siblings: then it stays private, recorded as `kept private:
       siblings <names>` (a sibling never goes public on its own). A symlink,
       a file a custom tool names and a file named as the manifest
       (`artifact.json`, any case) stay loose; a loose copy of a page a
       v1 fixup already put into its artifact, byte for byte, goes to the
       backup only;
    4. canvas.json follows a file it shows that moved, after the moves
       of every run, whatever the apps did (one recorded step per run that
       repoints it);
    5. apps.json and publicados.json move to the backup, after every item
       is placed.
    Each step is recorded before and after it writes, so a run that dies
    anywhere completes on the next one, and no byte of the user's is lost.
    One failed item never stops the others: the run is `incomplete`, the
    registries stay, and the next start tries again. Statuses: `done`
    (finished before: nothing written), `rolled_back` (`rollback_v2` ran:
    v2 stays off, nothing written), `blocked` (apps.json cannot be read:
    nothing written), `finished`, `incomplete`. `log` gets one line per
    migration that did something."""
    raiz, home = Path(os.path.abspath(raiz)), Path(os.path.abspath(home))
    raiz.mkdir(parents=True, exist_ok=True)
    if visibility is None:
        visibility = publishing.open_publications(raiz / "visibility.json")
    with _lock(raiz) as held:
        if not held:
            return {"status": "busy"}
        first = None
        if not os.path.lexists(_v2(raiz) / RECORD):
            first = _Run(raiz, home, owner).run()
        result = _RunV2(raiz, owner, visibility).run()
    if first is not None:
        _log_v1(log, first)
    _log_v2(log, result)
    return {**result, "v1": first}


def fold_loose(raiz: Path, name: str, owner: str | None = None, visibility=None) -> dict:
    """Fold one loose file of the store into a folder artifact now (the
    panel does it before a loose file goes public): the same fold as v2's
    step 3, with no link. Returns {"name": its slug, "siblings": the loose
    files copied in with it}: the panel asks the user about them before
    the folder goes public. The new name starts private: its entry in
    `visibility` (the panel's, the one writer), a leftover of a deleted
    artifact, is dropped before the folder lands. The original goes to
    `artifacts-trash` once the folder holds it. Raises Busy (the migration
    lock is held), LookupError (`name` is no loose file), ValueError (a
    custom tool names it, or it is named as a manifest) or OSError
    (visibility.json cannot be read); nothing is written then."""
    raiz = Path(os.path.abspath(raiz))
    store = raiz / STORE
    if visibility is None:
        visibility = publishing.open_publications(raiz / "visibility.json")
    unreadable = "visibility.json cannot be read: nothing was folded"
    with _lock(raiz) as held:
        if not held:
            raise Busy("the artifacts are being migrated: try again in a moment")
        if not isinstance(name, str) or name not in _loose_names(store) or (store / name).is_symlink():
            raise LookupError(f"there is no loose file called '{str(name)[:80]}'")
        if _is_manifest_name(name):
            raise ValueError(f"{name} is named as a folder artifact's manifest: it stays a loose file")
        tool = _named_by_tools(raiz, name)
        if tool is not None:
            raise ValueError(f"the custom tool '{tool}' names {name}: it stays a loose file")
        if visibility.known() is None:
            raise OSError(unreadable)
        slug = slug_for(Path(name).stem, os.listdir(store), owner)
        target = "index.html" if Path(name).suffix.lower() in _LOOSE else name
        item = {"name": name, "target": target, "message": f"Fold {name}",
                "siblings": _siblings(store, name, _loose_names(store), target),
                "manifest": _loose_manifest(slug, name, target)}
        staging = raiz / WORK / "fold" / slug
        try:
            _stage_loose(staging, store, item)
            if not visibility.drop([slug]):
                raise OSError(unreadable)
            _rename_free(staging, store / slug)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        bin_ = raiz / artifact_store.TRASH
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        _rename_free(store / name, bin_ / f"{name}-{stamp}")
    return {"name": slug, "siblings": item["siblings"]}


# ── v2 rollback ─────────────────────────────────────────────────────────────


def run_keys_vetted(raiz: Path) -> bool:
    """Whether apps.AppManager may trust the run keys of the store's manifests:
    migration v2 has a record (`version: 2`) that is not `rolled_back` and
    whose step 0 (`run_keys.state`) is `done`, so every run key no app
    vouched for is gone and the agent can write none (ruling 10). No
    record, an unreadable one, a blocked run (it writes none) or a rollback
    is False (fail closed). Read afresh whenever the record file changes."""
    path = Path(raiz) / WORK / V2 / RECORD
    try:
        info = os.stat(path)
    except OSError:
        return False
    key = (info.st_ino, info.st_size, info.st_mtime_ns)
    kept = _VETTED.get(str(path))
    if kept is not None and kept[0] == key:
        return kept[1]
    record = _load_record(path)
    keys = record.get("run_keys")
    vetted = (record.get("version") == 2 and record.get("status") != "rolled_back"
              and isinstance(keys, dict) and keys.get("state") == "done")
    _VETTED[str(path)] = (key, vetted)
    return vetted


_VETTED: dict[str, tuple] = {}


def v2_status(raiz: Path) -> str | None:
    """The status migration v2's record holds (`finished`, `incomplete`,
    `rolled_back`), or None when there is no readable v2 record."""
    record = _load_record(Path(raiz) / WORK / V2 / RECORD)
    return record.get("status") if record.get("version") == 2 else None


# ── new: which loose files the panel may fold ───────────────────────────────


def is_loose_file(folder: Path, name: str) -> bool:
    """A loose file called `name`, not yet a folder artifact (`POST /artifacts/<name>/fold`)."""
    return not (artifact_store.is_folder(folder, name) or artifacts.resolver(folder, name) is None)

if __name__ == "__main__":
    raise SystemExit(main())
