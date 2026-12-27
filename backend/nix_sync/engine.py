"""`nix.sync@1`, the provider's side: the operations, who may call them, and the checks of everything received.

A plugin that has something that travels gives an `Adapter` (its sets, how to read an item, how to apply a received
change, and, for a provider that finds its changes by comparing states, a `scan`) and serves `Engine(...).table()` as
`nix.sync@1`. The journal (journal.py) keeps the order and the stamps; this file keeps the rules that are the same for
every provider. Design: docs/superpowers/specs/2026-12-13-orbit-sync-contract.md.

Who may call (the base proves which plugin calls; ech0_plugin.platform.door decides who is behind it):
- `changes`, `apply`, `files.read`, `files.write`: only the mover, which is the plugin named `orbit` AND the principal
  provider of `nix.orbit@1`, with no requester or one that is a plugin's or an own device's (`who` "plugin" or
  "device", never a guest). The AI, another plugin, a page and a guest are refused. The name is required besides the
  principal because the base lets any plugin that provides a contract name itself its principal (the base's own
  operation for choosing one); the runtime tells a provider no author or key of its caller, so the name is what can be checked here.
- `describe`: anybody (it says only what sets there are).
- `items`: anybody but the AI, someone outside and a guest.
- `scope.set`: the person's own click at a screen (the principal door's `who: owner`, `click: true`, not through
  Orbit), as the plugins' other owner-only writes.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import sqlite3
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import clock as hlc
from . import files as files_rules
from .files import FileRefusal, Staging, check_listing, path_error, read_piece
from .journal import Journal

CONTRACT = ("nix.sync", 1)
MOVER = ("nix.orbit", 1)
MOVER_NAME = "orbit"  # NIX's mover; a plugin of that name is the store's, and one name is one plugin in a home

SET_ID = re.compile(r"^[a-z][a-z0-9_-]{0,39}\Z")
# Any printable text without spaces or slashes (a subject is named by its slug, in any alphabet), 256 at most.
ITEM_ID = re.compile(r"^[^\s/\\\x00-\x1f\x7f-\x9f]{1,256}\Z")
SOURCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}\Z")
# `<epoch>:<position>`, and after the first change given `:<its stamp>:<its id, base64url>`: the anchor, which tells
# a journal brought back from a copy (that item is not there, or older) from one that only moved on.
CURSOR = re.compile(r"^([0-9a-f]{16}):(0|[1-9][0-9]{0,17})(?::([0-9]{15}\.[0-9]{5}\.[0-9a-f]{16}):([A-Za-z0-9_-]{1,1400}))?\Z")
CHOICES = ("always", "per_item")
SCOPES = ("all", "here")
LIMIT_DEFAULT, LIMIT_MAX = 100, 500
DATA_MAX = 1024 * 1024            # one change's data, as compact JSON
PAGE_BYTES = 4 * 1024 * 1024      # one `changes` answer's data, together
APPLY_MAX = 500                   # changes in one `apply`
FUTURE_MS = hlc.FUTURE_MS         # a stamp further ahead of this device's clock is answered "later"
# A change answered "later" is not refused: the mover keeps the page's cursor where it was and brings it again.
LATER = ("busy", "failed", "stamp_in_future", "files_missing")
# The mark of a per-item set's item that exists here, «Solo aquí», when another device sent a different one under its
# name: it was kept, and `items` says so in words.
SAME_NAME = "same_name"
SAME_NAME_WHY = {
    "code": SAME_NAME,
    "es": "Otra de tus computadoras tiene uno distinto con este mismo nombre: cámbiale el nombre a uno de los dos para "
          "que viajen ambos",
    "en": "Another of your computers has a different one with this same name: rename one of them so both can travel",
}
TOMBSTONE_MS = 180 * 24 * 3600 * 1000

WORDS = {
    "not_mover": ("esto solo lo pide Orbit, entre tus computadoras", "only Orbit asks this, between your computers"),
    "not_yours": ("esto solo lo cambias tú, desde tu pantalla de ECH0", "only you change this, from your ECH0 screen"),
    "not_for_you": ("esto no es para quien lo pide", "this is not for whoever asks"),
    "unknown_set": ("no existe ese conjunto", "there is no such set"),
    "bad_request": ("la petición no se entiende", "the request cannot be read"),
    "per_item_only": ("ese conjunto no se elige por elemento", "that set is not chosen item by item"),
    "unknown_item": ("no existe ese elemento", "there is no such item"),
    "cannot_travel": ("eso no puede ir a tus otras computadoras", "that cannot go to your other computers"),
    "no_files": ("ese elemento no tiene archivos", "that item has no files"),
    "busy": ("está ocupado ahora: se intentará de nuevo", "it is busy now: it will try again"),
}


def words(code: str, detail: str | None = None) -> str:
    es, en = WORDS.get(code, (code, code))
    text = f"[{code}] {es} · {en}"
    return f"{text} ({detail})" if detail else text


class Bad(Exception):
    """A received change that cannot be applied: refused alone, the rest of the batch goes on."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class SetSpec:
    id: str
    title: Mapping[str, str]
    choice: str
    order: int
    default_scope: str | None = None
    files: bool = False

    def describe(self) -> dict:
        out = {"id": self.id, "title": dict(self.title), "choice": self.choice, "order": self.order}
        if self.choice == "per_item":
            out["default_scope"] = self.default_scope
        if self.files:
            out["files"] = True
        return out


