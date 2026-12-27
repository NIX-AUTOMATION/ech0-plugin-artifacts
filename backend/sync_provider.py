"""Artifacts' side of `nix.sync@1` (Orbit E5): the person's folder artifacts they choose to have on all their devices
(set `artifacts`, item by item, «Solo aquí» by default).

An item is one of the owner's plain folder artifacts (`<home>/artifacts/<slug>/`, with its history and a valid
`artifact.json`). Never an item: a store package's (it is the store's, installed again by the store's own set), an app
or a pointer (a manifest with a run key: what runs on a computer stays on it), a loose file, the trash.

What travels, "as far as cheap": the artifact's files as its last commit names them (every tracked path, read from the
folder, each with its size and SHA-256), moved in pieces by the mover before the change is applied; the receiver
writes them and makes ONE commit «Changed on another of your computers». The git history itself does not travel:
each device keeps its own history, so every version that arrived can still be gone back to on that device. Whether
an artifact is published, its pin and its group stay on each device.

A deletion travels as a move to the trash (restorable there), never as a removal for good. Choosing «Solo aquí» for
an artifact deletes nothing anywhere; choosing «En todas» sends it.

A received version is written all or nothing: every file is first written beside its place (`<name>.nix-sync-tmp`),
then the old files step aside (`<name>.nix-sync-old`), the new ones take their places and the commit is made; any
failure puts every touched path back. A marker in the plugin's data (`nix-sync-applying/<slug>.json`) says an apply is
under way: after a crash, the next scan or apply finishes it (the commit was made) or undoes it (it was not), and
never records a half-written artifact as a local change. An artifact with a file whose name another computer cannot
hold does not travel, and says so.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
from pathlib import Path
from typing import Any, Callable

from dulwich.object_store import iter_tree_contents

from .adapters.git import folders
from .adapters.git import store as git_store
from .domain import rules
from .nix_sync import Adapter, Bad, Item, Journal, Seen, SetSpec
from .nix_sync import engine as sync_engine
from .nix_sync import journal as journals
from .nix_sync.files import FILE_MAX, FILES_MAX, ITEM_MAX, Staging, path_error, sha256_file

SET = "artifacts"
JOURNAL = "nix-sync.db"
STAGING = "nix-sync-staging"
APPLYING = "nix-sync-applying"
TMP, OLD = ".nix-sync-tmp", ".nix-sync-old"
MESSAGE = "Changed on another of your computers · Cambiado en otra de tus computadoras"

WHY = {
    "app": ("Es una app de esta computadora: lo que corre aquí se queda aquí",
            "It is an app of this computer: what runs here stays here"),
    "store": ("Viene de la tienda: se instala desde la tienda en cada computadora",
              "It comes from the store: the store installs it on each computer"),
    "too_large": ("Es demasiado grande para ir a tus otras computadoras",
                  "It is too large to go to your other computers"),
    "no_history": ("No tiene historial todavía", "It has no history yet"),
    "bad_name": ("Tiene un archivo con un nombre que otra computadora no puede guardar: cámbiale el nombre",
                 "It has a file whose name another computer cannot hold: rename it"),
}


def why(code: str) -> dict:
    es, en = WHY[code]
    return {"code": code, "es": es, "en": en}


class ArtifactsSync(Adapter):
    sets = (SetSpec(SET, {"es": "Artefactos", "en": "Artifacts"}, "per_item", 40, default_scope="here", files=True),)

    def __init__(self, root: Path, announce_deleted: Callable[[str], None] = lambda slug: None,
                 work: Path | None = None) -> None:
        self.root = Path(root)
        self.announce_deleted = announce_deleted
        # Where an apply under way is marked: the plugin's data (provide), never the artifacts folder itself.
        self.work = Path(work) if work is not None else self.root.parent / "data" / APPLYING
        self._deleted: list[str] = []
        # {file: (size, mtime_ns, sha256)}: a file's hash is computed again only when its size or time changed.
        self._hashes: dict[str, tuple[int, int, str]] = {}

    HASHES_MAX = 200_000

    def _sha(self, target: Path) -> tuple[int, str]:
        """(size, SHA-256) of a file, from the kept hash while its size and time are the same."""
        st = target.stat()
        key = str(target)
        kept = self._hashes.get(key)
        if kept is not None and kept[:2] == (st.st_size, st.st_mtime_ns):
            return st.st_size, kept[2]
        digest = sha256_file(target)
        after = target.stat()
        if (after.st_size, after.st_mtime_ns) == (st.st_size, st.st_mtime_ns):  # not changed while it was read
            if len(self._hashes) >= self.HASHES_MAX:
                self._hashes.clear()
            self._hashes[key] = (st.st_size, st.st_mtime_ns, digest)
        return st.st_size, digest

    # ---- what is here ---------------------------------------------------------------------------------------------

    def _kind(self, slug: str) -> tuple[str | None, dict | None]:
        """(why it cannot travel, or None; its manifest)."""
        if folders.store_package_error(self.root, slug):
            return "store", None
        folder = self.root / slug
        manifest, error = folders.read_manifest(folder)
        if manifest is None:
            return "app", None
        if any(k in manifest for k in rules.RUN_KEYS):
            return "app", manifest
        if not (folder / ".git").is_dir():
            return "no_history", manifest
        return None, manifest

    def _slugs(self) -> list[str]:
        try:
            names = sorted(p.name for p in self.root.iterdir())
        except OSError:
            return []
        return [n for n in names if n not in rules.RESERVED and folders.is_folder(self.root, n)]

    def _tracked(self, slug: str, names: list | None = None) -> tuple[str | None, list[tuple[str, Path]]]:
        """(the HEAD commit's id, [(path, the file in the folder)]) of the paths the last commit holds as regular
        files; links and submodules never travel. A regular file whose name a path rule refuses is left out and, when
        `names` is given, added to it (such an artifact does not travel: `_stat_hash`)."""
        folder = self.root / slug
        repo = git_store._open(folder)
        try:
            try:
                head = repo.head()
            except KeyError:
                return None, []
            tree = repo[repo[head].tree]
            out = []
            for entry in iter_tree_contents(repo.object_store, tree.id):
                path = entry.path.decode("utf-8", "replace")
                if not stat.S_ISREG(entry.mode):
                    continue
                if path_error(path) or rules.path_error(path):
                    if names is not None:
                        names.append(path)
                    continue
                target = folder / path
                if target.is_symlink() or not target.is_file():
                    continue
                out.append((path, target))
            return head.decode(), out
        finally:
            repo.close()

    def _stat_hash(self, slug: str) -> tuple[str | None, int | None, bool]:
        """A cheap fingerprint of what would travel (HEAD and each file's size and time), its newest time, and
        whether it fits the limits."""
        refused: list[str] = []
        head, files = self._tracked(slug, refused)
        if head is None or refused:
            return None, None, False
        h = hashlib.sha256(head.encode())
        newest, total = 0, 0
        for path, target in files:
            st = target.stat()
            total += st.st_size
            newest = max(newest, st.st_mtime_ns // 1_000_000)
            h.update(f"\0{path}\0{st.st_size}\0{st.st_mtime_ns}".encode())
        fits = len(files) <= FILES_MAX and total <= ITEM_MAX and all(t.stat().st_size <= FILE_MAX for _, t in files)
        return h.hexdigest(), newest or None, fits

    def scan(self, set_id: str):
        self.recover_all()
        out = []
        for slug in self._slugs():
            if self._kind(slug)[0] is not None:
                continue
            try:
                digest, newest, fits = self._stat_hash(slug)
            except (OSError, ValueError, KeyError):
                continue
            if digest is not None and fits:
                out.append(Seen(slug, digest, newest))
        return out

    def has(self, set_id: str, item_id: str) -> bool:
        return os.path.lexists(self.root / item_id)

    def gone(self, set_id: str, item_id: str) -> str:
        # Only an artifact that is no longer there (deleted, to the trash) is deleted on the other devices; one that
        # became an app or grew too large simply stops travelling.
        return "keep" if os.path.lexists(self.root / item_id) else "delete"

    def read(self, set_id: str, item_id: str) -> dict | None:
        if not folders.is_folder(self.root, item_id) or self._kind(item_id)[0] is not None:
            return None
        manifest = self._kind(item_id)[1] or {}
        try:
            _head, files = self._tracked(item_id)
            listing = []
            for p, t in files:
                size, digest = self._sha(t)
                listing.append({"path": p, "size": size, "sha256": digest})
        except (OSError, ValueError, KeyError):
            return None
        return {"title": str(manifest.get("title") or item_id)[:rules.TITLE_MAX], "files": listing}

    def files_of(self, set_id: str, item_id: str) -> dict[str, Path] | None:
        if not folders.is_folder(self.root, item_id) or self._kind(item_id)[0] is not None:
            return None
        return dict(self._tracked(item_id)[1])

    # ---- what is received -----------------------------------------------------------------------------------------

    def check(self, set_id, item_id, deleted, data):
        if not rules.SLUG.match(item_id) or item_id in rules.RESERVED:
            raise Bad("bad_id")
        if deleted:
            return None
        if not isinstance(data, dict) or set(data) != {"title", "files"} or not isinstance(data["title"], str) or \
                len(data["title"]) > rules.TITLE_MAX:
            raise Bad("bad_data")
        files = data["files"]
        if not isinstance(files, list) or not any(isinstance(f, dict) and f.get("path") == folders.MANIFEST
                                                  for f in files):
            raise Bad("bad_data")
        for f in files:
            path = f.get("path") if isinstance(f, dict) else None
            if not isinstance(path, str) or rules.path_error(path) or \
                    git_store.git_path_error(path):
                raise Bad("bad_path")
        if os.path.lexists(self.root / item_id):
            reason, _manifest = self._kind(item_id)
            if reason in ("store", "app"):
                raise Bad("not_yours")  # never over a store package or an app of this computer
        return data

    def apply(self, set_id, item_id, deleted, data, stamp, journal: Journal, staged):
        folder = self.root / item_id
        self.recover(item_id)
        if deleted:
            if not folders.is_folder(self.root, item_id):
                return "applied", None, None
            if self._kind(item_id)[0] is not None:
                return "kept", None, None
            folders.trash(self.root, item_id)
            self._deleted.append(item_id)
            return "applied", None, None
        raw = Path(staged[folders.MANIFEST]).read_bytes()
        try:
            manifest = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise Bad("bad_manifest") from None
        if rules.manifest_error(manifest, item_id) or any(k in manifest for k in rules.RUN_KEYS):
            raise Bad("bad_manifest")  # never a run key: what runs is decided on each computer
        wanted = {f["path"] for f in data["files"]}
        if any(path_error(p) for p in wanted):
            raise Bad("bad_path")
        fresh = not os.path.lexists(folder)
        if not fresh and not (folder / ".git").is_dir():
            raise Bad("not_yours")
        old = set() if fresh else {p for p, _t in self._tracked(item_id)[1]}
        paths = sorted(wanted | old)
        if not fresh:
            try:
                for path in paths:
                    folders.inside(folder, path)
            except ValueError as err:
                raise Bad("bad_path") from err
        existed = [] if fresh else [p for p in paths if (folder / p).is_file()]
        self._mark(item_id, {"slug": item_id, "fresh": fresh, "head": self._head(item_id), "paths": paths,
                             "wanted": sorted(wanted), "existed": existed})
        try:
            if fresh:
                self.root.mkdir(parents=True, exist_ok=True)
                folder.mkdir()
            self._write_all(folder, sorted(wanted), staged)
            self._switch(folder, paths, wanted)
            if fresh:
                git_store._init(folder).close()
            repo = git_store._open(folder)
            try:
                git_store._stage(repo, paths)
                git_store._commit(repo, MESSAGE)
            finally:
                repo.close()
        except BaseException as err:
            self.recover(item_id)  # the commit was not made: every touched path back as it was
            if isinstance(err, ValueError):
                raise Bad("bad_path") from err
            raise
        self.recover(item_id)  # the commit was made: the old files go, the marker too
        digest, _newest, _fits = self._stat_hash(item_id)
        return "applied", digest, None

    # ---- all or nothing -------------------------------------------------------------------------------------------

    def _head(self, slug: str) -> str | None:
        if not (self.root / slug / ".git").is_dir():
            return None
        repo = git_store._open(self.root / slug)
        try:
            return repo.head().decode()
        except KeyError:
            return None
        finally:
            repo.close()

    def _marker(self, slug: str) -> Path:
        return self.work / f"{slug}.json"

    def _mark(self, slug: str, state: dict) -> None:
        self.work.mkdir(parents=True, exist_ok=True)
        tmp = self.work / f".{slug}.json.tmp"
        tmp.write_text(json.dumps(state), encoding="utf-8")
        os.replace(tmp, self._marker(slug))

    @staticmethod
    def _write_all(folder: Path, wanted: list[str], staged: dict) -> None:
        """Every received file written beside its place: nothing of the artifact changes yet."""
        for path in wanted:
            target = folders.inside(folder, path)
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + TMP)
            shutil.copyfile(staged[path], tmp)
            os.chmod(tmp, 0o644)

    @staticmethod
    def _switch(folder: Path, paths: list[str], wanted: set[str]) -> None:
        """The old files step aside, then the new ones take their places."""
        for path in paths:
            target = folder / path
            if target.is_file():
                os.replace(target, target.with_name(target.name + OLD))
        for path in paths:
            if path in wanted:
                target = folder / path
                os.replace(target.with_name(target.name + TMP), target)

    def recover_all(self) -> None:
        try:
            markers = sorted(self.work.glob("*.json"))
        except OSError:
            return
        for marker in markers:
            self.recover(marker.stem)

    def recover(self, slug: str) -> None:
        """Finish or undo an apply of `slug` that a failure or a crash left under way (its marker is there): the
        commit was made → the old files go; it was not → every touched path back as it was, the index too. Then the
        marker goes."""
        marker = self._marker(slug)
        try:
            state = json.loads(marker.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            state = None
        folder = self.root / slug
        if not isinstance(state, dict) or state.get("slug") != slug or not isinstance(state.get("paths"), list):
            marker.unlink(missing_ok=True)
            return
        paths = [p for p in state["paths"] if isinstance(p, str) and not path_error(p)]
        wanted = set(state.get("wanted") or [])
        existed = set(state.get("existed") or [])
        done = self._head(slug) != state.get("head")
        if state.get("fresh") and not done:
            shutil.rmtree(folder, ignore_errors=True)  # a folder this apply made, never committed
            marker.unlink(missing_ok=True)
            return
        for path in paths:
            target = folder / path
            old, tmp = target.with_name(target.name + OLD), target.with_name(target.name + TMP)
            try:
                if done:
                    old.unlink(missing_ok=True)
                elif os.path.lexists(old):
                    os.replace(old, target)
                elif path in wanted and path not in existed and target.is_file():
                    target.unlink()  # a file this apply put where there was none
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        if not done and (folder / ".git").is_dir():
            try:
                repo = git_store._open(folder)
                try:
                    git_store._stage(repo, paths)  # the index back to what the folder holds again
                finally:
                    repo.close()
            except Exception:  # noqa: BLE001 - the files are back; a stale index is the store's to mend
                pass
        marker.unlink(missing_ok=True)

    def after_apply(self, set_id, applied):
        deleted, self._deleted = self._deleted, []
        for slug in deleted:
            try:
                self.announce_deleted(slug)
            except Exception:  # noqa: BLE001 - a listener's trouble never undoes the sync
                pass

    # ---- the person's screen --------------------------------------------------------------------------------------

    def items(self, set_id: str) -> list[Item]:
        out = []
        for slug in self._slugs():
            reason, manifest = self._kind(slug)
            title = str((manifest or {}).get("title") or slug)
            if reason is None:
                names: list[str] = []
                try:
                    self._tracked(slug, names)
                    _digest, _newest, fits = self._stat_hash(slug)
                except (OSError, ValueError, KeyError):
                    fits = False
                if names:
                    reason = "bad_name"
                elif not fits:
                    reason = "too_large"
            out.append(Item(slug, title, reason is None, why(reason) if reason else None))
        return out


def provide(ctx: Any, root: Path, announce_deleted: Callable[[str], None]) -> ArtifactsSync:
    """`nix.sync@1` over the artifacts folder; its journal and the pieces in transit in the plugin's data."""
    adapter = ArtifactsSync(root, announce_deleted, Path(ctx.data_dir) / APPLYING)

    def make() -> sync_engine.Engine:
        con = journals.open_file(Path(ctx.data_dir) / JOURNAL)
        ctx.on_stop(con.close)
        return sync_engine.Engine(ctx, adapter, Journal(con), staging=Staging(Path(ctx.data_dir) / STAGING),
                                  log=ctx.log.info)

    ctx.provide(*sync_engine.CONTRACT, sync_engine.lazy_table(make))
    return adapter
