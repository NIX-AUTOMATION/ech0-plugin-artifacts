"""The folder artifacts on disk, as the core reads them: their manifest, how they run, their entry page, the file the
built-in viewer shows, a file inside one opened through no link, the list of them, and moving one to the trash.

Cut unchanged from the Artifacts context's store (contexts/artifacts/adapters/git/store.py, plan M4.1): the store keeps
writing them (create, write, history, import) and imports these again under the same names, so what read
`store.read_manifest` or called `store.is_folder` still does. The core reads them here so that the subdomain edge
(contexts/artifacts/adapters/proxy.py), the owner's file route and the store's door keep serving and checking published
artifacts whether or not the Artifacts plugin is there.
"""

from __future__ import annotations

import errno
import json
import os
import stat
from datetime import UTC, datetime
from pathlib import Path

from dulwich.errors import NotGitRepository
from dulwich.repo import Repo

from ech0_plugin.platform import portable
from ...domain.rules import SLUG, VIEWER_KINDS, manifest_error, path_error, viewer_kind


MANIFEST = "artifact.json"


TRASH = "artifacts-trash"


# A top level with more entries than this has no viewer (the pick reads it on
# the bridge's event loop).
VIEWER_SCAN_MAX = 500


_PAGE_SUFFIXES = (".html", ".htm")


_NODE_START = (("start", ["npm", "start"]), ("dev", ["npm", "run", "dev"]))


_NODE_SERVERS = ("server.mjs", "server.js")


_PYTHON_MAINS = ("app.py", "main.py", "server.py")


_PYTHON_MARKS = ("pyproject.toml", "requirements.txt")


def read_manifest(folder: Path) -> tuple[dict | None, str | None]:
    """(manifest, None) when it is valid, else (None, why). UTF-8; on Windows a manifest ECH0 0.24.0 wrote in the
    system's code page reads too (`portable.read_utf8`), and stays as it is until the store next writes it."""
    try:
        data = json.loads(portable.read_utf8(folder / MANIFEST))
    except (OSError, ValueError) as err:
        return None, f"the manifest cannot be read: {str(err)[:120]}"
    error = manifest_error(data, folder.name)
    return (None, error) if error else (data, None)


def _is_artifact(folder: Path) -> bool:
    return (SLUG.match(folder.name) is not None and not folder.is_symlink() and folder.is_dir()
            and (folder / MANIFEST).is_file() and not (folder / MANIFEST).is_symlink())


def is_folder(root: Path, slug) -> bool:
    """Whether `slug` names a folder artifact under `root`."""
    return isinstance(slug, str) and SLUG.match(slug) is not None and _is_artifact(Path(root) / slug)


# A store package's install record (marketplace, model.py): `<ECH0 home>/plugins/<name>/install.json`, the home being the
# artifacts folder's parent, as for `artifacts-trash`.
STORE_RECORD = ("plugins", "install.json")


def store_package_error(root: Path, slug) -> str | None:
    """Why the artifact `slug` cannot be changed or moved by the artifact tools: the store installed it (an install
    record exists, readable or not), so it is read-only to them (package-format.md, «An artifact package»): what ECH0
    serves and runs from it stays what the store reviewed, and it never becomes the owner's through the trash. Only
    the marketplace's update and uninstall change or delete it. None for the owner's own artifacts."""
    if not isinstance(slug, str) or SLUG.match(slug) is None:
        return None
    plugins, record = STORE_RECORD
    if os.path.lexists(Path(root).parent / plugins / slug / record):
        return (f"'{slug}' was installed from the store and is read-only: uninstall it from the store's list "
                "(/store) to remove it")
    return None