@dataclass(frozen=True)
class Seen:
    """An item as a provider that compares states finds it now (`Adapter.scan`)."""

    id: str
    hash: str
    wall_ms: int | None = None
    default: bool = False  # a factory value nobody chose: registered with the floor stamp, any real version wins
    # When the person chose this value, for a provider that keeps it (1: at an unknown time, just above the floor).
    # A journal that has no entry for the item yet (new, or reset) registers it at that time, never as new: an old
    # choice never wins over a newer one made on another device meanwhile.
    chosen_ms: int | None = None


@dataclass
class Item:
    """An item of a per-item set, for the person's screen (`items`). `title` is what the person reads for it (text or
    `{es, en}`); without one, `name` is (`items` gives it as `title` then)."""

    id: str
    name: str
    can_travel: bool = True
    why: Mapping[str, str] | None = None
    state: Mapping[str, Any] | None = None
    title: Any = None


class Adapter:
    """What a provider gives the engine. Every method runs with the journal's lock held."""

    sets: tuple[SetSpec, ...] = ()

    def scan(self, set_id: str) -> Iterable[Seen] | None:
        """The items as they are now, for a provider that finds its changes by comparing (None: triggers do it)."""
        return None

    def gone(self, set_id: str, item_id: str) -> str:
        """An item the scan no longer finds: "delete" (a deletion travels), "keep" (nothing travels; the item is
        forgotten here) or "hold" (nothing changes: the provider still answers `read` for it, as the store does for a
        plugin wanted here and not installed yet, which this device still passes on)."""
        return "delete"

    def read(self, set_id: str, item_id: str) -> dict | None:
        """The item's data now, or None when it is gone."""
        raise NotImplementedError

    def deleted_data(self, set_id: str, item_id: str, note: str | None) -> dict | None:
        """What a deletion carries (its note, as data), or None."""
        if not note:
            return None
        try:
            found = json.loads(note)
        except ValueError:
            return None
        return found if isinstance(found, dict) else None

    def check(self, set_id: str, item_id: str, deleted: bool, data: dict | None) -> dict | None:
        """The received data, cleaned, or Bad(reason)."""
        return data

    def apply(self, set_id: str, item_id: str, deleted: bool, data: dict | None, stamp: str,
              journal: Journal, staged: dict[str, Path] | None) -> tuple[str, str | None, str | None]:
        """Write the received change, inside `journal.tx(applying=True)`: ("applied", hash, note), ("changed", hash,
        note) when a rule of the provider wrote it otherwise than received (it then travels back as a local write),
        or ("kept", None, None). Raise Bad to refuse it."""
        raise NotImplementedError

    def after_apply(self, set_id: str, applied: list[str]) -> None:
        """After a batch: tell the plugin's own listeners (outside the lock)."""

    def items(self, set_id: str) -> list[Item]:
        return []

    def files_of(self, set_id: str, item_id: str) -> dict[str, Path] | None:
        """For a set with files: {path: the file on this device} of the item now."""
        return None

    def local_file(self, sha256: str) -> Path | None:
        """A file this device already holds with that SHA-256 (no need to receive it), or None."""
        return None

    def has(self, set_id: str, item_id: str) -> bool | None:
        """Whether this device holds the item now, for a per-item set whose items exist before its scan sees them
        (artifacts: a folder). None: the journal says."""
        return None

    def scope_chosen(self, set_id: str, item_id: str, scope: str) -> None:
        """The person chose `scope` for the item at their screen (`scope.set`): a provider that waits for the person
        on an item (a confirmation here) acts on it."""

    def local_scope(self, set_id: str, item_id: str, scope: str | None, mark: str | None) -> str | None:
        """A provider's own reason an item stays here whatever the person chose (marketplace: removed here)."""
        return None

    def epoch_check(self, journal: Journal) -> None:
        """Before each operation: rotate the epoch when the provider's data was reset or restored."""


