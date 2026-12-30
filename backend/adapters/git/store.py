"""The artifact store: each artifact is a folder, versioned with in-app git.

A folder artifact lives at `<artifacts>/<slug>/`. The slug is its name and
its subdomain label (`<slug>.localhost`, `<slug>.<mac>.local`, and on the
web the flat name `<user>--<slug>.nix-ai.com`, see bridge.py), so it is a DNS
label (and never holds `--`, which the flat name keeps as its separator),
and never one of the
RESERVED labels. A new artifact of an account also fits that flat name in one
DNS label: at most `flat_cap(user)` = 63 - len(user) - 2 characters (24 for
the longest user slug, 37). The folder holds the
artifact's files, a minimal manifest (`artifact.json`: name, title and
optional overrides) and a git repository.

How an artifact runs as an app lives in its manifest too (the run keys,
RUN_KEYS, which only a privileged write sets): `start` (the
command, as argv; `start_from_command` and `command_of` turn a shell line
into it and back), `port`, `cwd` (where it runs: a path inside the folder,
or an absolute path for a pointer, a folder artifact that holds only its
manifest and runs an app kept elsewhere, see `create_bare`),
`strip_prefix` and `mode` (`always` or `on_demand`, stored and validated
only). apps.py reads them; there is no other app registry.

All of the git is dulwich, in Python: no `git` binary is needed, and the
user's own git config never decides how a commit is made (no signing, no
hooks, no identity of theirs): every commit is ECH0's.

Loose files in the artifacts folder (artifacts.py) keep working next to
these until they are folded into one (artifact_migration.py). A slug has
no dot and a loose name needs a type suffix, so the two never collide.
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import re
import secrets
import shlex
import shutil
import stat
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

import dulwich  # noqa: F401  — a bundle without it dies at start, not at first commit
from dulwich.errors import NotGitRepository
from dulwich.index import validate_path_element_hfs, validate_path_element_ntfs
from dulwich.repo import Repo

from ech0_plugin.platform import portable
from ..files import template as artifact_template
from ...domain.graphite import KEY as GRAPHITE_KEY, Choice
# The rules store applies are domain/rules.py's. They are imported here under their own names, so that
# `store.RESERVED` and `store.slug_error` are the same objects they always were.
from ...domain.rules import CWD_CHARS_MAX, HISTORY_MAX, MESSAGE_MAX, MODES, NOMBRE, PATH_CHARS_MAX, PATH_DEPTH_MAX, PORT_MAX, PORT_MIN, RESERVED, RUNTIMES, RUN_KEYS, RUN_KEYS_REFUSED, SLUG, START_MAX, TITLE_MAX, VIEWER_KINDS, VIEWER_TYPES, _CONTROL, _MANIFEST_KEYS, _PLAIN, _title_error, command_of, cwd_error, flat_cap, manifest_error, path_error, port_error, slug_error, start_from_command, viewer_kind
from .folders import (MANIFEST, STORE_RECORD, TRASH, VIEWER_SCAN_MAX, deduce_runtime,
                                                entry_file, fdopen, fstat, from_content as _from_content, inside as _inside,
                                                inside_is_file, inside_size, is_artifact as _is_artifact, is_dir, is_file,
                                                is_folder, list_folders, open_inside, read_manifest, regular as _regular,
                                                store_package_error, trash, viewer_file)

IDENTITY = b"ECH0 <ech0@localhost>"


FILES_MAX = 50
FILE_BYTES_MAX = 1024 * 1024
TOTAL_BYTES_MAX = 5 * 1024 * 1024
# The most a folder that becomes an artifact may hold (scan_error).
IMPORT_FILES_MAX = 5000
IMPORT_BYTES_MAX = 200 * 1024 * 1024




# ── checks ──────────────────────────────────────────────────────────────────












def _holds(folder: Path, path: str, data: bytes | None) -> bool:
    """Whether the file `path` of the artifact already is `data` (None: there is no such file)."""
    target = folder / path
    try:
        if data is None:
            return not os.path.lexists(target)
        return not target.is_symlink() and target.is_file() and target.read_bytes() == data
    except OSError:
        return False


# The one run key the manager's privileged write may change on a store package installed as pages (no `start` in its
# manifest): its power mode. `start`, `port`, `cwd` and `strip_prefix` would make a package the store reviewed as pages
# into one that runs, with an install record whose egress was computed with no process. A package installed with its
# run keys (the store refuses one that serves until server packages are in its scope) keeps the manager's RUN_KEYS.
STORE_RUN_KEYS = ("mode",)


def _store_write_allowed(folder: Path, checked: list[tuple[str, bytes | None]], allow_run_keys: bool) -> bool:
    """Whether a write may touch a store package: one that changes nothing, or the manager's privileged write
    (`allow_run_keys`: the panel's start, stop and power mode) that changes the manifest's run keys and nothing else:
    only STORE_RUN_KEYS when it was installed as pages, so nothing makes reviewed pages run (`serve` is refused). Its
    files and the rest of its manifest stay what the store reviewed; one the store revoked never starts."""
    changed = [(path, data) for path, data in checked if not _holds(folder, path, data)]
    if not changed:
        return True
    if not allow_run_keys or [path for path, _ in changed] != [MANIFEST] or changed[0][1] is None:
        return False
    try:
        now = json.loads(changed[0][1])
        was = json.loads((folder / MANIFEST).read_bytes())
    except (OSError, ValueError):
        return False
    if not isinstance(now, dict) or not isinstance(was, dict):
        return False
    keys = RUN_KEYS if "start" in was else STORE_RUN_KEYS
    return {k: v for k, v in now.items() if k not in keys} == {k: v for k, v in was.items() if k not in keys}


def _folder(root: Path, slug) -> Path:
    if not is_folder(root, slug):
        raise ValueError(f"there is no folder artifact called '{str(slug)[:80]}'")
    folder = Path(root) / slug
    if not (folder / ".git").is_dir():
        raise ValueError(f"'{slug}' has no history")
    return folder




# ── git ─────────────────────────────────────────────────────────────────────


def _init(folder: Path) -> Repo:
    """`git init` on branch `main`: without `default_branch`, dulwich takes
    init.defaultBranch from the user's HOME config."""
    return Repo.init(str(folder), default_branch=b"main")


def _open(folder: Path) -> Repo:
    """The artifact's repo with no hooks: dulwich would otherwise spawn
    `.git/hooks/post-commit` after every commit (no_verify only skips
    pre-commit and commit-msg)."""
    repo = Repo(str(folder))
    repo.hooks.clear()
    return repo


def _commit(repo: Repo, message: str) -> str:
    """One commit of the index. The repo's own config only (never HOME's),
    no signing, no hooks, ECH0 as author and committer."""
    sha = repo.get_worktree().commit(
        message=message.encode(),
        author=IDENTITY,
        committer=IDENTITY,
        no_verify=True,
        sign=False,
        config=repo.get_config(),
    )
    return sha.decode()


def _stage(repo: Repo, paths: list[str]) -> None:
    repo.get_worktree().stage(paths, config=repo.get_config())


def _head_tree(repo: Repo):
    try:
        return repo[repo[repo.head()].tree]
    except KeyError:
        return None


def _index_tree(repo: Repo) -> bytes:
    return repo.open_index().commit(repo.object_store)


# ── create, write, history ──────────────────────────────────────────────────


def create(root: Path, slug, title, owner: str | None = None, lang: str = "es", page: str | None = None,
           graphite: Choice | None = None) -> dict:
    """A new folder artifact from the template (its words in `lang`, "en" or
    Spanish): files, manifest, `git init` and one first commit. The template's Graphite is `graphite` (None: on,
    following the latest), written in the manifest as its switch (2.12.0). With `page`, the artifact holds that page
    as its index.html instead of the template, with no switch, and the commit says «Create <slug>»: what NIX MCP 1.3.1
    made itself, byte for byte. Refuses a bad or reserved slug, one over the flat
    cap of `owner` (`slug_error`), a bad title and an existing path; on any
    later failure removes the folder it made and re-raises."""
    error = slug_error(slug, owner)
    if error:
        raise ValueError(error)
    error = _title_error(title)
    if error:
        raise ValueError(error)
    if page is not None and (not isinstance(page, str) or len(page.encode("utf-8")) > FILE_BYTES_MAX):
        raise ValueError(f"the page is text of at most {FILE_BYTES_MAX} bytes")
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    folder = root / slug
    if os.path.lexists(folder):
        raise ValueError(f"'{slug}' already exists")
    folder.mkdir()
    try:
        choice = graphite if graphite is not None else Choice(True)
        files = artifact_template.render(title, lang, choice) if page is None else {"index.html": page}
        for path, content in files.items():
            (folder / path).write_text(content, encoding="utf-8", newline="")
        manifest = {"name": slug, "title": title}
        if page is None:
            manifest[GRAPHITE_KEY] = choice.to_manifest()
        write_manifest(folder, manifest)
        _init(folder).close()
        repo = _open(folder)
        _stage(repo, [*files, MANIFEST])
        sha = _commit(repo, f"Create {slug} from the ECH0 template" if page is None else f"Create {slug}")
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return {"name": slug, "title": title, "sha": sha}


def _run_keys(manifest) -> dict:
    return {k: manifest[k] for k in RUN_KEYS if k in manifest} if isinstance(manifest, dict) else {}














def create_bare(root: Path, slug, manifest: dict, message: str, owner: str | None = None,
                allow_run_keys: bool = False) -> str:
    """A folder artifact that holds only `manifest`: `git init` and one
    commit `message`; returns its sha. A pointer: its manifest's absolute
    `cwd` names the folder its app runs in, which is never written. Refuses
    a bad or reserved slug, one over the flat cap of `owner`
    (`slug_error`), a manifest `manifest_error` refuses and an existing
    path; a manifest with a run key unless `allow_run_keys`; on any later
    failure removes the folder it made and re-raises."""
    error = slug_error(slug, owner) or manifest_error(manifest, slug)
    if error:
        raise ValueError(error)
    if _run_keys(manifest) and not allow_run_keys:
        raise ValueError(RUN_KEYS_REFUSED)
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    folder = root / slug
    if os.path.lexists(folder):
        raise ValueError(f"'{slug}' already exists")
    folder.mkdir()
    try:
        write_manifest(folder, manifest)
        _init(folder).close()
        repo = _open(folder)
        _stage(repo, [MANIFEST])
        return _commit(repo, message)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def manifest_text(manifest: dict) -> str:
    """A manifest as the store writes it: indented JSON, one final newline."""
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"


def write_manifest(folder: Path, manifest: dict) -> None:
    """`manifest` written as the folder's `artifact.json`: `manifest_text`, in UTF-8 and with its line ends as they
    are on every system (with neither named, Windows wrote it in its old code page, where a title with a letter
    that page lacks could not be written at all, and ended each line with CR LF)."""
    (Path(folder) / MANIFEST).write_text(manifest_text(manifest), encoding="utf-8", newline="")


def git_path_error(rel: str) -> str | None:
    """Why git would refuse the relative path `rel` (forward slashes), or
    None: git's own rule, every component checked the way git checks it on
    HFS+ and NTFS (`.git` in any case or spelling, `git~1`, HFS-ignorable
    code points, a trailing dot or space)."""
    for part in rel.split("/"):
        raw = os.fsencode(part)
        if not (validate_path_element_hfs(raw) and validate_path_element_ntfs(raw)):
            return f"'{rel}' holds a name git refuses ('{part}')"
    return None


def scan_error(src: Path, skip_top_git: bool) -> str | None:
    """Why the folder `src` cannot become an artifact as it is, or None: a
    symlink or special file inside, a name git refuses (`git_path_error`)
    on any path below the top, or over IMPORT_FILES_MAX files or
    IMPORT_BYTES_MAX bytes. Only the top-level `.git` folder is exempt from
    the name rule (a git source's own repo, still walked for links and
    special files; `skip_top_git` leaves it out of the walk). An unreadable
    folder raises."""
    files = size = 0

    def fail(err):
        raise err

    for top, dirs, names in os.walk(src, onerror=fail):
        if skip_top_git and top == str(src) and ".git" in dirs:
            dirs.remove(".git")
        for name in dirs + names:
            path = os.path.join(top, name)
            info = os.lstat(path)
            rel = Path(os.path.relpath(path, src)).as_posix()
            if stat.S_ISLNK(info.st_mode):
                return f"it holds a symlink ({rel})"
            own_repo = rel.split("/")[0] == ".git" and (src / ".git").is_dir()
            if not own_repo and git_path_error(rel):
                return f"it holds a name git refuses ({rel})"
            if stat.S_ISDIR(info.st_mode):
                continue
            if not stat.S_ISREG(info.st_mode):
                return f"it holds a special file ({rel})"
            files += 1
            size += info.st_size
    if files > IMPORT_FILES_MAX:
        return f"it has {files} files, over {IMPORT_FILES_MAX}"
    if size > IMPORT_BYTES_MAX:
        return f"it has {size} bytes, over {IMPORT_BYTES_MAX}"
    return None


def start_history(root: Path, slug, message: str) -> str:
    """Give a folder artifact with no `.git` its history: `git init` and one
    commit `message` of every file in it, the manifest as it is. Refuses
    (ValueError, nothing written) a slug that names no folder artifact, one
    that has a `.git` already, and a folder `scan_error` refuses. Returns
    the commit's sha."""
    if not is_folder(root, slug):
        raise ValueError(f"there is no folder artifact called '{str(slug)[:80]}'")
    folder = Path(root) / slug
    if os.path.lexists(folder / ".git"):
        raise ValueError(f"'{slug}' has a history already")
    reason = scan_error(folder, skip_top_git=False)
    if reason:
        raise ValueError(f"'{slug}' cannot get a history: {reason}")
    manifest, error = read_manifest(folder)
    if manifest is None:
        raise ValueError(f"the artifact.json of '{slug}' is not valid: {error}")
    return import_folder(folder, manifest, message)


def import_folder(folder: Path, manifest: dict, message: str) -> str:
    """Make an existing folder an artifact with one commit; returns its sha.

    Every path below the folder is checked first (`git_path_error`; only a
    top-level `.git` folder is exempt): a name git refuses raises a
    ValueError naming it, before anything is written (no `.git`, no
    manifest). Without `.git`: `git init`, the manifest written unless the
    folder has one, and every file outside `.git` committed (dotfiles
    included). With a `.git` (an existing repo, history kept): the manifest
    written unless present and only the manifest staged, so edits the user
    never committed stay uncommitted. Either way the commit is ECH0's (no
    hooks, no signing). The caller checks the folder and the manifest
    first."""
    folder = Path(folder)
    has_git = (folder / ".git").is_dir()
    paths = []
    for top, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not (top == str(folder) and d == ".git"))
        for name in dirs + sorted(names):
            rel = Path(top, name).relative_to(folder).as_posix()
            error = git_path_error(rel)
            if error:
                raise ValueError(error)
            if name in names:
                paths.append(rel)
    if not has_git:
        _init(folder).close()
    if not os.path.lexists(folder / MANIFEST):
        write_manifest(folder, manifest)
        paths.append(MANIFEST)
    repo = _open(folder)
    _stage(repo, [MANIFEST] if has_git else sorted(paths))
    return _commit(repo, message)