def _inside(folder: Path, path: str) -> Path:
    """`folder/path`, refusing any existing component that is a symlink
    (inside or outside the folder) or that should be a folder and is not.

    On Windows also a path that is a second spelling of a name: a disk
    there answers to a name's short form (`GIT~1` for `.git`) and to a
    name with a dot or a space after it, so the rule that keeps a part
    starting with a dot off the disk (`path_error`) would be walked
    around. The real path there gives each name as the disk holds it; it
    must be `path`'s own parts, capitals aside (the same file there, as on
    a Mac)."""
    target = folder
    parts = path.split("/")
    for i, part in enumerate(parts):
        target = target / part
        if target.is_symlink():
            raise ValueError(f"'{path}' goes through a symlink")
        if i < len(parts) - 1 and target.exists() and not target.is_dir():
            raise ValueError(f"'{path}' goes through a file")
    if target.is_dir():
        raise ValueError(f"'{path}' is a folder")
    real = os.path.realpath(target)
    base = os.path.realpath(folder)
    if not real.startswith(base + os.sep):
        raise ValueError(f"'{path}' is outside the artifact")
    if portable.windows():
        held = real[len(base) + 1:].split(os.sep)
        if [part.casefold() for part in held] != [part.casefold() for part in parts]:
            raise ValueError(f"'{path}' is another spelling of a name inside the artifact")
    return target


def inside_is_file(folder: Path, rel: str) -> bool:
    """Whether `rel` is a regular file inside `folder`, reached through no symlink (ValueError when `_inside` refuses it)."""
    return _inside(folder, rel).is_file()


def inside_size(folder: Path, rel: str) -> tuple[Path, int]:
    """(the file `_inside` gives, its size) (ValueError when `_inside` refuses it, OSError when it cannot be read)."""
    target = _inside(folder, rel)
    return target, target.stat().st_size


def is_dir(path: Path) -> bool:
    return os.path.isdir(path)


def is_file(path: Path) -> bool:
    return path.is_file()


def fdopen(fd: int):
    """The open descriptor as a binary handle."""
    return os.fdopen(fd, "rb")


def fstat(fd: int):
    return os.fstat(fd)


def _from_content(folder: Path) -> dict:
    if (folder / "package.json").is_file():
        start = None
        try:
            package = json.loads(portable.read_utf8(folder / "package.json"))
        except (OSError, ValueError):
            package = None
        if isinstance(package, dict):
            scripts = package.get("scripts")
            scripts = scripts if isinstance(scripts, dict) else {}
            for script, command in _NODE_START:
                if isinstance(scripts.get(script), str):
                    start = command
                    break
            else:
                main = package.get("main")
                if isinstance(main, str) and main:
                    start = ["node", main]
        return {"runtime": "node", "entry": None, "start": start}
    for name in _NODE_SERVERS:
        if (folder / name).is_file():
            return {"runtime": "node", "entry": None, "start": ["node", name]}
    for name in _PYTHON_MAINS:
        if (folder / name).is_file():
            return {"runtime": "python", "entry": None, "start": ["python", name]}
    if any((folder / name).is_file() for name in _PYTHON_MARKS):
        return {"runtime": "python", "entry": None, "start": None}
    if (folder / "index.html").is_file():
        return {"runtime": "static", "entry": "index.html", "start": None}
    return {"runtime": "unknown", "entry": None, "start": None}


def deduce_runtime(folder: Path, manifest: dict | None) -> dict:
    """How the artifact runs, deduced from its files: {runtime, entry,
    start, source}. A valid manifest's `runtime`, `entry` and `start` win,
    field by field, and then `source` is "manifest"."""
    result = {**_from_content(Path(folder)), "source": "content"}
    for field in ("runtime", "entry", "start"):
        if manifest and field in manifest:
            result[field] = manifest[field]
            result["source"] = "manifest"
    return result


def entry_file(root: Path, slug) -> Path | None:
    """The file the canvas shows for a static folder artifact, or None."""
    from ...domain.rules import VISIBLES

    if not is_folder(root, slug):
        return None
    folder = Path(root) / slug
    manifest, _error = read_manifest(folder)
    runtime = deduce_runtime(folder, manifest)
    entry = runtime["entry"]
    if runtime["runtime"] != "static" or path_error(entry):
        return None
    try:
        target = _inside(folder, entry)
    except ValueError:
        return None
    if not target.is_file() or Path(entry).suffix.lower() not in VISIBLES:
        return None
    return target


