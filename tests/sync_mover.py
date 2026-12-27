"""A test mover for `nix.sync@1` (test code only; the same file in each provider's tests).

It plays the part of the provider of `nix.orbit@1` between two or three instances of one provider in this process:
it asks `changes` from one device and gives them to another with `apply`, moving an item's files first with
`files.write`/`files.read` when its set has files, keeping a cursor per (from, to, set) and starting over when told.
When a device's epoch for the set changes (`describe`, or a `start_over`), every cursor from and to that device for
the set is dropped. A page whose `apply` answers anything `later` does not store its cursor (nor any later page's in that round), so the
next round brings it again; a `busy` answer ends that pull for the round. `settle` repeats the given links until a
whole round applies nothing. `Ctx` is what the engine reads of a plugin's
context: who calls (`caller`), who is the mover and the door (`principal`) and the requester.
"""

from __future__ import annotations

import json
import logging
import re
import time
from contextlib import contextmanager
from typing import Any

from ech0_plugin import errors

MOVER = "orbit"
DOOR = "nix-tunnel"
OWNER_CLICK = {"who": "owner", "via": "panel", "click": True, "session": None, "agent": None, "off_computer": False}

# What a secret looks like (vault items, keys, tokens): nothing like it may ever be in a change.
SECRET_SHAPES = re.compile(
    r"sk-ant-[A-Za-z0-9_-]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}|eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}")


class Ctx:
    def __init__(self, mover: str | None = MOVER, door: str | None = DOOR) -> None:
        self.mover = mover
        self.door = door
        self._caller: str | None = mover
        self._requester: Any = None
        self.log = logging.getLogger("nix-sync-test")

    def caller(self) -> str | None:
        return self._caller

    def requester(self) -> Any:
        return self._requester

    def principal(self, contract: str, version: int) -> str | None:
        return {("nix.orbit", 1): self.mover, ("nix.entry", 1): self.door}.get((contract, version))

    def call(self, *args: Any, **kwargs: Any) -> Any:
        raise errors.Unavailable("no peers in this test")

    @contextmanager
    def calling(self, caller: str | None, requester: Any = None):
        before = (self._caller, self._requester)
        self._caller, self._requester = caller, requester
        try:
            yield
        finally:
            self._caller, self._requester = before


class Device:
    def __init__(self, name: str, engine: Any, ctx: Ctx) -> None:
        self.name = name
        self.engine = engine
        self.ctx = ctx

    def op(self, operation: str, caller: str | None = MOVER, requester: Any = None, **arguments: Any) -> Any:
        with self.ctx.calling(caller, requester):
            return self.engine.table()[operation](**arguments)

    def owner(self, operation: str, **arguments: Any) -> Any:
        return self.op(operation, caller=DOOR, requester=dict(OWNER_CLICK), **arguments)


