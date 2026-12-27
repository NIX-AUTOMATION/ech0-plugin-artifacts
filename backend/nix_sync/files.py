"""Heavy content of `nix.sync@1` (an artifact's files): received in pieces, kept apart, used only when complete.

A receiving provider keeps what arrives for one version of one item (set, id, stamp) in its own staging folder,
`<data>/nix-sync-staging/<key>/`, one file per path named by the SHA-256 of the path (so no name received ever becomes
a path), plus `files.json` (path -> size, sha256, received). A piece is written only at the offset already received
(so an interrupted transfer resumes where it stopped and a repeated piece changes nothing); a file whose last piece
arrives is checked against its SHA-256, and a wrong one is thrown away whole. The item is applied only when every file
it lists is complete; until then nothing of it is visible. Staging older than a week is removed.

Staging is bounded whatever a peer sends: one version per item (a newer stamp drops the older one's pieces), at most
ITEM_MAX bytes per item, at most STAGED_ITEMS_MAX items and STAGING_MAX bytes in all (declared sizes). When it is full,
the pieces of items nobody wrote to for IDLE_S go first; if it is still full the piece is not taken and the answer
says `error: "staging_full"` (the mover stops sending that file; its change comes back `later`, `files_missing`). A
`changes` page of a set with files holds at most STAGED_ITEMS_MAX items with files and PAGE_FILE_BYTES of them, so a
whole page always fits.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path

PIECE_MAX = 256 * 1024
FILE_MAX = 64 * 1024 * 1024
ITEM_MAX = 200 * 1024 * 1024
FILES_MAX = 5000
PATH_MAX = 1024
PART_MAX = 255
DEPTH_MAX = 32
STALE_S = 7 * 24 * 3600
STAGED_ITEMS_MAX = 16                 # items whose pieces are kept at once
STAGING_MAX = 2 * 200 * 1024 * 1024   # declared bytes kept at once, all items together
PAGE_FILE_BYTES = 64 * 1024 * 1024    # the files of one `changes` page, together (one item may be larger alone)
IDLE_S = 3600                         # pieces nobody wrote to for this long go first when staging is full
ITEM_FILE = "item.json"
SHA256 = re.compile(r"^[0-9a-f]{64}\Z")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# What a Windows disk cannot hold in a name (a file made on a Mac or on Linux may have it): refused up front, so a
# change never fails half way on the computer that receives it.
_WINDOWS_CHARS = re.compile(r'[<>:"|?*]')
_WINDOWS_RESERVED = re.compile(r"^(con|prn|aux|nul|com[0-9\u00b9\u00b2\u00b3]|lpt[0-9\u00b9\u00b2\u00b3]|conin\$|conout\$)"
                               r"(\..*)?\Z", re.IGNORECASE)


class FileRefusal(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def path_error(path: object) -> str | None:
    """Why `path` cannot be a file of an item: it must stay inside the item's own folder."""
    if not isinstance(path, str) or not path or len(path) > PATH_MAX:
        return "bad_path"
    if path.startswith("/") or "\\" in path or _CONTROL.search(path) or ":" in path.split("/", 1)[0]:
        return "bad_path"
    parts = path.split("/")
    if len(parts) > DEPTH_MAX:
        return "bad_path"
    for part in parts:
        if part in ("", ".", "..") or len(part.encode("utf-8", "replace")) > PART_MAX:
            return "bad_path"
        if part.lower() == ".git" or part.lower().startswith(".git/"):
            return "bad_path"
        if _WINDOWS_CHARS.search(part) or part[-1] in ". " or _WINDOWS_RESERVED.match(part):
            return "bad_path"  # a name some computer of the person's cannot hold
        if part.endswith((".nix-sync-tmp", ".nix-sync-old")):
            return "bad_path"  # the receiver's own names while it writes
    return None