def _regular(folder: Path, rel: str) -> bool:
    """Whether `rel` is a store path to a regular file inside `folder`,
    reached through no symlink (`_inside`, then lstat)."""
    if path_error(rel):
        return False
    try:
        return stat.S_ISREG(os.lstat(_inside(folder, rel)).st_mode)
    except (ValueError, OSError):
        return False


def _open_by_path(root: Path, folders, name: str) -> int:
    """open_inside's way on Windows: a read-only descriptor of the file
    `name` in the folders `folders` under `root`, opened by its path.

    Each folder on the way must be a real folder and the file must not be
    a link, by `lstat` and `portable.is_link` (a symbolic link or a
    junction is refused, never followed), and the file's real path must
    still be inside `root`'s. The checks and the open are separate calls
    here, not one walk of descriptors as on the other systems; the caller
    checks the descriptor is a regular file. OSError otherwise."""
    base = os.path.realpath(root)
    here = base
    for part in folders:
        here = os.path.join(here, part)
        info = os.lstat(here)
        if portable.is_link(info) or not stat.S_ISDIR(info.st_mode):
            raise OSError(errno.ENOTDIR, f"'{part}' is not a folder of its own")
    target = os.path.join(here, name)
    if portable.is_link(os.lstat(target)):
        raise OSError(errno.ELOOP, f"'{name}' is a link")
    if not os.path.realpath(target).startswith(base + os.sep):
        raise OSError(errno.ENOENT, f"'{name}' leaves the artifacts folder")
    return os.open(target, os.O_RDONLY | portable.O_BINARY | portable.O_NOFOLLOW | portable.O_NONBLOCK)


def open_inside(root: Path, slug, rel) -> int:
    """A read-only descriptor of the regular file `rel` of the artifact
    folder `slug` under `root`, reached through no symlink at any step.

    The walk starts at `root` (opened as a folder) and opens `slug` and
    each folder of `rel` relative to the one before (`dir_fd`), with
    O_DIRECTORY and O_NOFOLLOW, then the file with O_NOFOLLOW and
    O_NONBLOCK (a FIFO never blocks): the artifact folder or any folder on
    the way swapped for a symlink is refused, never followed. Every folder
    descriptor is closed; the caller closes the one returned.

    Windows has no such walk (no `dir_fd`, and a folder cannot be opened
    as a descriptor), so there `_open_by_path` checks every step by
    `lstat` and opens the file by its path. There the descriptor must
    also have one name only: a hard link is the one link an ordinary
    Windows account can make to a file, and a walk by path cannot tell it
    from the folder's own file, so a file with a second name anywhere is
    refused on Windows. The other systems read it as the folder's own
    file, as before.

    Raises ValueError when `slug` is not one plain name or `rel` is not a
    store path (`path_error`), and OSError when a step cannot be opened,
    the file is not a regular file, or on Windows it has a second name."""
    if not isinstance(slug, str) or "/" in slug or path_error(slug):
        raise ValueError("the artifact is not one plain name")
    error = path_error(rel)
    if error:
        raise ValueError(error)
    *folders, name = rel.split("/")
    if portable.windows():
        fd = _open_by_path(root, (slug, *folders), name)
    else:
        here = os.open(root, os.O_RDONLY | portable.O_DIRECTORY)
        try:
            for part in (slug, *folders):
                inner = os.open(part, os.O_RDONLY | portable.O_DIRECTORY | portable.O_NOFOLLOW, dir_fd=here)
                os.close(here)
                here = inner
            fd = os.open(name, os.O_RDONLY | portable.O_NOFOLLOW | portable.O_NONBLOCK, dir_fd=here)
        finally:
            os.close(here)
    try:
        info = os.fstat(fd)
    except OSError:
        os.close(fd)
        raise
    if not stat.S_ISREG(info.st_mode):
        os.close(fd)
        raise OSError(errno.EINVAL, f"'{rel}' is not a regular file")
    if portable.windows() and info.st_nlink != 1:
        os.close(fd)
        raise OSError(errno.EMLINK, f"'{rel}' has {info.st_nlink} names (hard links)")
    return fd


