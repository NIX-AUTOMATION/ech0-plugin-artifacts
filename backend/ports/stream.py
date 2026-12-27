"""A byte stream the use case reads a body from: the connection to an app, which the caller opened and hands in.
asyncio.StreamReader is it."""

from __future__ import annotations

from typing import Protocol


class ByteStream(Protocol):
    async def readexactly(self, n: int) -> bytes: ...

    async def read(self, n: int = ...) -> bytes: ...

    async def readuntil(self, separator: bytes = ...) -> bytes: ...