def check_listing(files: object) -> list[dict]:
    """The `files` list an item's data carries: [{path, size, sha256}], within the limits. FileRefusal otherwise."""
    if not isinstance(files, list) or len(files) > FILES_MAX:
        raise FileRefusal("too_many_files")
    total, seen, out = 0, set(), []
    for f in files:
        if not isinstance(f, dict) or set(f) - {"path", "size", "sha256"}:
            raise FileRefusal("bad_files")
        path, size, sha = f.get("path"), f.get("size"), f.get("sha256")
        if path_error(path):
            raise FileRefusal("bad_path")
        folded = path.casefold()
        if folded in seen:
            raise FileRefusal("bad_path")
        seen.add(folded)
        if isinstance(size, bool) or not isinstance(size, int) or not 0 <= size <= FILE_MAX:
            raise FileRefusal("too_large")
        if not isinstance(sha, str) or not SHA256.match(sha):
            raise FileRefusal("bad_files")
        total += size
        if total > ITEM_MAX:
            raise FileRefusal("too_large")
        out.append({"path": path, "size": size, "sha256": sha})
    return out


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _key(set_id: str, item_id: str, stamp: str) -> str:
    return hashlib.sha256(f"{set_id}\0{item_id}\0{stamp}".encode()).hexdigest()[:40]


def _name(path: str) -> str:
    return hashlib.sha256(path.encode("utf-8")).hexdigest()