def import_package(root: Path, slug, source: Path, manifest: dict, author: str, message: str) -> str:
    """A store package becomes the folder artifact `<root>/<slug>`: its verified files copied from `source` (the
    extracted package, package-format.md «Install»), `manifest` written as `artifact.json`, `git init` and one commit
    `message` whose author is the package's (`<author> <author@store.nix.cm>`) and whose committer is ECH0. Refuses a
    bad or reserved slug and an existing path before writing anything; copies regular files only (never a symlink),
    with their modes; on any failure removes the folder it made and re-raises. Returns the commit's sha."""
    error = slug_error(slug) or manifest_error(manifest, slug)
    if error:
        raise ValueError(error)
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    folder = root / slug
    if os.path.lexists(folder):
        raise ValueError(f"'{slug}' already exists")
    folder.mkdir()
    try:
        paths = []
        for top, dirs, names in os.walk(source):
            dirs.sort()
            linked = next((d for d in dirs if os.path.islink(os.path.join(top, d))), None)
            if linked is not None:
                raise ValueError(f"{Path(top, linked).relative_to(source).as_posix()} is a link")
            for name in sorted(names):
                src = Path(top, name)
                rel = src.relative_to(source).as_posix()
                if rel == MANIFEST or git_path_error(rel):
                    raise ValueError(git_path_error(rel) or f"the package holds its own {MANIFEST}")
                info = os.lstat(src)
                if not stat.S_ISREG(info.st_mode):
                    raise ValueError(f"{rel} is not a regular file")
                dest = folder / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | portable.O_NOFOLLOW, info.st_mode & 0o755)
                with os.fdopen(fd, "wb") as out, open(src, "rb") as data:
                    shutil.copyfileobj(data, out)
                paths.append(rel)
        write_manifest(folder, manifest)
        _init(folder).close()
        repo = _open(folder)
        _stage(repo, sorted(paths) + [MANIFEST])
        who = f"{author} <{author}@store.nix.cm>".encode()
        return repo.get_worktree().commit(message=message.encode(), author=who, committer=IDENTITY, no_verify=True,
                                          sign=False, config=repo.get_config()).decode()
    except BaseException:
        # The manifest first: a folder the rmtree cannot finish is then not an artifact, never the owner's.
        with contextlib.suppress(OSError):
            (folder / MANIFEST).unlink()
        shutil.rmtree(folder, ignore_errors=True)
        raise