class Mover:
    def __init__(self, piece: int = 64 * 1024) -> None:
        self.cursors: dict[tuple[str, str, str], str | None] = {}
        self.refused: list[dict] = []
        self.later: list[dict] = []
        self.epochs: dict[tuple[str, str], str | None] = {}
        self.calls: list[tuple[str, float]] = []  # (operation, seconds) of every call, to measure
        self.piece = piece
        self.pages = 0

    def _timed(self, device: Device, operation: str, **arguments: Any) -> Any:
        started = time.monotonic()
        try:
            return device.op(operation, **arguments)
        finally:
            self.calls.append((operation, time.monotonic() - started))

    def look(self, device: Device, set_id: str) -> dict:
        """The device's set as `describe` gives it; a new epoch drops every cursor from and to that device."""
        spec = next((s for s in device.op("describe")["sets"] if s["id"] == set_id), {})
        seen = self.epochs.get((device.name, set_id))
        if seen is not None and seen != spec.get("epoch"):
            self.forget(device.name, set_id)
        self.epochs[(device.name, set_id)] = spec.get("epoch")
        return spec

    def forget(self, name: str, set_id: str) -> None:
        for key in [k for k in self.cursors if k[2] == set_id and name in k[:2]]:
            del self.cursors[key]

    def longest(self) -> float:
        return max((s for _, s in self.calls), default=0.0)

    def pull(self, src: Device, dst: Device, set_id: str, limit: int = 50, cut_after: int | None = None) -> int:
        """Everything `src` has for `set_id` since the last pull, applied on `dst`. Returns how many applied."""
        key = (src.name, dst.name, set_id)
        files = bool(self.look(src, set_id).get("files"))
        self.look(dst, set_id)
        cursor = self.cursors.get(key)
        applied = 0
        hold = False  # something answered "later": no cursor is stored for the rest of this round
        for _ in range(100_000):
            page = self._timed(src, "changes", set=set_id, since=cursor, limit=limit)
            self.pages += 1
            json.dumps(page)  # what travels is JSON
            if page.get("start_over"):
                self.look(src, set_id)  # its epoch moved: nothing to or from it can be trusted
                self.forget(src.name, set_id)
                cursor = page["cursor"]
                self.cursors[key] = cursor
                hold = False
                continue
            changes = page["changes"]
            if changes:
                if files:
                    for change in changes:
                        if not change["deleted"] and isinstance(change.get("data"), dict):
                            self.transfer(src, dst, set_id, change, cut_after)
                answer = self._timed(dst, "apply", set=set_id, changes=changes, source=src.name)
                json.dumps(answer)
                applied += answer["applied"]
                self.refused += answer["refused"]
                later = answer.get("later") or []
                self.later += later
                if later:
                    hold = True
                    if any(entry["reason"] == "busy" for entry in later):
                        return applied
            cursor = page["cursor"]
            if not hold:
                self.cursors[key] = cursor
            if not page["more"]:
                return applied
        raise AssertionError("the pull never ended")

    def transfer(self, src: Device, dst: Device, set_id: str, change: dict, cut_after: int | None = None) -> None:
        """Every file of the item that `dst` does not have yet, piece by piece; `cut_after` pieces then stop (an
        interrupted transfer), raising Interrupted."""
        sent = 0
        for f in change["data"].get("files") or []:
            common = {"set": set_id, "id": change["id"], "stamp": change["stamp"], "path": f["path"],
                      "size": f["size"], "sha256": f["sha256"]}
            state = self._timed(dst, "files.write", offset=0, data="", **common)
            while not state["complete"] and not state.get("error"):
                piece = self._timed(src, "files.read", set=set_id, id=change["id"], path=f["path"],
                                    offset=state["received"], length=self.piece)
                if cut_after is not None and sent >= cut_after:
                    raise Interrupted(sent)
                state = self._timed(dst, "files.write", offset=state["received"], data=piece["data"], **common)
                sent += 1
                if state.get("error"):
                    break

    def settle(self, links: list[tuple[Device, Device]], set_id: str, limit: int = 50, rounds: int = 20) -> int:
        """Pull over every link until a round applies nothing. Returns the rounds it took."""
        for n in range(1, rounds + 1):
            if sum(self.pull(a, b, set_id, limit) for a, b in links) == 0:
                return n
        raise AssertionError("the devices never came to rest")


class Interrupted(Exception):
    pass


def both_ways(*pairs: tuple[Device, Device]) -> list[tuple[Device, Device]]:
    out = []
    for a, b in pairs:
        out += [(a, b), (b, a)]
    return out


def all_changes(device: Device, set_id: str) -> list[dict]:
    """Every change `device` has for `set_id`, from the start (a fresh cursor)."""
    out, cursor = [], None
    while True:
        page = device.op("changes", set=set_id, since=cursor, limit=500)
        out += page["changes"]
        cursor = page["cursor"]
        if not page["more"]:
            return out


def no_secret_in(changes: list[dict], planted: list[str] = ()) -> None:
    text = json.dumps(changes, ensure_ascii=False)
    found = SECRET_SHAPES.search(text)
    assert found is None, f"a secret's shape travels: {found.group(0)[:12]}…"
    for secret in planted:
        assert secret not in text, "a planted secret travels"


def without_epoch(answer: dict) -> dict:
    """`describe`'s answer with each set's epoch checked (16 hex) and left out."""
    for s in answer["sets"]:
        assert re.fullmatch(r"[0-9a-f]{16}", s.get("epoch") or ""), s
    return {"sets": [{k: v for k, v in s.items() if k != "epoch"} for s in answer["sets"]]}


def refused_reasons(answer: dict) -> dict:
    return {r["id"]: r["reason"] for r in answer["refused"]}


def assert_refused(fn, code: str | None = None) -> None:
    try:
        fn()
    except errors.Refused as err:
        if code is not None:
            assert f"[{code}]" in str(err), str(err)
        return
    raise AssertionError("not refused")
