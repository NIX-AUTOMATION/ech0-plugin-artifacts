"""The clock: seconds, from an origin the object that holds it chooses (wall time or a monotonic count). Objects that
count time take one; kernel/clock.py has the real ones."""

from __future__ import annotations

from typing import Protocol


class Clock(Protocol):
    def __call__(self) -> float: ...