def committed_files(root: Path, slug, files_max: int, bytes_max: int) -> tuple[dict, dict[str, bytes]]:
    """The owner's folder artifact `slug` as its last commit holds it, for a clean export (package-format.md, «Clean
    export»): (the committed manifest, {path: bytes} of every other committed file). The working folder is never read,
    so nothing uncommitted, untracked or ignored, and never `.git`. Refuses a store package's artifact (it is not the
    owner's to publish), a commit that holds a link, a submodule or anything but regular files, and more than
    `files_max` files or `bytes_max` bytes."""
    refused = store_package_error(root, slug)
    if refused:
        raise ValueError(refused)
    repo = _open(_folder(root, slug))
    try:
        tree = _head_tree(repo)
        if tree is None:
            raise ValueError(f"'{slug}' has no commit yet")
        files: dict[str, bytes] = {}
        total = 0
        for entry in repo.object_store.iter_tree_contents(tree.id):
            path = entry.path.decode("utf-8", "strict")
            if not stat.S_ISREG(entry.mode):
                raise ValueError(f"{path} is a link or a submodule in '{slug}': only regular files are published")
            data = repo[entry.sha].as_raw_string()
            total += len(data)
            if len(files) >= files_max or total > bytes_max:
                raise ValueError(f"'{slug}' holds more than {files_max} files or {bytes_max // (1024 * 1024)} MiB")
            files[path] = data
    finally:
        repo.close()
    raw = files.pop(MANIFEST, None)
    try:
        manifest = json.loads(raw) if raw is not None else None
    except ValueError:
        manifest = None
    if not isinstance(manifest, dict) or manifest_error(manifest, slug):
        raise ValueError(f"'{slug}' has no valid {MANIFEST} in its last commit")
    return manifest, files


