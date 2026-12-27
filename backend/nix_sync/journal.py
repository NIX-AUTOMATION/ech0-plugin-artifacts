"""The journal of `nix.sync@1`: one provider's own order of changes, in SQLite.

One row per item (`nix_sync_log`): its set, its id, its position (one more than the last and never less than the
wall clock in milliseconds: positions are not dense and never come back after a restore), its stamp, whether it is deleted, a note (what a
deletion carries) and a hash (what a provider that compares states last saw). Every local write and every applied
change moves the item to the next position (`pos`, one counter for the whole provider), so a page in position order
gives each item once, at its latest state, and a third device can receive from this one what this one got from
another.

A local write is recorded without a stamp (by a provider's own code or by SQLite triggers that cannot run Python) and
stamped later, in position order, from the wall time it was recorded with (`stamp_pending`): exactly the stamp the
clock would have given at that moment, since everything applied before it was stamped before it.

`nix_sync_meta` holds the epoch (a random id; a cursor of another epoch starts over), the node, the clock, the
position counter and `applying` (1 while a received change is written: the triggers then record nothing).

A side file beside the journal's data (`check_restored`) keeps the epoch, the last position handed out and the
identity of the database file (inode and birth time; on Windows the file index and creation time). When the database
was restored from a copy or the home was copied to another computer, the positions went back or the file is another
one: the epoch rotates (every cursor to and from this device starts over) and, for another file, the node too (two
computers never share one).
`nix_sync_scope` holds the person's per-item choice ("all" or "here") and the local marks of a provider.

The connection is the caller's (memory shares memory.db's file; the others own `nix-sync.db`), opened with
`isolation_level=None`. Every method takes `self.lock`.
"""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import clock as hlc

SCHEMA = """
CREATE TABLE IF NOT EXISTS nix_sync_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS nix_sync_log (
    set_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    pos INTEGER NOT NULL,
    stamp TEXT,
    deleted INTEGER NOT NULL DEFAULT 0,
    wall_ms INTEGER,
    note TEXT,
    hash TEXT,
    PRIMARY KEY (set_id, item_id)
);
CREATE INDEX IF NOT EXISTS nix_sync_log_pos ON nix_sync_log(set_id, pos);
CREATE INDEX IF NOT EXISTS nix_sync_log_pending ON nix_sync_log(pos) WHERE stamp IS NULL;
CREATE TABLE IF NOT EXISTS nix_sync_scope (
    set_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    scope TEXT,
    mark TEXT,
    PRIMARY KEY (set_id, item_id)
);
"""

# The SQL a trigger runs to record a local write of `<set>`/`<id expression>` (memory's triggers): the next position,
# no stamp yet, the wall time now. Only while nothing is being applied.
WALL_NOW_SQL = "CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER)"
APPLYING_SQL = "(SELECT value FROM nix_sync_meta WHERE key = 'applying') = '0'"


def trigger_body(set_id: str, id_sql: str, deleted: bool, note_sql: str = "NULL", stamp_sql: str = "NULL") -> str:
    """The SQL a provider's trigger runs for one local write. `stamp_sql`: NULL (stamped later by the clock) or a
    stamp the provider gives itself (a write that is dated in the past, see memory's imports)."""
    return (
        f"UPDATE nix_sync_meta SET value = MAX(CAST(value AS INTEGER) + 1, {WALL_NOW_SQL}) WHERE key = 'pos'; "
        "INSERT OR REPLACE INTO nix_sync_log(set_id, item_id, pos, stamp, deleted, wall_ms, note, hash) "
        f"VALUES ('{set_id}', {id_sql}, (SELECT CAST(value AS INTEGER) FROM nix_sync_meta WHERE key = 'pos'), "
        f"{stamp_sql}, {1 if deleted else 0}, {WALL_NOW_SQL}, {note_sql}, NULL);"
    )


@dataclass(frozen=True)
class Entry:
    set_id: str
    item_id: str
    pos: int
    stamp: str | None
    deleted: bool
    wall_ms: int | None
    note: str | None
    hash: str | None


AUTO = "auto"


def db_file(con: sqlite3.Connection) -> Path | None:
    """The main database file of `con`, or None (a database in memory)."""
    for row in con.execute("PRAGMA database_list").fetchall():
        if row[1] == "main":
            return Path(row[2]) if row[2] else None
    return None


