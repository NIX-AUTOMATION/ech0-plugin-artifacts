"""Artifacts' own in-process event bus (kernel/events.py's `Bus`, copied): synchronous, in the publisher's thread, in
the order of subscription, so a reaction runs where the direct call it replaced ran.

Inside the plugin, `ArtifactDeleted` reaches the organization (pins and groups) and the power approvals here, in
order; plugin.py subscribes the last listener, which tells the other plugins (`ctx.publish`) and nix-publish."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

Subscriber = Callable[[Any], None]


class Bus:
    def __init__(self) -> None:
        self._subscribers: dict[type, list[Subscriber]] = {}

    def subscribe(self, event_type: type, subscriber: Subscriber) -> Callable[[], None]:
        """Call `subscriber` with each event of exactly `event_type`; returns the function that undoes it."""
        self._subscribers.setdefault(event_type, []).append(subscriber)

        def unsubscribe() -> None:
            subscribers = self._subscribers.get(event_type, [])
            if subscriber in subscribers:
                subscribers.remove(subscriber)

        return unsubscribe

    def publish(self, event: object) -> None:
        """Every subscriber of `type(event)`, in order, now. One added meanwhile waits for the next event."""
        for subscriber in list(self._subscribers.get(type(event), ())):
            subscriber(event)


bus = Bus()