def remove_package(root: Path, slug) -> bool:
    """Delete the folder artifact `<root>/<slug>` for good (a store package's, at its uninstall): never to the trash,
    where it would become the owner's. A link at that path is unlinked, never followed. False when nothing is there."""
    error = slug_error(slug)
    if error:
        raise ValueError(error)
    folder = Path(root) / slug
    if not os.path.lexists(folder):
        return False
    if folder.is_symlink() or not folder.is_dir():
        folder.unlink()
    else:
        shutil.rmtree(folder)
    return True


def _fold(s: str) -> str:
    """How a case- and normalization-insensitive filesystem (APFS) sees a
    name: NFC, then casefold."""
    return unicodedata.normalize("NFC", s).casefold()


def _batch_error(paths: list[str]) -> str | None:
    """Why the items of one write conflict with each other, or None: a path
    that is also a folder of another item, or one folder spelled two ways."""
    folders: dict[str, str] = {}
    for path in paths:
        parts = path.split("/")
        for i in range(1, len(parts)):
            prefix = "/".join(parts[:i])
            known = folders.setdefault(_fold(prefix), prefix)
            if known != prefix:
                return f"'{prefix}' differs only in case from '{known}'"
    for path in paths:
        if _fold(path) in folders:
            return f"'{path}' is both a file and a folder in this write"
    return None