def viewer_file(root: Path, slug) -> tuple[str, str] | None:
    """(the main file, its kind) the built-in viewer shows for the folder
    artifact `slug`, or None.

    None when the folder runs (a `start`, in the manifest or deduced, or a
    node or python runtime) or has an existing `.html`/`.htm` entry (the
    static path serves it). Else the manifest's `entry` when its type is in
    VIEWER_TYPES and it is a regular file inside the folder; else the top
    level's regular files with a listed type, never a dot file nor the
    manifest, in VIEWER_KINDS order (Markdown, PDF, image, video, text),
    then by casefolded name, then by name. No symlink is followed. A top
    level of more than VIEWER_SCAN_MAX entries, or any OSError, is None."""
    if not is_folder(root, slug):
        return None
    folder = Path(root) / slug
    manifest, _error = read_manifest(folder)
    runtime = deduce_runtime(folder, manifest)
    if runtime["start"] or runtime["runtime"] in ("node", "python"):
        return None
    entry = runtime["entry"]
    if isinstance(entry, str) and Path(entry).suffix.lower() in _PAGE_SUFFIXES and _regular(folder, entry):
        return None
    if manifest and "entry" in manifest:
        kind = viewer_kind(manifest["entry"])
        if kind and _regular(folder, manifest["entry"]):
            return manifest["entry"], kind
    found = []
    try:
        with os.scandir(folder) as entries:
            for count, item in enumerate(entries, 1):
                if count > VIEWER_SCAN_MAX:
                    return None
                kind = viewer_kind(item.name)
                if kind and item.name != MANIFEST:
                    found.append((VIEWER_KINDS.index(kind), item.name.casefold(), item.name, kind))
    except OSError:
        return None
    # `_regular` takes a store path only (no dot file, no backslash) to a
    # regular file reached through no symlink.
    for _order, _folded, name, kind in sorted(found):
        if _regular(folder, name):
            return name, kind
    return None


def list_folders(root: Path) -> list[dict]:
    """Every folder artifact under `root` (a slug folder with a manifest).
    `viewable`: the canvas shows it, through its entry page (`entry_file`)
    or the built-in viewer (`viewer_file`)."""
    root = Path(root)
    if not root.is_dir():
        return []
    rows = []
    for folder in root.iterdir():
        if not _is_artifact(folder):
            continue
        manifest, error = read_manifest(folder)
        size, modified = 0, None
        try:
            repo = Repo(str(folder))
            size = sum(getattr(entry, "size", 0) for _path, entry in repo.open_index().items())
            modified = repo[repo.head()].commit_time
        except (NotGitRepository, KeyError, OSError, ValueError):
            pass  # a broken repo still lists, with the folder's own time
        if modified is None:
            try:
                modified = folder.stat().st_mtime
            except OSError:
                continue
        rows.append({
            "name": folder.name,
            "title": manifest["title"] if manifest else folder.name,
            "kind": "folder",
            "runtime": deduce_runtime(folder, manifest)["runtime"],
            "size": size,
            "modified": modified,
            "viewable": entry_file(root, folder.name) is not None or viewer_file(root, folder.name) is not None,
            "manifest_error": error,
        })
    return rows


def trash(root: Path, slug) -> Path:
    """Move the artifact to `<root's parent>/artifacts-trash/<slug>-<UTC stamp>`. A store package's is refused
    (`store_package_error`): restored from the trash it would become the owner's."""
    if not is_folder(root, slug):
        raise ValueError(f"there is no folder artifact called '{str(slug)[:80]}'")
    refused = store_package_error(root, slug)
    if refused:
        raise ValueError(refused)
    bin_ = Path(root).parent / TRASH
    bin_.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    dest = bin_ / f"{slug}-{stamp}"
    n = 1
    while os.path.lexists(dest):
        dest = bin_ / f"{slug}-{stamp}-{n}"
        n += 1
    os.rename(Path(root) / slug, dest)
    return dest


# The store's own names for the helpers above (contexts/artifacts/adapters/git/store.py imports them back as they were).
inside = _inside
is_artifact = _is_artifact
from_content = _from_content
regular = _regular