def identity(path: Path | None) -> list | None:
    """What tells one file from another that has the same name and content: its inode (Windows: its file index) and
    its birth time (Windows: its creation time) where the system keeps one. The device number is left out: on
    overlay and network filesystems it changes between mounts of the same file."""
    if path is None:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    birth = getattr(st, "st_birthtime", None)
    if birth is None and os.name == "nt":
        birth = st.st_ctime
    return [int(st.st_ino), None if birth is None else int(birth * 1000)]


class Journal:
    def __init__(self, con: sqlite3.Connection, lock: threading.RLock | None = None,
                 wall=hlc.now_ms, side: Path | str | None = AUTO) -> None:
        self.con = con
        self.lock = lock or threading.RLock()
        self._wall = wall
        self.path = db_file(con)
        # The side file: given (memory keeps it in its data), or beside a journal of its own (`nix-sync-side.json`).
        if side == AUTO:
            side = self.path.with_name(self.path.stem + "-side.json") if self.path is not None else None
        self.side = Path(side) if side is not None else None
        with self.lock:
            self.con.executescript(SCHEMA)
            self._begin()
            try:
                for key, value in (("epoch", secrets.token_hex(8)), ("node", hlc.new_node()), ("hlc_ms", "0"),
                                   ("hlc_counter", "0"), ("pos", "0"), ("applying", "0")):
                    self.con.execute("INSERT OR IGNORE INTO nix_sync_meta(key, value) VALUES (?, ?)", (key, value))
                # A journal left `applying` by a crash records nothing: a fresh start always records.
                self.con.execute("UPDATE nix_sync_meta SET value = '0' WHERE key = 'applying'")
                self.con.execute("COMMIT")
            except BaseException:
                self.con.execute("ROLLBACK")
                raise
        self.fresh = self.max_pos() == 0

    # ---- transactions ------------------------------------------------------------------------------------------------

    def _begin(self) -> None:
        self.con.execute("BEGIN IMMEDIATE")

    @contextmanager
    def tx(self, applying: bool = False):
        """One write transaction; with `applying`, the triggers record nothing inside it."""
        with self.lock:
            self._begin()
            try:
                if applying:
                    self._set("applying", "1")
                yield self.con
                if applying:
                    self._set("applying", "0")
            except BaseException:
                self.con.execute("ROLLBACK")
                raise
            else:
                self.con.execute("COMMIT")

    # ---- meta ---------------------------------------------------------------------------------------------------------

    def _get(self, key: str) -> str | None:
        row = self.con.execute("SELECT value FROM nix_sync_meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def _set(self, key: str, value: str) -> None:
        self.con.execute("INSERT INTO nix_sync_meta(key, value) VALUES (?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, str(value)))

    def meta(self, key: str) -> str | None:
        with self.lock:
            return self._get(key)

    def set_meta(self, key: str, value: str) -> None:
        with self.tx():
            self._set(key, value)

    @property
    def epoch(self) -> str:
        return str(self.meta("epoch"))

    @property
    def node(self) -> str:
        return str(self.meta("node"))

    def rotate_epoch(self, new_node: bool = False) -> str:
        """A new epoch: every cursor handed out before starts over (after a reset or a restore). `new_node`: this
        journal may be a copy on another computer, which must never stamp with the original's node."""
        epoch = secrets.token_hex(8)
        with self.tx():
            self._set("epoch", epoch)
            if new_node:
                self._set("node", hlc.new_node())
        self._keep_side(epoch)
        return epoch

    def _read_side(self) -> dict:
        try:
            found = json.loads(self.side.read_text(encoding="utf-8"))
        except (OSError, ValueError, AttributeError):
            return {}
        return found if isinstance(found, dict) else {}

    def _keep_side(self, epoch: str) -> None:
        if self.side is None:
            return
        state = {"epoch": epoch, "pos": self.max_pos(), "identity": identity(self.path)}
        if self._read_side() == state:
            return
        try:
            self.side.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.side.with_name(self.side.name + ".tmp")
            tmp.write_text(json.dumps(state), encoding="utf-8")
            os.replace(tmp, self.side)
        except OSError:
            pass

    def check_restored(self) -> bool:
        """Before each operation: whether this journal was brought back from a copy (its positions went back from
        the last one handed out) or is another file than the one the side file knew (restored over, or the home
        copied to another computer). Then the epoch rotates, and for another file the node too. True when it did."""
        with self.lock:
            if self.side is None:
                return False
            epoch, top = self.epoch, self.max_pos()
            seen = self._read_side()
            back = seen.get("epoch") == epoch and isinstance(seen.get("pos"), int) and top < seen["pos"]
            mine = identity(self.path)
            other = seen.get("epoch") == epoch and seen.get("identity") is not None and mine is not None and \
                seen.get("identity") != mine
            if back or other:
                self.rotate_epoch(new_node=other)
                return True
            self._keep_side(epoch)
            return False

    def max_pos(self) -> int:
        with self.lock:
            return int(self._get("pos") or 0)

    def _clock(self) -> hlc.Clock:
        return hlc.Clock(str(self._get("node")), int(self._get("hlc_ms") or 0), int(self._get("hlc_counter") or 0))

    def _keep_clock(self, c: hlc.Clock) -> None:
        self._set("hlc_ms", str(c.ms))
        self._set("hlc_counter", str(c.counter))

    def _next_pos(self) -> int:
        """The next position: one more than the last, and never less than the wall clock in milliseconds, so a
        journal brought back from a copy never hands out again a position it gave before (a cursor kept elsewhere
        then misses nothing that is written after the restore)."""
        self.con.execute("UPDATE nix_sync_meta SET value = MAX(CAST(value AS INTEGER) + 1, ?) WHERE key = 'pos'",
                         (int(self._wall()),))
        return int(self._get("pos"))

    # ---- entries ------------------------------------------------------------------------------------------------------

    @staticmethod
    def _entry(row) -> Entry | None:
        if row is None:
            return None
        return Entry(row[0], row[1], int(row[2]), row[3], bool(row[4]), row[5], row[6], row[7])

    _COLUMNS = "set_id, item_id, pos, stamp, deleted, wall_ms, note, hash"

    def get(self, set_id: str, item_id: str) -> Entry | None:
        with self.lock:
            return self._entry(self.con.execute(
                f"SELECT {self._COLUMNS} FROM nix_sync_log WHERE set_id = ? AND item_id = ?",
                (set_id, item_id)).fetchone())

    def record_local(self, set_id: str, item_id: str, *, deleted: bool = False, wall_ms: int | None = None,
                     note: str | None = None, hash: str | None = None, stamp: str | None = None) -> None:
        """A local write: the next position, stamped later (`stamp_pending`) unless `stamp` is given (a floor stamp
        for a factory default). Call inside `tx()` or alone."""
        def write() -> None:
            self.con.execute(
                f"INSERT OR REPLACE INTO nix_sync_log({self._COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (set_id, item_id, self._next_pos(), stamp, 1 if deleted else 0,
                 int(self._wall() if wall_ms is None else wall_ms), note, hash))

        with self.lock:
            if self.con.in_transaction:
                write()
            else:
                with self.tx():
                    write()

    def record_applied(self, set_id: str, item_id: str, stamp: str, *, deleted: bool, note: str | None = None,
                       hash: str | None = None) -> None:
        """A received change, written: the next position with the sender's stamp, and the clock moves past it.
        Inside `tx()`."""
        c = self._clock()
        c.seen(stamp, int(self._wall()))
        self._keep_clock(c)
        self.con.execute(
            f"INSERT OR REPLACE INTO nix_sync_log({self._COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (set_id, item_id, self._next_pos(), stamp, 1 if deleted else 0, int(self._wall()), note, hash))

    def touch(self, set_id: str, item_id: str) -> None:
        """The item takes the next position with the stamp it has (it is announced again: a "here" item becoming
        "all"). Inside `tx()` or alone."""
        def write() -> None:
            self.con.execute("UPDATE nix_sync_log SET pos = ? WHERE set_id = ? AND item_id = ?",
                             (self._next_pos(), set_id, item_id))

        with self.lock:
            if self.con.in_transaction:
                write()
            else:
                with self.tx():
                    write()

    def stamp_pending(self) -> int:
        """Stamp every local write recorded without one, in position order. Returns how many."""
        with self.lock:
            if self.con.execute("SELECT 1 FROM nix_sync_log WHERE stamp IS NULL LIMIT 1").fetchone() is None:
                return 0
            own = not self.con.in_transaction
            if own:
                self._begin()
            try:
                c = self._clock()
                rows = self.con.execute(
                    "SELECT set_id, item_id, wall_ms FROM nix_sync_log WHERE stamp IS NULL ORDER BY pos").fetchall()
                for set_id, item_id, wall in rows:
                    self.con.execute("UPDATE nix_sync_log SET stamp = ? WHERE set_id = ? AND item_id = ?",
                                     (c.next(wall), set_id, item_id))
                self._keep_clock(c)
                if own:
                    self.con.execute("COMMIT")
            except BaseException:
                if own:
                    self.con.execute("ROLLBACK")
                raise
            return len(rows)

    def page(self, set_id: str, after: int, limit: int) -> list[Entry]:
        with self.lock:
            rows = self.con.execute(
                f"SELECT {self._COLUMNS} FROM nix_sync_log WHERE set_id = ? AND pos > ? ORDER BY pos LIMIT ?",
                (set_id, int(after), int(limit))).fetchall()
            return [self._entry(r) for r in rows]

    def entries(self, set_id: str) -> dict[str, Entry]:
        with self.lock:
            rows = self.con.execute(f"SELECT {self._COLUMNS} FROM nix_sync_log WHERE set_id = ?", (set_id,)).fetchall()
            return {r[1]: self._entry(r) for r in rows}

    def prune(self, horizon_ms: int) -> int:
        """Forget deletions stamped before `horizon_ms`, never the row holding the last position."""
        with self.tx():
            cur = self.con.execute(
                "DELETE FROM nix_sync_log WHERE deleted = 1 AND stamp IS NOT NULL AND stamp < ? AND "
                "pos < (SELECT MAX(pos) FROM nix_sync_log)", (hlc.make(max(0, horizon_ms), 0, "0" * 16),))
            return cur.rowcount

    # ---- the person's choice per item and local marks --------------------------------------------------------------

    def scope(self, set_id: str, item_id: str) -> tuple[str | None, str | None]:
        with self.lock:
            row = self.con.execute("SELECT scope, mark FROM nix_sync_scope WHERE set_id = ? AND item_id = ?",
                                   (set_id, item_id)).fetchone()
            return (row[0], row[1]) if row else (None, None)

    def scopes(self, set_id: str) -> dict[str, tuple[str | None, str | None]]:
        with self.lock:
            return {r[0]: (r[1], r[2]) for r in self.con.execute(
                "SELECT item_id, scope, mark FROM nix_sync_scope WHERE set_id = ?", (set_id,)).fetchall()}

    def set_scope(self, set_id: str, item_id: str, scope: str | None = None, mark: str | None = None, *,
                  keep_mark: bool = False, keep_scope: bool = False) -> None:
        def write() -> None:
            old_scope, old_mark = self.con.execute(
                "SELECT scope, mark FROM nix_sync_scope WHERE set_id = ? AND item_id = ?",
                (set_id, item_id)).fetchone() or (None, None)
            new_scope = old_scope if keep_scope else scope
            new_mark = old_mark if keep_mark else mark
            if new_scope is None and new_mark is None:
                self.con.execute("DELETE FROM nix_sync_scope WHERE set_id = ? AND item_id = ?", (set_id, item_id))
            else:
                self.con.execute("INSERT OR REPLACE INTO nix_sync_scope(set_id, item_id, scope, mark) "
                                 "VALUES (?, ?, ?, ?)", (set_id, item_id, new_scope, new_mark))

        with self.lock:
            if self.con.in_transaction:
                write()
            else:
                with self.tx():
                    write()


def open_file(path) -> sqlite3.Connection:
    """A journal of its own (`<data>/nix-sync.db`): WAL, private to its owner."""
    import os
    from pathlib import Path

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), check_same_thread=False, isolation_level=None)
    con.execute("PRAGMA busy_timeout=5000")
    try:
        con.execute("PRAGMA journal_mode=WAL")
    except sqlite3.OperationalError:
        pass
    for suffix in ("", "-wal", "-shm"):
        try:
            os.chmod(str(p) + suffix, 0o600)
        except OSError:
            pass
    return con
