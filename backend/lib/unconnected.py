"""What a port is until something connects the real one: a stand-in that connects the default adapters on its first use.

A use case names the ports it reaches through at the top of its module (`repo: ArtifactRepository = unconnected(...)`) and
`wiring.connect` binds the adapters to those names. If nothing has connected anything when the stand-in is used, the
context's default (`default_when_unconnected`, registered by its wiring) connects the real adapters, so a process that
only imports the context's api behaves as it always did; `app/` connects explicitly and can hand in others. With no
default registered it raises, saying what is missing.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

_defaults: dict[str, Callable[[], None]] = {}


def default_when_unconnected(context: str, connect_defaults: Callable[[], None]) -> None:
    """`connect_defaults` is what runs, once, the first time a stand-in of `context` is used and nothing is connected."""
    _defaults[context] = connect_defaults


class _Unconnected:
    def __init__(self, context: str, port: str, current: Callable[[], Any]) -> None:
        self.__dict__["_context"] = context
        self.__dict__["_port"] = port
        self.__dict__["_current"] = current

    def _resolve(self) -> Any:
        context, port = self.__dict__["_context"], self.__dict__["_port"]
        default = _defaults.get(context)
        if default is None:
            # The plugin's wiring registers the default when it loads: load it (a test that imports one feature).
            from .. import wiring  # noqa: F401

            default = _defaults.get(context)
        if default is not None:
            default()
        real = self.__dict__["_current"]()
        if isinstance(real, _Unconnected):
            raise RuntimeError(f"{context} has no {port}: app/ hands the ports in with {context}.api.connect(file_ports())")
        return real

    def __getattr__(self, name: str) -> Any:
        return getattr(self._resolve(), name)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self._resolve()(*args, **kwargs)

    def __repr__(self) -> str:
        return f"<unconnected {self.__dict__['_context']} {self.__dict__['_port']}>"


def unconnected(context: str, port: str, current: Callable[[], Any]) -> Any:
    """The stand-in for `port`; `current` reads the name it is bound to in its module (`lambda: repo`), so it finds the
    adapter once something has connected."""
    return _Unconnected(context, port, current)