class Staging:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def folder(self, set_id: str, item_id: str, stamp: str) -> Path:
        return self.root / _key(set_id, item_id, stamp)

    def _state(self, folder: Path) -> dict:
        try:
            found = json.loads((folder / "files.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return found if isinstance(found, dict) else {}

    def _keep_state(self, folder: Path, state: dict) -> None:
        tmp = folder / f".files.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
        os.replace(tmp, folder / "files.json")

    def _folders(self) -> list[Path]:
        try:
            return [c for c in self.root.iterdir() if c.is_dir()]
        except OSError:
            return []

    @staticmethod
    def _declared(folder: Path, state: dict | None = None) -> int:
        found = state if state is not None else Staging._state_of(folder)
        return sum(int(e.get("size") or 0) for e in found.values() if isinstance(e, dict))

    @staticmethod
    def _state_of(folder: Path) -> dict:
        try:
            found = json.loads((folder / "files.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return found if isinstance(found, dict) else {}

    def _drop_older(self, set_id: str, item_id: str, keep: Path) -> None:
        """A newer version of an item makes the pieces of its older ones useless."""
        for child in self._folders():
            if child == keep:
                continue
            try:
                found = json.loads((child / ITEM_FILE).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(found, dict) and found.get("set") == set_id and found.get("item") == item_id:
                shutil.rmtree(child, ignore_errors=True)

    def _room(self, folder: Path, adding: int, now: float) -> bool:
        """Whether `adding` more declared bytes (and, for a new folder, one more item) fit; idle pieces of other
        items go first when they do not."""
        for attempt in range(2):
            others = [c for c in self._folders() if c != folder]
            total = sum(self._declared(c) for c in others) + self._declared(folder) + adding
            new_item = not folder.exists()
            if total <= STAGING_MAX and (not new_item or len(others) < STAGED_ITEMS_MAX):
                return True
            if attempt == 0:
                for child in others:
                    try:
                        if now - child.stat().st_mtime > IDLE_S:
                            shutil.rmtree(child, ignore_errors=True)
                    except OSError:
                        pass
        return False

    def write(self, set_id: str, item_id: str, stamp: str, path: str, size: int, sha256: str, offset: int,
              data_b64: str, have: Path | None = None) -> dict:
        """One piece. `have`: a local file this provider already holds with that SHA-256 (the file is complete at
        once, copied). Answers `{path, received, complete}`; FileRefusal for a piece that cannot be taken."""
        if path_error(path):
            raise FileRefusal("bad_path")
        if isinstance(size, bool) or not isinstance(size, int) or not 0 <= size <= FILE_MAX:
            raise FileRefusal("too_large")
        if not isinstance(sha256, str) or not SHA256.match(sha256):
            raise FileRefusal("bad_hash")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise FileRefusal("bad_offset")
        if not isinstance(data_b64, str) or len(data_b64) > 4 * (PIECE_MAX // 3 + 1):
            raise FileRefusal("piece_too_large")
        try:
            data = base64.b64decode(data_b64.encode("ascii"), validate=True)
        except (binascii.Error, ValueError, UnicodeEncodeError):
            raise FileRefusal("bad_piece") from None
        if len(data) > PIECE_MAX:
            raise FileRefusal("piece_too_large")
        folder = self.folder(set_id, item_id, stamp)
        state = self._state(folder)
        entry = state.get(path)
        fresh = not isinstance(entry, dict) or entry.get("size") != size or entry.get("sha256") != sha256
        if fresh:
            kept = self._declared(folder, {k: v for k, v in state.items() if k != path})
            if kept + size > ITEM_MAX:
                raise FileRefusal("too_large")
            if not folder.exists():
                self._drop_older(set_id, item_id, folder)
            before = int(entry.get("size") or 0) if isinstance(entry, dict) else 0
            if not self._room(folder, size - before, time.time()):
                return {"path": path, "received": 0, "complete": False, "error": "staging_full"}
        if not folder.exists():
            folder.mkdir(parents=True, exist_ok=True)
            tmp = folder / f".item.{os.getpid()}.tmp"
            tmp.write_text(json.dumps({"set": set_id, "item": item_id, "stamp": stamp}), encoding="utf-8")
            os.replace(tmp, folder / ITEM_FILE)
        if fresh:
            entry = {"size": size, "sha256": sha256, "received": 0, "complete": False}
            try:
                (folder / _name(path)).unlink()
            except FileNotFoundError:
                pass
        part = folder / _name(path)
        if not entry["complete"] and have is not None and have.is_file():
            shutil.copyfile(have, part)
            entry["received"] = size
        received = int(entry["received"])
        if not entry["complete"] and data and offset == received:
            if received + len(data) > size:
                raise FileRefusal("past_the_end")
            with open(part, "ab") as f:
                f.write(data)
            received += len(data)
            entry["received"] = received
        if not entry["complete"] and received >= size:
            if not part.exists():
                part.write_bytes(b"")
            if sha256_file(part) == sha256:
                entry["complete"] = True
            else:
                part.unlink()
                entry["received"] = 0
                state[path] = entry
                self._keep_state(folder, state)
                return {"path": path, "received": 0, "complete": False, "error": "hash_mismatch"}
        state[path] = entry
        self._keep_state(folder, state)
        return {"path": path, "received": int(entry["received"]), "complete": bool(entry["complete"])}

    def complete(self, set_id: str, item_id: str, stamp: str, files: list[dict]) -> dict[str, Path] | None:
        """{path: staged file} when every file of `files` arrived whole and verified, else None."""
        folder = self.folder(set_id, item_id, stamp)
        state = self._state(folder)
        out = {}
        for f in files:
            entry = state.get(f["path"])
            part = folder / _name(f["path"])
            if not isinstance(entry, dict) or not entry.get("complete") or entry.get("sha256") != f["sha256"] or \
                    entry.get("size") != f["size"] or not part.is_file():
                return None
            out[f["path"]] = part
        return out

    def missing(self, set_id: str, item_id: str, stamp: str, files: list[dict]) -> list[str]:
        folder = self.folder(set_id, item_id, stamp)
        state = self._state(folder)
        return [f["path"] for f in files if not (isinstance(state.get(f["path"]), dict)
                                               and state[f["path"]].get("complete")
                                               and state[f["path"]].get("sha256") == f["sha256"])]

    def drop(self, set_id: str, item_id: str, stamp: str) -> None:
        shutil.rmtree(self.folder(set_id, item_id, stamp), ignore_errors=True)

    def sweep(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        try:
            children = list(self.root.iterdir())
        except OSError:
            return
        for child in children:
            try:
                if child.is_dir() and now - child.stat().st_mtime > STALE_S:
                    shutil.rmtree(child, ignore_errors=True)
            except OSError:
                pass


def read_piece(path: Path, offset: object, length: object) -> tuple[bytes, int]:
    """Up to `length` bytes of `path` from `offset` (at most PIECE_MAX), and the file's size."""
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise FileRefusal("bad_offset")
    if length is None:
        length = PIECE_MAX
    if isinstance(length, bool) or not isinstance(length, int) or not 1 <= length <= PIECE_MAX:
        raise FileRefusal("bad_length")
    size = path.stat().st_size
    with open(path, "rb") as f:
        f.seek(min(offset, size))
        return f.read(length), size