def _case_clash(folder: Path, tracked: dict[str, set[str]], path: str) -> None:
    """Refuse `path` when it, or any folder on its way, names an existing
    entry (on disk or in the index) spelled differently: on a case- and
    normalization-insensitive filesystem both spellings are one file.

    Runs only after `_inside` has refused every symlink component, so it
    never lists through a link."""
    parts = path.split("/")
    for i, part in enumerate(parts):
        prefix = "/".join(parts[: i + 1])
        parent = folder.joinpath(*parts[:i])
        names = os.listdir(parent) if parent.is_dir() else []
        for name in names:
            if name != part and _fold(name) == _fold(part):
                raise ValueError(f"'{prefix}' differs only in case from '{'/'.join([*parts[:i], name])}'")
        for known in tracked.get(_fold(prefix), ()):
            if known != prefix:
                raise ValueError(f"'{prefix}' differs only in case from '{known}'")


def _tracked(repo: Repo) -> dict[str, set[str]]:
    """Every path in the index and every folder on its way, by folded name."""
    out: dict[str, set[str]] = {}
    for raw in repo.open_index():
        parts = raw.decode("utf-8", "surrogateescape").split("/")
        for i in range(1, len(parts) + 1):
            prefix = "/".join(parts[:i])
            out.setdefault(_fold(prefix), set()).add(prefix)
    return out


