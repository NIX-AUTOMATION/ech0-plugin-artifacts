"""Stamps of `nix.sync@1`: a hybrid logical clock.

A stamp orders the versions of one item across devices even when their clocks disagree. It is a fixed-width string,
so two stamps compare as text exactly as they compare as versions:

    <milliseconds since 1970, 15 digits>.<counter, 5 digits>.<node, 16 hex>

The node is random, made once per install of a provider, and only breaks a tie. A device takes the larger of its own
clock and the newest stamp it has seen, so a device whose clock is behind still makes a later stamp after it has seen
a newer one. Standard library only.
"""

from __future__ import annotations

import re
import secrets
import time

STAMP = re.compile(r"^(\d{15})\.(\d{5})\.([0-9a-f]{16})\Z")
COUNTER_MAX = 99_999
# The furthest ahead of a device's wall clock a stamp may be: a received stamp further ahead is answered "later" and
# never moves this device's clock, and a clock that once ran ahead (its kept state) comes back to this bound.
FUTURE_MS = 24 * 3600 * 1000
NODE = re.compile(r"^[0-9a-f]{16}\Z")


def now_ms() -> int:
    return int(time.time() * 1000)


def new_node() -> str:
    return secrets.token_hex(8)


def make(ms: int, counter: int, node: str) -> str:
    return f"{int(ms):015d}.{int(counter):05d}.{node}"


def parse(stamp: object) -> tuple[int, int, str]:
    """(milliseconds, counter, node), or ValueError for anything that is not a stamp."""
    found = STAMP.match(stamp) if isinstance(stamp, str) else None
    if found is None:
        raise ValueError("not a stamp")
    return int(found.group(1)), int(found.group(2)), found.group(3)


def is_stamp(stamp: object) -> bool:
    try:
        parse(stamp)
    except ValueError:
        return False
    return True


def floor(node: str) -> str:
    """The stamp of a value nobody chose (a factory default): any real version is newer."""
    return make(0, 0, node)


class Clock:
    """One provider's clock: `next(wall_ms)` stamps a local write made at `wall_ms`; `seen(stamp)` takes a received
    stamp into account. The caller persists `state()` and serialises calls."""

    def __init__(self, node: str, ms: int = 0, counter: int = 0) -> None:
        if not NODE.match(node or ""):
            raise ValueError("a node is 16 hex characters")
        self.node = node
        self.ms = int(ms)
        self.counter = int(counter)

    def next(self, wall_ms: int | None = None) -> str:
        wall = now_ms() if wall_ms is None else int(wall_ms)
        if self.ms > wall + FUTURE_MS:
            # The kept state is from a moment this clock ran ahead: never stamp beyond the bound (the stamps it gave
            # then were never accepted by a device whose clock is right).
            self.ms, self.counter = wall + FUTURE_MS, 0
        if wall > self.ms:
            self.ms, self.counter = wall, 0
        else:
            self.counter += 1
            if self.counter > COUNTER_MAX:
                self.ms, self.counter = self.ms + 1, 0
        return make(self.ms, self.counter, self.node)

    def seen(self, stamp: str, wall_ms: int | None = None) -> None:
        ms, counter, _node = parse(stamp)
        wall = now_ms() if wall_ms is None else int(wall_ms)
        if ms > wall + FUTURE_MS:
            return  # beyond the bound: it says nothing true about the time
        if (ms, counter) > (self.ms, self.counter):
            self.ms, self.counter = ms, counter

    def state(self) -> tuple[int, int]:
        return self.ms, self.counter
