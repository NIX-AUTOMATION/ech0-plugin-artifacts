"""The first artifact migration (v1): the older places an artifact lived (`artefactos/`, the apps folder, loose files)
moved into the store, with its record, lock and crash-resume steps. Version 2 (migration.py) builds on its record and
helpers; migration.py keeps exporting every name of this module.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from dulwich.errors import NotGitRepository
from dulwich.repo import Repo

from ech0_plugin.platform import paths, portable
from ..domain.model import Busy
from .git import store as artifact_store
from .files import loose_files as artifacts


ITEM_ERRORS = (OSError, ValueError, KeyError, NotGitRepository, Busy)  # one item's move: it fails alone
STORE = "artifacts"
TOOLS = "custom-tools"
# The old apps folder. This module is the only code that names it: it moves
# what is there into the store.
LEGACY = "artefactos"
WORK = "artifacts-migration"
LOCK = "artifacts-migration.lock"
RECORD = "record.json"
# The two registries v2 retires. This module is the only code that reads them.
REGISTRY = "apps.json"
LINKS = "publicados.json"
_LINK = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")

# App names whose custom tools address them by another name.
RENAMES = {"nix-design-system": "visor-ds", "artifact-studio": "estudio"}

# Known artifacts that no registry lists: (base, path, app entry or None).
EXTRAS = (
    ("home", "Programming/NIX/spec-hielo", ("spec-hielo", {
        "command": "node server.mjs", "port": None, "strip_prefix": False, "keep": False, "public": False,
    })),
    ("raiz", "reminders-app", None),
)

# A loose page an app reads from outside its folder: it is copied into that
# artifact, and the app's source is patched when the anchor is found once;
# then the loose page moves to the backup, unless a custom tool names it
# (the agent still shows it from the artifacts folder).
FIXUPS = (
    {
        "page": "codeworld.html",
        "slug": "codeworld",
        "file": "server.mjs",
        "anchor": "path.join(HERE, '..', 'artifacts', 'codeworld.html')",
        "replacement": "path.join(HERE, 'codeworld.html')",
        "message": "Read the page from the artifact folder",
    },
)

REPOINT_MESSAGE = "Point paths at the artifact folder"

_LOOSE = (".html", ".htm")
# A name or path ends where no name character follows; a dot ends it only
# when no name character comes after the dot (a full stop, not `.bak`).
_BEFORE = r"(?<![A-Za-z0-9_.\-])"
_AFTER = r"(?![A-Za-z0-9_\-]|\.[A-Za-z0-9_\-])"
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


# ── small helpers ───────────────────────────────────────────────────────────


def _within(path: Path, base: Path) -> bool:
    """Whether `path` is `base` or below it."""
    return path == base or base in path.parents


def slug_for(name: str, taken, owner: str | None = None) -> str:
    """A free slug for `name`: accents dropped, lowercase, runs of anything
    else as one hyphen, at most 63 characters (with `owner`, the account's
    slug: at most artifact_store.flat_cap(owner), so `<owner>--<slug>` fits
    one DNS label), `page` when nothing is left; `-2`, `-3`… within the same
    cap when it clashes with a name in `taken`, compared the way APFS
    compares names (case and NFC/NFD form), or is a reserved label
    (artifact_store.RESERVED: `www` becomes `www-2`)."""
    cap = artifact_store.flat_cap(owner) if owner is not None else 63
    base = unicodedata.normalize("NFKD", name)
    base = "".join(c for c in base if not unicodedata.combining(c)).lower()
    base = re.sub(r"[^a-z0-9]+", "-", base).strip("-")[:cap].strip("-") or "page"
    folded = {artifact_store._fold(t) for t in taken}
    slug, n = base, 1
    while artifact_store._fold(slug) in folded or slug in artifact_store.RESERVED:
        n += 1
        suffix = f"-{n}"
        slug = base[: cap - len(suffix)].rstrip("-") + suffix
    return slug


def _title(name: str) -> str:
    return _CONTROL.sub("", name)[: artifact_store.TITLE_MAX] or "Imported"


def _save_record(path: Path, record: dict) -> None:
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def _load_record(path: Path) -> dict:
    try:
        data = json.loads(portable.read_plain(path))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


@contextmanager
def _lock(raiz: Path):
    """True while this process holds the migration lock; False when another
    one does (then nothing is written)."""
    fd = os.open(raiz / LOCK, os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        try:
            held = portable.lock(fd, blocking=False)
        except OSError:
            held = False
        yield held
    finally:
        os.close(fd)  # closing releases the lock (flock; msvcrt on Windows, kernel/portable.py)


def _has_commits(top: Path) -> bool:
    try:
        repo = Repo(str(top))
    except (NotGitRepository, OSError, ValueError):
        return False
    try:
        repo.head()
        return True
    except (KeyError, OSError, ValueError):
        return False
    finally:
        repo.close()


def _git_top(src: Path, home: Path, raiz: Path) -> Path | None:
    """The nearest folder at or above `src` with a `.git`, looking no higher
    than strictly below `home` and never at `raiz` or above it."""
    folder = src
    while True:
        if os.path.lexists(folder / ".git"):
            return folder
        folder = folder.parent
        if folder == folder.parent or _within(raiz, folder) or not (home in folder.parents):
            return None


def _imported(store: Path, slug: str) -> bool:
    """Whether `store/slug` is a folder artifact this migration committed."""
    try:
        log = artifact_store.history(store, slug, limit=artifact_store.HISTORY_MAX)
    except (ValueError, OSError, KeyError, NotGitRepository):
        return False
    return any(c["message"].startswith("Import ") for c in log)


def _overrides(folder: Path, subdir: str | None) -> dict:
    """Manifest fields only where the content would mislead the deduction:
    no runtime found, and either the app's subfolder has an index.html or
    the top level has exactly one HTML page."""
    if artifact_store._from_content(folder)["runtime"] != "unknown":
        return {}
    if subdir and (folder / subdir / "index.html").is_file():
        return {"runtime": "static", "entry": f"{subdir}/index.html"}
    pages = sorted(p.name for p in folder.iterdir() if p.suffix.lower() in _LOOSE and p.is_file())
    if len(pages) == 1:
        return {"runtime": "static", "entry": pages[0]}
    return {}




def _files(folder: Path) -> list[str]:
    """Every file below `folder` outside its top-level `.git`, relative, sorted."""
    out = []
    for top, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not (top == str(folder) and d == ".git"))
        out += [Path(top, n).relative_to(folder).as_posix() for n in names]
    return sorted(out)


def _json_forms(path: str) -> list[bytes]:
    """`path` as it sits inside a JSON string, both encodings, without quotes."""
    return sorted({json.dumps(path, ensure_ascii=a)[1:-1].encode() for a in (True, False)})


def _repointed(data: bytes, old: str, new: str) -> bytes:
    """`data` with every JSON string that is `old`, or starts with `old/`,
    pointing at `new` instead (both encodings)."""
    for ascii_only in (True, False):
        was = json.dumps(old, ensure_ascii=ascii_only).encode()
        now = json.dumps(new, ensure_ascii=ascii_only).encode()
        data = data.replace(was, now).replace(was[:-1] + b"/", now[:-1] + b"/")
    return data


def _mentions_path(data: bytes, path: str) -> bool:
    """Whether `data` holds `path` (raw or JSON-escaped) as a whole path:
    no name character right after it."""
    for form in _json_forms(path):
        if re.search(re.escape(form) + _AFTER.encode(), data):
            return True
    return False


def _token(name: str, text: str) -> bool:
    """Whether `text` holds `name` as a whole token, compared the way APFS
    compares names (`artifact_store._fold`)."""
    pattern = _BEFORE + re.escape(artifact_store._fold(name)) + _AFTER
    return re.search(pattern, artifact_store._fold(text)) is not None


def _strings(data):
    """Every string in parsed JSON, keys included."""
    if isinstance(data, str):
        yield data
    elif isinstance(data, dict):
        for key, value in data.items():
            yield key
            yield from _strings(value)
    elif isinstance(data, list):
        for value in data:
            yield from _strings(value)


def _named_by_tools(raiz: Path, page: str) -> str | None:
    """The name (file stem) of the first custom tool that names `page` as a
    whole token in any of its strings, or None. A tool file that is not
    valid JSON is read as raw text."""
    folder = raiz / TOOLS
    if not folder.is_dir():
        return None
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() != ".json" or not path.is_file():
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        try:
            strings = list(_strings(json.loads(raw)))
        except (ValueError, RecursionError):
            strings = [raw.decode("utf-8", "replace")]
        if any(_token(page, s) for s in strings):
            return path.stem
    return None


def _read_registry(path: Path) -> tuple[dict | None, str | None]:
    """(apps.json as a dict, None), `({}, None)` when there is none, or
    (None, why) when it exists and cannot be read as a JSON object."""
    if not os.path.lexists(path):
        return {}, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        return None, f"apps.json cannot be read ({type(err).__name__}: {str(err)[:160]})"
    if not isinstance(data, dict):
        return None, "apps.json cannot be read (it is not a JSON object)"
    return data, None


def _links(raiz: Path) -> dict[str, str]:
    """The retired `/p/` links of publicados.json: {link: loose file name}.
    A missing or broken file is empty, and an entry whose link or name is
    not of the old shape is left out. Only this module reads it."""
    try:
        data = json.loads((raiz / LINKS).read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items()
            if isinstance(k, str) and _LINK.match(k) and isinstance(v, str) and artifacts.NOMBRE.match(v)}


def _manifest_error(path: Path, slug: str) -> str | None:
    try:
        data = json.loads(portable.read_plain(path))
    except (OSError, ValueError) as err:
        return f"it cannot be read: {str(err)[:120]}"
    return artifact_store.manifest_error(data, slug)


def _backup_of(raiz: Path, path: Path) -> Path:
    return raiz / WORK / "backup" / path.relative_to(raiz)


# ── inventory ───────────────────────────────────────────────────────────────


def _item(source: Path, kind: str, name: str) -> dict:
    return {"source": str(source), "kind": kind, "name": name, "slug": None, "subdir": None,
            "result": None, "state": None, "reason": None, "commits": [], "backup": None, "apps": [],
            "mentions": []}


def _skip(source: Path, kind: str, name: str, reason: str) -> dict:
    return {**_item(source, kind, name), "result": "skipped", "reason": reason}


def _resolve(src: Path, home: Path, raiz: Path, name: str) -> dict:
    """The item for a folder source: a git repo with commits is imported
    whole from its top level (`subdir` = where the folder sits in it), else
    the folder alone."""
    if src.is_symlink():
        return _skip(src, "folder", name, "the folder is a symlink")
    top = _git_top(src, home, raiz)
    if top is not None and not (top / ".git").is_dir():
        return _skip(src, "folder", name, "its .git is not a folder: a worktree, a submodule or a link")
    if top is not None and _has_commits(top):
        rel = src.relative_to(top).as_posix()
        return {**_item(top, "git", name), "subdir": None if rel == "." else rel}
    return _item(src, "folder", name)


def _inventory(raiz: Path, home: Path, registry: dict) -> list[tuple[dict, dict | None]]:
    """[(item, app or None)] in order: apps.json, the old apps folder, the
    extras. `app` is {name, key, entry}: `entry` is set only for an app this
    migration registers."""
    store = raiz / STORE
    out: list[tuple[dict, dict | None]] = []
    for name in sorted(registry):
        entry = registry[name]
        cwd = entry.get("cwd") if isinstance(entry, dict) else None
        if not isinstance(cwd, str) or not cwd:
            continue
        src = Path(os.path.abspath(os.path.expanduser(cwd)))
        if _within(src, store):
            continue  # already in the store: nothing to move
        if not src.is_dir():
            out.append((_skip(src, "folder", name, f"app '{name}': its folder does not exist"), None))
        elif _within(src, raiz / "apps"):
            out.append((_skip(src, "folder", name, f"app '{name}' belongs to the Remote Computer"), None))
        elif _within(home, src) or _within(raiz, src):
            out.append((_skip(src, "folder", name, f"app '{name}' runs in a folder too wide to import"), None))
        else:
            key = RENAMES.get(name, name)
            if key != name and key in registry:
                out.append((_skip(src, "folder", name, f"app '{name}': the name '{key}' is taken"), None))
            else:
                out.append((_resolve(src, home, raiz, name), {"name": name, "key": key, "entry": None}))

    legacy = raiz / LEGACY
    if legacy.is_dir():
        for child in sorted(legacy.iterdir()):
            if child.is_dir():  # a link to a folder too: _resolve skips it
                out.append((_resolve(child, home, raiz, child.name), None))

    for base, rel, app in EXTRAS:
        src = (home if base == "home" else raiz) / rel
        if not src.is_dir():
            continue
        if app is None:
            out.append((_resolve(src, home, raiz, src.name), None))
        elif app[0] in registry:
            out.append((_skip(src, "folder", app[0], f"the name '{app[0]}' is taken"), None))
        else:
            out.append((_resolve(src, home, raiz, app[0]), {"name": app[0], "key": app[0], "entry": app[1]}))
    return out


def _loose(raiz: Path) -> list[dict]:
    """Every loose HTML page in the store. Skipped, and so left loose: a
    symlink, a published page, a page a custom tool names, and a page whose
    text names a sibling entry of the store as a whole token (it reads that
    file, which would not follow it into its folder)."""
    store = raiz / STORE
    published = set(_links(raiz).values())
    siblings = sorted(os.listdir(store))
    out = []
    for path in sorted(store.iterdir()):
        if path.suffix.lower() not in _LOOSE:
            continue
        if path.is_symlink():
            out.append(_skip(path, "loose", path.name, "the page is a symlink"))
            continue
        if not path.is_file():
            continue
        if path.name in published:
            out.append(_skip(path, "loose", path.name, "the page is published at /p/: it stays loose for now"))
            continue
        tool = _named_by_tools(raiz, path.name)
        if tool is not None:
            out.append(_skip(path, "loose", path.name, f"the custom tool '{tool}' names it"))
            continue
        text = path.read_bytes().decode("utf-8", "replace")
        read = next((n for n in siblings if n != path.name and _token(n, text)), None)
        if read is not None:
            out.append(_skip(path, "loose", path.name, f"it reads {read}"))
        else:
            out.append(_item(path, "loose", path.name))
    return out


# ── the run ─────────────────────────────────────────────────────────────────


class _Run:
    def __init__(self, raiz: Path, home: Path, owner: str | None = None) -> None:
        self.raiz, self.home = raiz, home
        # The account's slug: it caps every name the run makes (slug_for).
        self.owner = owner
        self.store = raiz / STORE
        self.work = raiz / WORK
        self.record_path = self.work / RECORD
        self.registry_path = raiz / REGISTRY
        self.items: dict[str, dict] = {}
        self.finished = False

    # the record
    def save(self) -> None:
        items = sorted(self.items.values(), key=lambda i: i["source"])
        _save_record(self.record_path, {"version": 1, "finished": self.finished, "items": items})

    def _taken(self) -> set[str]:
        return {*os.listdir(self.store), *(i["slug"] for i in self.items.values() if i.get("slug"))}

    def _free(self, slug: str) -> bool:
        return artifact_store._fold(slug) not in {artifact_store._fold(t) for t in self._taken()}

    @staticmethod
    def _app_row(item: dict, app: dict, subdir: str | None) -> dict:
        cwd = item["slug"] + (f"/{subdir}" if subdir else "")
        return {"name": app["name"], "key": app["key"], "cwd": cwd, "entry": app["entry"]}

    # one item
    def _place(self, item: dict) -> None:
        slug = item["slug"]
        src = Path(item["source"])
        staging = self.work / "staging" / slug
        if item["kind"] != "loose":
            reason = artifact_store.scan_error(src, skip_top_git=item["kind"] == "folder")
            if reason is None and os.path.lexists(src / artifact_store.MANIFEST):
                error = _manifest_error(src / artifact_store.MANIFEST, slug)
                reason = f"its artifact.json is not a manifest for '{slug}': {error}" if error else None
            if reason:
                item.update(result="skipped", reason=reason, state=None)
                return
        if os.path.lexists(staging):
            shutil.rmtree(staging)
        staging.parent.mkdir(parents=True, exist_ok=True)
        if item["kind"] == "loose":
            staging.mkdir()
            shutil.copy2(src, staging / "index.html")
        elif item["kind"] == "folder":
            shutil.copytree(src, staging, symlinks=True,
                            ignore=lambda folder, names: [".git"] if folder == str(src) else [])
        else:
            shutil.copytree(src, staging, symlinks=True)
        fixup = next((f for f in FIXUPS if f["slug"] == slug), None)
        page = self.store / fixup["page"] if fixup else None
        item.pop("fixup", None)
        if page is not None and page.is_file() and not page.is_symlink():
            shutil.copy2(page, staging / fixup["page"])
            item["fixup"] = {"page": fixup["page"], "result": "copied", "reason": None, "backup": None}
        manifest = {"name": slug, "title": _title(item["name"]), **_overrides(staging, item["subdir"])}
        commits = [artifact_store.import_folder(staging, manifest, f"Import {item['name']}")]
        if item.get("fixup"):
            data = (staging / fixup["file"]).read_bytes() if (staging / fixup["file"]).is_file() else b""
            count = data.count(fixup["anchor"].encode())
            tool = _named_by_tools(self.raiz, fixup["page"])
            if count == 1:
                new = data.replace(fixup["anchor"].encode(), fixup["replacement"].encode())
                commits.append(artifact_store.write(
                    staging.parent, slug, [{"path": fixup["file"], "content": new.decode("utf-8")}],
                    fixup["message"], allow_run_keys=True))
            if count != 1:
                item["fixup"]["reason"] = (f"the anchor occurs {count} times in {fixup['file']}: "
                                           "the page was copied and the loose file stays")
            elif tool is not None:
                item["fixup"]["reason"] = (f"the custom tool '{tool}' names it: "
                                           "the page was copied and the loose file stays")
            else:
                item["fixup"].update(result="moved", backup=str(_backup_of(self.raiz, page)))
        moves = item["kind"] != "loose" and _within(src, self.raiz)
        if moves:
            commits += self._repoint(staging, slug, str(src))
        item["mentions"] = self._mentions(staging, item, str(src) if moves else None)
        item.update(commits=commits, state="placing", reason=None)
        self.save()
        os.rename(staging, self.store / slug)
        item.update(result="imported", state="placed")
        self.save()

    def _repoint(self, staging: Path, slug: str, old: str) -> list[str]:
        """Rewrite `old` to the artifact's store path in the staging copy's
        own JSON files (each at most FILE_BYTES_MAX, at a path
        `artifact_store.path_error` accepts, valid UTF-8 after the change),
        committed as REPOINT_MESSAGE in as few writes as the store's limits
        allow. Returns the new commits."""
        new = str(self.store / slug)
        batches: list[list[dict]] = [[]]
        size = 0
        for rel in _files(staging):
            path = staging / rel
            if (not rel.lower().endswith(".json") or artifact_store.path_error(rel)
                    or path.stat().st_size > artifact_store.FILE_BYTES_MAX):
                continue
            data = path.read_bytes()
            out = _repointed(data, old, new)
            if out == data or len(out) > artifact_store.FILE_BYTES_MAX:
                continue
            try:
                text = out.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if (len(batches[-1]) == artifact_store.FILES_MAX
                    or size + len(out) > artifact_store.TOTAL_BYTES_MAX):
                batches.append([])
                size = 0
            batches[-1].append({"path": rel, "content": text})
            size += len(out)
        commits = []
        for batch in batches:
            if batch:
                sha = artifact_store.write(staging.parent, slug, batch, REPOINT_MESSAGE, allow_run_keys=True)
                if sha:
                    commits.append(sha)
        return commits

    def _mentions(self, staging: Path, item: dict, own: str | None) -> list[dict]:
        """Where the old path of a moved folder is still named, never
        rewritten: in this artifact's files, `own` (this item's old path,
        when it moves) and the old path of every other folder that moves;
        in the custom tools, `own`. Each as {file, path}: `file` relative to
        the artifact, or the tool file's absolute path."""
        others = sorted(i["source"] for i in self.items.values()
                        if i is not item and i["kind"] != "loose" and i.get("state") in ("new", "placing", "placed")
                        and _within(Path(i["source"]), self.raiz))
        paths = ([own] if own else []) + others
        found = []
        for rel in _files(staging):
            data = (staging / rel).read_bytes()
            found += [{"file": rel, "path": p} for p in paths if _mentions_path(data, p)]
        tools = self.raiz / TOOLS
        if own and tools.is_dir():
            for path in sorted(tools.iterdir()):
                if path.suffix.lower() == ".json" and path.is_file() and _mentions_path(path.read_bytes(), own):
                    found.append({"file": str(path), "path": own})
        return found

    def _run_item(self, item: dict) -> None:
        try:
            self._place(item)
        except ITEM_ERRORS as err:  # one broken item never stops the others
            shutil.rmtree(self.work / "staging" / item["slug"], ignore_errors=True)
            item.update(result="failed", state=None, reason=f"{type(err).__name__}: {str(err)[:200]}")

    # the whole run
    def run(self) -> dict:
        previous = _load_record(self.record_path)
        if previous.get("finished") is True:
            return {**previous, "status": "done"}
        registry, error = _read_registry(self.registry_path)
        if error:
            # Moving an app's folder while its entry cannot be rewritten
            # would leave the entry pointing at the backup.
            return {"status": "blocked", "reason": error}
        self.store.mkdir(parents=True, exist_ok=True)
        self.work.mkdir(parents=True, exist_ok=True)

        pending: list[dict] = []
        for old in previous.get("items", []):
            if not isinstance(old, dict) or old.get("state") not in ("placing", "placed"):
                continue
            self.items[old["source"]] = old
            if old["state"] == "placing":
                if _imported(self.store, old["slug"]):
                    old.update(result="imported", state="placed")
                else:
                    pending.append(old)

        seen: set[str] = set()
        for item, app in _inventory(self.raiz, self.home, registry):
            known = self.items.get(item["source"])
            if known is not None and (item["source"] in seen or known.get("state") in ("placing", "placed")):
                # The same folder again (two apps, or an app in the old apps
                # folder): one artifact, and only if the first was accepted.
                if (app and item["result"] != "skipped" and known.get("state") is not None
                        and all(a["name"] != app["name"] for a in known["apps"])):
                    known["apps"].append(self._app_row(known, app, item["subdir"]))
                continue
            seen.add(item["source"])
            if item["result"] == "skipped":
                self.items[item["source"]] = item
                continue
            if app is None:
                slug = slug_for(item["name"], self._taken(), self.owner)
            elif not artifact_store.SLUG.match(app["key"]):
                self.items[item["source"]] = {**item, "result": "skipped",
                                              "reason": f"app '{app['name']}': not an artifact name"}
                continue
            elif app["key"] in artifact_store.RESERVED:
                self.items[item["source"]] = {**item, "result": "skipped",
                                              "reason": f"app '{app['name']}': the name '{app['key']}' is reserved"}
                continue
            elif not self._free(app["key"]):
                self.items[item["source"]] = {**item, "result": "skipped",
                                              "reason": f"the slug '{app['key']}' is taken"}
                continue
            else:
                slug = app["key"]
            item.update(slug=slug, state="new")
            if app:
                item["apps"].append(self._app_row(item, app, item["subdir"]))
            self.items[item["source"]] = item
            pending.append(item)
        for item in pending:
            self._run_item(item)

        consumed = {i["fixup"]["page"] for i in self.items.values()
                    if i.get("result") == "imported" and i.get("fixup")}
        loose = []
        for item in _loose(self.raiz):
            known = self.items.get(item["source"])
            if item["name"] in consumed or (known is not None and known.get("state") in ("placing", "placed")):
                continue
            if item["result"] != "skipped":
                item.update(slug=slug_for(Path(item["name"]).stem, self._taken(), self.owner), state="new")
                loose.append(item)
            self.items[item["source"]] = item
        for item in loose:
            self._run_item(item)
        self.save()

        self._rewrite_registry(registry)
        moved = self._move_originals()
        try:
            os.rmdir(self.raiz / LEGACY)
        except OSError:
            pass
        self.finished = moved and not any(i["result"] == "failed" for i in self.items.values())
        self.save()
        return {"version": 1, "finished": self.finished,
                "items": sorted(self.items.values(), key=lambda i: i["source"]),
                "status": "finished" if self.finished else "incomplete"}

    def _rewrite_registry(self, registry: dict) -> None:
        """Each migrated app's cwd into the store, under its new key; every
        other entry kept as it is. The original is copied to the backup
        first (once)."""
        data = dict(registry)
        for item in self.items.values():
            if item.get("result") != "imported":
                continue
            for app in item["apps"]:
                if app["name"] in data:
                    entry = data.pop(app["name"])
                elif app["entry"] is not None:
                    entry = dict(app["entry"])
                else:
                    continue
                data[app["key"]] = {**entry, "cwd": str(self.store / app["cwd"])}
        if data == registry:
            return
        backup = self.work / "backup" / "apps.json"
        if self.registry_path.exists() and not os.path.lexists(backup):
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.registry_path, backup)
        paths.save_registry(self.registry_path, data)

    def _move_originals(self) -> bool:
        """Rename every imported original inside the app data folder into the
        backup. False when one could not be moved."""
        ok = True
        for item in sorted(self.items.values(), key=lambda i: i["source"]):
            if item.get("result") != "imported":
                continue
            moves = []
            src = Path(item["source"])
            if _within(src, self.raiz):
                moves.append((item, src))
            fixup = item.get("fixup")
            if fixup and fixup["result"] == "moved":
                moves.append((fixup, self.store / fixup["page"]))
            for owner, path in moves:
                dest = _backup_of(self.raiz, path)
                owner["backup"] = str(dest)
                if not os.path.lexists(path):
                    continue
                try:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    os.rename(path, dest)
                except OSError as err:
                    ok = False
                    item["reason"] = f"the original could not be moved to the backup: {str(err)[:160]}"
            self.save()
        return ok