def _check_files(folder: Path, repo: Repo, files, allow_run_keys: bool = False) -> list[tuple[str, bytes | None]]:
    """Every item checked before anything touches the disk:
    [(path, bytes to write, or None to delete)].

    The manifest is matched in any case and normalization. A path, or any
    folder on its way, that differs only in case (or NFC/NFD form) from an
    entry on disk or in the index is refused, and so is a batch where one
    item is a file and a folder of another, or spells a folder two ways.
    An OSError while reading the disk comes back as a ValueError that names
    the relative path only."""
    if not isinstance(files, list) or not 1 <= len(files) <= FILES_MAX:
        raise ValueError(f"files must be a list of 1 to {FILES_MAX} items")
    seen: set[str] = set()
    total = 0
    checked = []
    for item in files:
        if not isinstance(item, dict) or not set(item) <= {"path", "content", "delete"}:
            raise ValueError("each file is {path, content} or {path, delete: true}")
        path = item.get("path")
        error = path_error(path)
        if error:
            raise ValueError(error)
        if _fold(path) in seen:
            raise ValueError(f"'{path}' is listed twice")
        seen.add(_fold(path))
        if "delete" in item:
            if item["delete"] is not True or "content" in item:
                raise ValueError("each file is {path, content} or {path, delete: true}")
            if _fold(path) == MANIFEST:
                raise ValueError("the manifest cannot be deleted")
            data = None
        else:
            content = item.get("content")
            if not isinstance(content, str):
                raise ValueError("each file is {path, content} or {path, delete: true}")
            data = content.encode("utf-8")
            if len(data) > FILE_BYTES_MAX:
                raise ValueError(f"'{path}' is over {FILE_BYTES_MAX} bytes")
            total += len(data)
            if total > TOTAL_BYTES_MAX:
                raise ValueError(f"one write carries at most {TOTAL_BYTES_MAX} bytes")
            if _fold(path) == MANIFEST:
                try:
                    manifest = json.loads(content)
                except ValueError:
                    raise ValueError("the manifest must be valid JSON") from None
                error = manifest_error(manifest, folder.name)
                if error:
                    raise ValueError(error)
                if not allow_run_keys and _run_keys(manifest) != _run_keys(_manifest_on_disk(folder)):
                    raise ValueError(RUN_KEYS_REFUSED)
        checked.append((path, data))
    error = _batch_error([path for path, _ in checked])
    if error:
        raise ValueError(error)
    tracked = _tracked(repo)
    for path, _ in checked:
        try:
            # The order is load-bearing: _inside refuses symlinks first, so
            # _case_clash never lists a folder through a link.
            _inside(folder, path)
            _case_clash(folder, tracked, path)
        except OSError:
            raise ValueError(f"'{path}' cannot be checked on disk") from None
    return checked


