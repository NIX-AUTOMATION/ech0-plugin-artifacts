"""The tunnel to the web, as the address code names it: the Host the router forwards every request under.
capabilities/network/tunnel.py is it."""

from __future__ import annotations

from typing import Protocol


class Tunnel(Protocol):
    ROUTER_HOST: str
