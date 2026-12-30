"""`GraphiteReleases` over the Graphite ECH0 already ships: nix-ui's byte copy of Graphite's dist (`ui/vendor/`:
graphite.lock.json, graphite.tokens.css, graphite.iife.js), the Graphite of ECH0's frame and of every screen drawn in it.

Where it looks (`ech0_copies`): the UI plugin as the store installed it (`<home>/plugins/nix-ui`), as the person made
or replaced it (`<home>/my-plugins/nix-ui`), and as the app bundled it (`<Resources>/plugins/nix-ui`). A copy counts
only when its lock names a version and every file's sha256 matches the lock. The latest is the newest version among
them, so an update of the UI plugin (or of ECH0) is the artifacts' new Graphite at once, with no edit to any artifact.

Every release seen is also kept in the archive (`<plugin data>/graphite/<version>/`, the same three files), so a
pinned artifact keeps its release after ECH0 moves on. A computer with no copy at all falls back to the runtime's own
tokens (`ech0_plugin`'s vendored graphite.tokens.css) as BUILTIN, with no components.

Reading is cheap: each request looks at the locks' size and time, and a copy is read again only when its lock changed.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import shutil
import threading
from collections.abc import Callable, Iterable
from pathlib import Path

from ...domain.graphite import BUILTIN, VERSION, Release, version_key

LOCK = "graphite.lock.json"
TOKENS = "graphite.tokens.css"
COMPONENTS = "graphite.iife.js"
FILES = (TOKENS, COMPONENTS)
UI_PLUGIN = "nix-ui"
VENDOR = ("ui", "vendor")
LOCK_MAX = 64 * 1024
FILE_MAX = 8 * 1024 * 1024


def ech0_copies() -> list[Path]:
    """The vendor folders where ECH0 ships Graphite on this computer, that exist."""
    from ech0_plugin.platform import paths
    import ech0_plugin

    home = paths.home()
    roots = [home / "plugins", home / "my-plugins"]
    with contextlib.suppress(IndexError):
        # <Resources>/runtime/python/lib/ech0_plugin/__init__.py: the app's own plugins are <Resources>/plugins.
        roots.append(Path(ech0_plugin.__file__).resolve().parents[4] / "plugins")
    return [folder for root in roots if (folder := root.joinpath(UI_PLUGIN, *VENDOR)).is_dir()]


def builtin_tokens() -> str | None:
    try:
        from ech0_plugin.platform.plain_page import TOKENS as text
    except Exception:  # noqa: BLE001 - a runtime without it has no fallback
        return None
    return text


def read_copy(folder: Path) -> Release | None:
    """The release in a vendor folder, or None when it has no lock, names no version or a file differs from it."""
    try:
        lock_path = folder / LOCK
        if lock_path.stat().st_size > LOCK_MAX:
            return None
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        version = lock.get("version")
        files = lock.get("files") or {}
        if not isinstance(version, str) or not VERSION.fullmatch(version) or not isinstance(files, dict):
            return None
        data = {}
        for name in FILES:
            path = folder / name
            if not path.is_file() or path.stat().st_size > FILE_MAX:
                return None
            data[name] = path.read_bytes()
            want = (files.get(name) or {}).get("sha256") if isinstance(files.get(name), dict) else None
            if not isinstance(want, str) or hashlib.sha256(data[name]).hexdigest() != want:
                return None
        return Release(version, data[TOKENS].decode("utf-8"), data[COMPONENTS])
    except (OSError, ValueError, UnicodeDecodeError, AttributeError):
        return None


def _stamp(folder: Path) -> tuple | None:
    try:
        st = (folder / LOCK).stat()
    except OSError:
        return None
    return (st.st_size, st.st_mtime_ns)


class VendorReleases:
    """The releases in `sources()` (vendor folders), kept in `archive` (None: kept nowhere), with `fallback()` (the
    runtime's tokens) when there is none."""

    def __init__(self, sources: Callable[[], Iterable[Path]] = ech0_copies, archive: Path | None = None,
                 fallback: Callable[[], str | None] = builtin_tokens) -> None:
        self._sources = sources
        self._archive = Path(archive) if archive is not None else None
        self._fallback = fallback
        self._lock = threading.Lock()
        self._read: dict[Path, tuple[tuple | None, Release | None]] = {}
        self._kept: dict[str, Release] = {}

    # ── GraphiteReleases ───────────────────────────────────────────────────────────────────────────────────────────
    def latest(self) -> Release | None:
        live = self._refresh()
        if live:
            return live[max(live, key=version_key)]
        kept = self._archived()
        if kept:
            return self.get(max(kept, key=version_key))
        text = self._fallback()
        return Release(BUILTIN, text) if text else None

    def get(self, version: str) -> Release | None:
        if not isinstance(version, str) or not VERSION.fullmatch(version):
            return None
        live = self._refresh()
        if version in live:
            return live[version]
        with self._lock:
            if version in self._kept:
                return self._kept[version]
        if self._archive is None:
            return None
        found = read_copy(self._archive / version)
        if found is not None and found.version == version:
            with self._lock:
                self._kept[version] = found
            return found
        return None

    def versions(self) -> list[str]:
        return sorted(set(self._refresh()) | set(self._archived()), key=version_key)

    # ── reading and keeping ────────────────────────────────────────────────────────────────────────────────────────
    def _refresh(self) -> dict[str, Release]:
        """{version: release} of the copies ECH0 ships now, each new one kept."""
        try:
            folders = list(self._sources())
        except OSError:
            folders = []
        live: dict[str, Release] = {}
        for folder in folders:
            stamp = _stamp(folder)
            with self._lock:
                seen = self._read.get(folder)
            if seen is None or seen[0] != stamp:
                seen = (stamp, read_copy(folder) if stamp is not None else None)
                with self._lock:
                    self._read[folder] = seen
            release = seen[1]
            if release is not None:
                # Two copies of one version hold the same bytes (their locks say so): the first one found stands.
                live.setdefault(release.version, release)
        for release in live.values():
            self._keep(release)
        return live

    def _archived(self) -> list[str]:
        if self._archive is None:
            return []
        try:
            return [p.name for p in self._archive.iterdir() if VERSION.fullmatch(p.name) and (p / LOCK).is_file()]
        except OSError:
            return []

    def _keep(self, release: Release) -> None:
        """The release into the archive, once: written to a fresh folder beside it, then moved into place whole."""
        if self._archive is None or release.components is None:
            return
        target = self._archive / release.version
        if (target / LOCK).is_file():
            return
        tokens = release.tokens.encode("utf-8")
        lock = {
            "_what": "A Graphite release the artifacts plugin keeps, so an artifact pinned to it keeps it after ECH0 "
                     "moves on. Copied byte for byte from the copy ECH0 shipped.",
            "version": release.version,
            "files": {TOKENS: {"sha256": hashlib.sha256(tokens).hexdigest()},
                      COMPONENTS: {"sha256": hashlib.sha256(release.components).hexdigest()}},
        }
        fresh = self._archive / f".{release.version}.{os.getpid()}.{secrets.token_hex(4)}"
        try:
            fresh.mkdir(parents=True)
            (fresh / TOKENS).write_bytes(tokens)
            (fresh / COMPONENTS).write_bytes(release.components)
            (fresh / LOCK).write_text(json.dumps(lock, indent=1) + "\n", encoding="utf-8")
            os.replace(fresh, target)
        except OSError:
            pass
        finally:
            if fresh.exists():
                shutil.rmtree(fresh, ignore_errors=True)