def _manifest_on_disk(folder: Path):
    """The manifest as it is on disk now, or None (absent, not JSON, or not
    a valid manifest): a broken or invalid manifest counts as one with no
    run keys, so fixing it never keeps a run key it held."""
    manifest, _error = read_manifest(folder)
    return manifest


def _restore(repo: Repo, folder: Path, paths: list[str], made_dirs: list[Path]) -> None:
    """Put every touched path back as HEAD has it, then the index too."""
    tree = _head_tree(repo)
    for path in paths:
        target = folder / path
        blob = None
        if tree is not None:
            try:
                _mode, sha = tree.lookup_path(repo.object_store.__getitem__, path.encode())
                blob = repo[sha]
            except KeyError:
                blob = None
        if blob is not None:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(blob.data)
        elif target.is_file() and not target.is_symlink():
            target.unlink()
    for d in reversed(made_dirs):
        try:
            d.rmdir()
        except OSError:
            pass
    _stage(repo, paths)


def write(root: Path, slug, files, message, allow_run_keys: bool = False) -> str | None:
    """Apply `files` to the artifact and commit them as one change.

    Only the paths listed are staged, so edits made some other way stay
    uncommitted. Returns the new commit's sha, or None when nothing
    changed (and then there is no commit). If anything fails after the
    first byte is written, every touched path goes back to HEAD, and an
    OSError comes back as a ValueError that names no absolute path.

    Paths are refused (ValueError) when they alias an existing entry by case
    or NFC/NFD form, or conflict with each other as file and folder. A
    manifest that adds, changes or removes a run key (RUN_KEYS) against the
    one on disk is refused with RUN_KEYS_REFUSED unless `allow_run_keys`."""
    folder = _folder(root, slug)
    if not isinstance(message, str) or not 1 <= len(message.strip()) <= MESSAGE_MAX or len(message) > MESSAGE_MAX:
        raise ValueError(f"message must be 1 to {MESSAGE_MAX} characters")
    repo = _open(folder)
    checked = _check_files(folder, repo, files, allow_run_keys)
    refused = store_package_error(root, slug)
    if refused and not _store_write_allowed(folder, checked, allow_run_keys):
        raise ValueError(refused)
    paths = [path for path, _ in checked]
    made_dirs: list[Path] = []
    current = None
    try:
        for path, data in checked:
            current = path
            target = folder / path
            if data is None:
                if target.is_file():
                    target.unlink()
                continue
            missing = []
            parent = target.parent
            while not parent.exists():
                missing.append(parent)
                parent = parent.parent
            for d in reversed(missing):
                d.mkdir()
                made_dirs.append(d)
            tmp = target.with_name(f".{target.name}.tmp{os.getpid()}")
            try:
                tmp.write_bytes(data)
                os.replace(tmp, target)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
        current = None
        _stage(repo, paths)
        head = _head_tree(repo)
        if head is not None and _index_tree(repo) == head.id:
            return None
        return _commit(repo, message)
    except OSError:
        _restore(repo, folder, paths, made_dirs)
        what = f"'{current}' could not be written" if current else "the change could not be committed"
        raise ValueError(what) from None
    except BaseException:
        _restore(repo, folder, paths, made_dirs)
        raise