def _log_v1(log, result: dict) -> None:
    if log and result["status"] == "blocked":
        log(f"artifacts migration blocked: {result['reason']}; it runs again at the next start")
    elif log and result["status"] != "done":
        counts = {k: sum(1 for i in result["items"] if i.get("result") == k)
                  for k in ("imported", "skipped", "failed")}
        log(f"artifacts migration: {counts['imported']} imported, {counts['skipped']} skipped, "
            f"{counts['failed']} failed" + ("" if result["finished"] else "; it runs again at the next start"))


def migrate_v1(raiz: Path, home: Path, log=None, owner: str | None = None) -> dict:
    """The first migration alone, once. Returns the record with a `status`:
    `busy` (another process holds the lock: nothing written), `done`
    (finished before: nothing written), `blocked` (apps.json exists and
    cannot be read as a JSON object: nothing written, only `status` and
    `reason` returned; the next start tries again), `finished`, or
    `incomplete` (an item failed or an original could not be moved: the next
    start tries again). `log` gets one line: the counts, or why it is
    blocked. `owner`, the account's slug, caps each name it makes
    (slug_for); None (no account yet) leaves the cap at 63."""
    raiz, home = Path(os.path.abspath(raiz)), Path(os.path.abspath(home))
    raiz.mkdir(parents=True, exist_ok=True)
    with _lock(raiz) as held:
        if not held:
            return {"status": "busy"}
        result = _Run(raiz, home, owner).run()
    _log_v1(log, result)
    return result