def _int(value: object, default: int, low: int, high: int, name: str) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise_invalid(f"{name} is a whole number from {low} to {high}")
    return int(value)


def raise_invalid(detail: str) -> None:
    from ech0_plugin import errors

    raise errors.Invalid(words("bad_request", detail))


def raise_refused(code: str, detail: str | None = None) -> None:
    from ech0_plugin import errors

    raise errors.Refused(words(code, detail))


def compact(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


@dataclass
class Engine:
    ctx: Any
    adapter: Adapter
    journal: Journal
    staging: Staging | None = None
    wall: Callable[[], int] = hlc.now_ms
    log: Callable[[str], None] = field(default=lambda line: None)

    def __post_init__(self) -> None:
        self._sets = {s.id: s for s in self.adapter.sets}
        self._last_prune = 0
        # One wall clock for the engine and its journal (a test that sets `engine.wall` moves both).
        self.journal._wall = lambda: self.wall()

    # ---- the table --------------------------------------------------------------------------------------------------

    def table(self) -> dict[str, Callable[..., Any]]:
        return {name: getattr(self, method) for name, method in OPERATIONS.items()}

    # ---- who may call -----------------------------------------------------------------------------------------------

    def _mover_only(self) -> None:
        ctx = self.ctx
        try:
            caller = ctx.caller()
            mover = ctx.principal(*MOVER)
        except Exception:  # noqa: BLE001 - no directory: nobody is the mover
            caller, mover = None, None
        if not mover or caller != mover or caller != MOVER_NAME:
            raise_refused("not_mover")
        found = ctx.requester()
        if found is None:
            return
        if not isinstance(found, Mapping) or found.get("who") not in ("plugin", "device") or \
                found.get("relation") not in (None, "own") or found.get("guest") is not None:
            raise_refused("not_mover")

    def _not_agent(self) -> None:
        from ech0_plugin.platform import door

        raw = self.ctx.requester()
        if isinstance(raw, Mapping) and (raw.get("relation") not in (None, "own") or raw.get("guest") is not None):
            raise_refused("not_for_you")
        if door.asked_by(self.ctx).get("who") in ("agent", "outside"):
            raise_refused("not_for_you")

    def _owner_click(self) -> None:
        from ech0_plugin.platform import door

        found = door.asked_by(self.ctx)
        if found.get("who") != "owner" or found.get("click") is not True or found.get("via") == "orbit":
            raise_refused("not_yours")

    # ---- shared checks ----------------------------------------------------------------------------------------------

    def _set(self, set_id: object) -> SetSpec:
        if not isinstance(set_id, str) or not SET_ID.match(set_id):
            raise_invalid("set")
        spec = self._sets.get(set_id)
        if spec is None:
            raise_refused("unknown_set")
        return spec

    def _effective_scope(self, spec: SetSpec, item_id: str, scopes: Mapping[str, tuple] | None = None) -> str:
        if spec.choice != "per_item":
            return "all"
        scope, mark = scopes.get(item_id, (None, None)) if scopes is not None else self.journal.scope(spec.id, item_id)
        if self.adapter.local_scope(spec.id, item_id, scope, mark):
            return "here"
        return scope or spec.default_scope or "here"

    def _settle(self) -> None:
        """Before reading or writing: a restored provider rotates its epoch, every compared set is looked at, every
        pending local write is stamped, old deletions are forgotten (once an hour)."""
        self.journal.check_restored()
        self.adapter.epoch_check(self.journal)
        for spec in self.adapter.sets:
            self._scan(spec)
        self.journal.stamp_pending()
        now = self.wall()
        if now - self._last_prune > 3600 * 1000:
            self._last_prune = now
            self.journal.prune(now - TOMBSTONE_MS)
            if self.staging is not None:
                self.staging.sweep()

    def _scan(self, spec: SetSpec) -> None:
        current = self.adapter.scan(spec.id)
        if current is None:
            return
        known = self.journal.entries(spec.id)
        with self.journal.tx():
            for seen in current:
                entry = known.pop(seen.id, None)
                if entry is not None and not entry.deleted and entry.hash == seen.hash:
                    continue
                if entry is not None and entry.deleted and spec.choice == "per_item":
                    # A new item reusing the name of one that is gone starts at the default, never with the old
                    # item's choice (the choice stays until then, so the deletion itself still travels and relays).
                    self.journal.set_scope(spec.id, seen.id, None, None)
                stamp = None
                if entry is None and seen.default:
                    stamp = hlc.floor(self.journal.node)
                elif entry is None and seen.chosen_ms is not None:
                    at = max(1, min(int(seen.chosen_ms), int(self.wall()) + hlc.FUTURE_MS))
                    stamp = hlc.make(at, 0, self.journal.node)
                self.journal.record_local(spec.id, seen.id, wall_ms=seen.wall_ms, hash=seen.hash, stamp=stamp)
            for item_id, entry in known.items():
                if entry.deleted:
                    continue
                verdict = self.adapter.gone(spec.id, item_id)
                if verdict == "hold":
                    continue
                if verdict == "delete":
                    self.journal.record_local(spec.id, item_id, deleted=True)
                else:
                    # Nothing travels; the item is forgotten here (a later return is a new local write).
                    self.journal.con.execute("DELETE FROM nix_sync_log WHERE set_id = ? AND item_id = ?",
                                             (spec.id, item_id))

    # ---- describe ---------------------------------------------------------------------------------------------------

    def describe(self) -> dict:
        """The sets, each with this provider's epoch now: when it changes, the mover drops every cursor to and from
        this device for that set (this device's journal was restored or reset, or it is a copy)."""
        with self.journal.lock:
            self.journal.check_restored()
            epoch = self.journal.epoch
        return {"sets": [{**s.describe(), "epoch": epoch}
                         for s in sorted(self.adapter.sets, key=lambda s: (s.order, s.id))]}

    def _anchored(self, spec: SetSpec, stamp: str | None, coded: str | None) -> bool:
        """Whether the cursor's anchor (the last item it gave, at its stamp then) is still here, as new or newer: an
        item only ever moves on. Gone or older: this journal was brought back from a copy."""
        if stamp is None or coded is None:
            return True
        try:
            item_id = base64.urlsafe_b64decode(coded + "=" * (-len(coded) % 4)).decode("utf-8")
        except (binascii.Error, ValueError, UnicodeDecodeError):
            return False
        entry = self.journal.get(spec.id, item_id)
        return entry is not None and (entry.stamp is None or entry.stamp >= stamp)

    @staticmethod
    def _cursor(epoch: str, pos: int, anchor: tuple[str, str] | None) -> str:
        if anchor is None:
            return f"{epoch}:{pos}"
        coded = base64.urlsafe_b64encode(anchor[1].encode("utf-8")).decode("ascii").rstrip("=")
        return f"{epoch}:{pos}:{anchor[0]}:{coded}"

    # ---- changes ----------------------------------------------------------------------------------------------------

    def changes(self, set: object = None, since: object = None, limit: object = None) -> dict:  # noqa: A002
        self._mover_only()
        spec = self._set(set)
        limit_ = _int(limit, LIMIT_DEFAULT, 1, LIMIT_MAX, "limit")
        if since is not None and (not isinstance(since, str) or not CURSOR.match(since)):
            raise_invalid("since")
        with self.journal.lock:
            self._settle()
            epoch = self.journal.epoch
            after = 0
            anchor: tuple[str, str] | None = None
            if since is not None:
                found = CURSOR.match(since)
                after = int(found.group(2))
                if found.group(1) != epoch or after > self.journal.max_pos() or \
                        not self._anchored(spec, found.group(3), found.group(4)):
                    if found.group(1) == epoch:
                        # The journal went back (restored from a copy): nobody may trust its positions, to or from
                        # this device.
                        epoch = self.journal.rotate_epoch()
                    return {"changes": [], "cursor": f"{epoch}:0", "more": True, "start_over": True}
                if found.group(3) is not None:
                    anchor = (found.group(3), base64.urlsafe_b64decode(
                        found.group(4) + "=" * (-len(found.group(4)) % 4)).decode("utf-8"))
            rows = self.journal.page(spec.id, after, limit_ + 1)
            more = len(rows) > limit_
            rows = rows[:limit_]
            scopes = self.journal.scopes(spec.id) if spec.choice == "per_item" else None
            out: list[dict] = []
            size = 0
            last = after
            with_files, file_bytes = 0, 0
            for entry in rows:
                if entry.stamp is None:  # written after the stamping above: the next page has it
                    more = True
                    break
                if self._effective_scope(spec, entry.item_id, scopes) != "all":
                    last = entry.pos
                    continue
                change: dict = {"id": entry.item_id, "stamp": entry.stamp, "deleted": entry.deleted}
                if entry.deleted:
                    data = self.adapter.deleted_data(spec.id, entry.item_id, entry.note)
                else:
                    data = self.adapter.read(spec.id, entry.item_id)
                    if data is None:  # gone after it was recorded: its deletion comes at a later position
                        last = entry.pos
                        continue
                if data is not None:
                    encoded = len(compact(data).encode("utf-8"))
                    if encoded > DATA_MAX:
                        self.log(f"sync: {spec.id}/{entry.item_id[:80]} is too large to travel ({encoded} bytes)")
                        last = entry.pos
                        continue
                    if out and size + encoded > PAGE_BYTES:
                        more = True
                        break
                    if spec.files:
                        # The receiver keeps the files of a whole page before applying it: a page holds no more
                        # items with files, nor bytes of them, than its staging takes at once.
                        listed = data.get("files") if isinstance(data, dict) else None
                        weight = sum(int(f.get("size") or 0) for f in listed if isinstance(f, dict)) \
                            if isinstance(listed, list) else 0
                        if out and (with_files + 1 > files_rules.STAGED_ITEMS_MAX or
                                    file_bytes + weight > files_rules.PAGE_FILE_BYTES):
                            more = True
                            break
                        with_files, file_bytes = with_files + 1, file_bytes + weight
                    size += encoded
                    change["data"] = data
                out.append(change)
                last = entry.pos
            if last != after:
                given = next(e for e in rows if e.pos == last)
                anchor = (str(given.stamp), given.item_id)
            return {"changes": out, "cursor": self._cursor(epoch, last, anchor), "more": more}

    # ---- apply ------------------------------------------------------------------------------------------------------

    def apply(self, set: object = None, changes: object = None, source: object = None) -> dict:  # noqa: A002
        self._mover_only()
        spec = self._set(set)
        if not isinstance(changes, list) or len(changes) > APPLY_MAX:
            raise_invalid(f"changes is a list of at most {APPLY_MAX}")
        if source is not None and (not isinstance(source, str) or not SOURCE.match(source)):
            raise_invalid("source")
        applied: list[str] = []
        kept = 0
        refused: list[dict] = []
        later: list[dict] = []
        with self.journal.lock:
            try:
                self._settle()
            except sqlite3.OperationalError as err:
                if not busy(err):
                    raise
                from ech0_plugin import errors

                raise errors.Failed(words("busy")) from None
            limit_ms = self.wall() + FUTURE_MS
            for n, raw in enumerate(changes):
                shown = shown_id(raw)
                try:
                    outcome = self._apply_one(spec, raw, limit_ms)
                except Bad as err:
                    (later if err.reason in LATER else refused).append({"id": shown, "reason": err.reason})
                    continue
                except Exception as err:  # noqa: BLE001 - one change's trouble never stops the batch
                    if busy(err):
                        # The store is locked by another writer: the rest of the batch waits for the next round, at
                        # once (never one lock wait per change).
                        later += [{"id": shown_id(r), "reason": "busy"} for r in changes[n:]]
                        break
                    self.log(f"sync: {spec.id}/{(shown or '?')[:80]} failed: {type(err).__name__}: {err}")
                    later.append({"id": shown, "reason": "failed"})
                    continue
                if outcome == "applied":
                    applied.append(raw["id"])
                else:
                    kept += 1
        if applied:
            try:
                self.adapter.after_apply(spec.id, applied)
            except Exception as err:  # noqa: BLE001 - the changes are written; a listener's trouble is not theirs
                self.log(f"sync: after {spec.id}: {type(err).__name__}: {err}")
        return {"applied": len(applied), "kept": kept, "refused": refused, "later": later}

    def _kept_here(self, spec: SetSpec, item_id: str, deleted: bool) -> bool:
        """Whether a received change of a per-item set must leave this device's item alone: the person keeps it here
        (chosen, or a provider's own reason), or this device has its own item of that name whose scope, chosen or by
        default, is «Solo aquí» (never shared: another device's item of that name is another thing). The second case
        is marked, so `items` tells the person to rename one."""
        scope, mark = self.journal.scope(spec.id, item_id)
        if scope == "here" or self.adapter.local_scope(spec.id, item_id, scope, mark):
            return True
        exists = self.adapter.has(spec.id, item_id)
        if exists is None:
            here = self.journal.get(spec.id, item_id)
            exists = here is not None and not here.deleted
        if not exists or self._effective_scope(spec, item_id) != "here":
            if mark == SAME_NAME and not exists:
                self.journal.set_scope(spec.id, item_id, keep_scope=True, mark=None)
            return False
        if mark is None and not deleted:
            self.journal.set_scope(spec.id, item_id, keep_scope=True, mark=SAME_NAME)
        elif mark == SAME_NAME and deleted:
            self.journal.set_scope(spec.id, item_id, keep_scope=True, mark=None)  # the other one is gone
        return True

    def _apply_one(self, spec: SetSpec, raw: object, limit_ms: int) -> str:
        if not isinstance(raw, dict) or set(raw) - {"id", "stamp", "deleted", "data"}:
            raise Bad("bad_change")
        item_id, stamp, deleted, data = raw.get("id"), raw.get("stamp"), raw.get("deleted", False), raw.get("data")
        if not isinstance(item_id, str) or not ITEM_ID.match(item_id):
            raise Bad("bad_id")
        if not hlc.is_stamp(stamp):
            raise Bad("bad_stamp")
        if hlc.parse(stamp)[0] > limit_ms:
            raise Bad("stamp_in_future")
        if not isinstance(deleted, bool):
            raise Bad("bad_change")
        if data is not None:
            if not isinstance(data, dict):
                raise Bad("bad_data")
            try:
                encoded = compact(data).encode("utf-8")
            except (UnicodeEncodeError, TypeError, ValueError):
                raise Bad("bad_data") from None  # never storable as it is (a lone surrogate): refused, not later
            if len(encoded) > DATA_MAX:
                raise Bad("too_large")
        elif not deleted:
            raise Bad("bad_data")
        if spec.choice == "per_item" and self._kept_here(spec, item_id, deleted):
            return "kept"
        local = self.journal.get(spec.id, item_id)
        if local is not None and local.stamp is not None and local.stamp >= stamp:
            return "kept"  # this device's version is as new or newer: a change back at its origin, or twice
        cleaned = self.adapter.check(spec.id, item_id, deleted, data)
        staged = None
        if spec.files and not deleted:
            try:
                listing = check_listing((cleaned or {}).get("files"))
            except FileRefusal as err:
                raise Bad(err.reason) from None
            if self.staging is None:
                raise Bad("no_files")
            staged = self.staging.complete(spec.id, item_id, stamp, listing)
            if staged is None:
                raise Bad("files_missing")
        with self.journal.tx(applying=True):
            local = self.journal.get(spec.id, item_id)
            if local is not None and local.stamp is None:
                self.journal.stamp_pending()
                local = self.journal.get(spec.id, item_id)
            if local is not None and local.stamp is not None and local.stamp >= stamp:
                return "kept"
            outcome, hash_, note = self.adapter.apply(spec.id, item_id, deleted, cleaned, stamp, self.journal, staged)
            if outcome not in ("applied", "changed"):
                return "kept"
            self.journal.record_applied(spec.id, item_id, stamp, deleted=deleted, note=note, hash=hash_)
            if outcome == "changed":
                # Written, but not as received (a rule of the provider changed it): this device's version is a local
                # write, newer, and travels back.
                self.journal.record_local(spec.id, item_id, hash=hash_)
            if spec.choice == "per_item":
                scope, mark = self.journal.scope(spec.id, item_id)
                if scope is None and not deleted:
                    self.journal.set_scope(spec.id, item_id, "all", keep_mark=True)
        if staged is not None and self.staging is not None:
            self.staging.drop(spec.id, item_id, stamp)
        return "applied"

    # ---- per-item choice --------------------------------------------------------------------------------------------

    def items(self, set: object = None, after: object = None, limit: object = None) -> dict:  # noqa: A002
        self._not_agent()
        spec = self._set(set)
        if spec.choice != "per_item":
            raise_refused("per_item_only")
        limit_ = _int(limit, LIMIT_DEFAULT, 1, LIMIT_MAX, "limit")
        if after is not None and (not isinstance(after, str) or len(after) > 256):
            raise_invalid("after")
        with self.journal.lock:
            self._settle()
            scopes = self.journal.scopes(spec.id)
            found = sorted(self.adapter.items(spec.id), key=lambda i: i.id)
            if after is not None:
                found = [i for i in found if i.id > after]
            page, more = found[:limit_], len(found) > limit_
            out = []
            for item in page:
                row = {"id": item.id, "name": item.name, "title": item.title if item.title is not None else item.name,
                       "scope": self._effective_scope(spec, item.id, scopes),
                       "chosen": scopes.get(item.id, (None, None))[0] is not None, "can_travel": item.can_travel}
                if item.why:
                    row["why"] = dict(item.why)
                elif scopes.get(item.id, (None, None))[1] == SAME_NAME:
                    row["why"] = dict(SAME_NAME_WHY)
                if item.state:
                    row["state"] = dict(item.state)
                out.append(row)
        answer: dict = {"items": out, "more": more}
        if more and out:
            answer["after"] = out[-1]["id"]
        return answer

    def scope_set(self, set: object = None, id: object = None, scope: object = None) -> dict:  # noqa: A002
        self._owner_click()
        spec = self._set(set)
        if spec.choice != "per_item":
            raise_refused("per_item_only")
        if not isinstance(id, str) or not ITEM_ID.match(id):
            raise_invalid("id")
        if scope not in SCOPES:
            raise_invalid("scope is all or here")
        with self.journal.lock:
            self._settle()
            item = next((i for i in self.adapter.items(spec.id) if i.id == id), None)
            if item is None:
                raise_refused("unknown_item")
            if scope == "all" and not item.can_travel:
                raise_refused("cannot_travel")
            before = self._effective_scope(spec, id)
            _old, mark = self.journal.scope(spec.id, id)
            self.journal.set_scope(spec.id, id, scope, None if mark == SAME_NAME else mark)
            if scope == "all" and before != "all" and self.journal.get(spec.id, id) is not None:
                self.journal.touch(spec.id, id)  # announced: it goes to the other devices from now on
        self.adapter.scope_chosen(spec.id, id, scope)
        return {"id": id, "scope": scope}

    # ---- heavy content ----------------------------------------------------------------------------------------------

    def files_read(self, set: object = None, id: object = None, path: object = None,  # noqa: A002
                   offset: object = 0, length: object = None) -> dict:
        self._mover_only()
        spec = self._set(set)
        if not spec.files:
            raise_refused("no_files")
        if not isinstance(id, str) or not ITEM_ID.match(id):
            raise_invalid("id")
        if path_error(path):
            raise_invalid("path")
        with self.journal.lock:
            if self._effective_scope(spec, id) != "all":
                raise_refused("unknown_item")
            files = self.adapter.files_of(spec.id, id) or {}
            target = files.get(path)
            if target is None:
                raise_refused("unknown_item", "path")
        try:
            data, size = read_piece(target, offset, length)
        except FileRefusal as err:
            raise_invalid(err.reason)
        except OSError:
            raise_refused("unknown_item", "path")
        return {"path": path, "offset": offset, "data": base64.b64encode(data).decode("ascii"), "size": size,
                "end": offset + len(data) >= size}

    def files_write(self, set: object = None, id: object = None, stamp: object = None,  # noqa: A002
                    path: object = None, size: object = None, sha256: object = None, offset: object = 0,
                    data: object = "") -> dict:
        self._mover_only()
        spec = self._set(set)
        if not spec.files or self.staging is None:
            raise_refused("no_files")
        if not isinstance(id, str) or not ITEM_ID.match(id):
            raise_invalid("id")
        if not hlc.is_stamp(stamp):
            raise_invalid("stamp")
        with self.journal.lock:
            if spec.choice == "per_item" and self._kept_here(spec, id, False):
                # This device keeps its own item of that name: no piece is taken, and `apply` answers it kept.
                return {"path": path if isinstance(path, str) else "", "received": 0, "complete": False,
                        "error": "kept_here"}
            local = self.journal.get(spec.id, id)
            if local is not None and local.stamp is not None and local.stamp >= stamp and \
                    not path_error(path) and isinstance(size, int) and not isinstance(size, bool) and size >= 0:
                # This device already has that version or a newer one: nothing to keep, and `apply` answers it kept.
                return {"path": path, "received": size, "complete": True}
            have = self.adapter.local_file(sha256) if isinstance(sha256, str) else None
            try:
                return self.staging.write(spec.id, id, stamp, path, size, sha256, offset, data, have)
            except FileRefusal as err:
                raise_invalid(err.reason)
            except OSError as err:
                from ech0_plugin import errors

                raise errors.Failed(f"sync: the piece could not be kept: {err}") from None


def busy(err: BaseException) -> bool:
    """SQLite's answer when another writer holds the database: a passing state, never the change's fault."""
    text = str(err).lower()
    return isinstance(err, sqlite3.OperationalError) and ("locked" in text or "busy" in text)


def shown_id(raw: object) -> str | None:
    item_id = raw.get("id") if isinstance(raw, dict) else None
    return item_id if isinstance(item_id, str) and len(item_id) <= 256 else None


def lazy_table(make: Callable[[], "Engine"]) -> dict[str, Callable[..., Any]]:
    """The table of an engine made on first use (a provider whose store may not open at start answers each call with
    why, and never fails the plugin's start). Each operation keeps the engine method's signature, so the runtime
    answers a wrong argument as `invalid`."""
    import inspect

    lock = threading.Lock()
    held: dict[str, Engine] = {}

    def engine() -> Engine:
        with lock:
            if "engine" not in held:
                held["engine"] = make()
            return held["engine"]

    def operation(method: str) -> Callable[..., Any]:
        def call(**arguments: Any) -> Any:
            from ech0_plugin import errors

            try:
                made = engine()
            except errors.CallError:
                raise
            except Exception as err:  # noqa: BLE001 - boundary: the store cannot open now
                raise errors.Failed(f"sync: not available now: {type(err).__name__}: {err}") from None
            return getattr(made, method)(**arguments)

        sig = inspect.signature(getattr(Engine, method))
        call.__signature__ = sig.replace(parameters=list(sig.parameters.values())[1:])  # type: ignore[attr-defined]
        call.__name__ = method
        return call

    return {name: operation(method) for name, method in OPERATIONS.items()}


OPERATIONS = {"describe": "describe", "changes": "changes", "apply": "apply", "items": "items",
              "scope.set": "scope_set", "files.read": "files_read", "files.write": "files_write"}