def write_one(root: Path, slug, path: str, content: str, message: str) -> str:
    """`content` written to `path` of the folder artifact `slug` and committed as `message`, even when the file did not
    change: what NIX MCP 1.3.1 wrote itself, byte for byte (MCP checks the request with its own rules first). Refuses
    a path `path_error` refuses, the manifest, a store package's artifact, and a path through a link or a file; returns
    the commit's sha."""
    folder = _folder(root, slug)
    error = path_error(path) or (f"{MANIFEST} is not written here" if path == MANIFEST else None) \
        or store_package_error(root, slug)
    if error:
        raise ValueError(error)
    if not isinstance(content, str) or not isinstance(message, str) or not message.strip():
        raise ValueError("content and message are text")
    if len(message) > MESSAGE_MAX:
        raise ValueError(f"message must be 1 to {MESSAGE_MAX} characters")
    if len(content.encode("utf-8")) > FILE_BYTES_MAX:
        raise ValueError(f"'{path}' is over {FILE_BYTES_MAX} bytes")
    target = folder / path
    step = folder
    for part in path.split("/")[:-1]:
        step = step / part
        if step.is_symlink() or (step.exists() and not step.is_dir()):
            raise ValueError("the path leaves the artifact")
    if target.is_symlink() or target.is_dir():
        raise ValueError(f"{path} is not a file")
    target.parent.mkdir(parents=True, exist_ok=True)
    if Path(os.path.realpath(target.parent)) != Path(os.path.realpath(folder)) / Path(path).parent:
        raise ValueError("the path leaves the artifact")
    tmp = target.with_name(f".{target.name}.{secrets.token_hex(4)}.tmp")
    tmp.write_bytes(content.encode("utf-8"))
    os.replace(tmp, target)
    repo = _open(folder)
    try:
        _stage(repo, [path])
        return _commit(repo, message)
    finally:
        repo.close()


def history(root: Path, slug, limit=20) -> list[dict]:
    """The artifact's commits, newest first: [{sha, message, time}]."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= HISTORY_MAX:
        raise ValueError(f"limit must be a whole number from 1 to {HISTORY_MAX}")
    repo = _open(_folder(root, slug))
    return [
        {
            "sha": entry.commit.id.decode(),
            "message": entry.commit.message.decode("utf-8", "replace"),
            "time": entry.commit.commit_time,
        }
        for entry in repo.get_walker(max_entries=limit)
    ]


# ── runtime ─────────────────────────────────────────────────────────────────






# ── listing, entry, trash ───────────────────────────────────────────────────












