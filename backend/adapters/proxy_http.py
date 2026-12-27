"""The edge's HTTP pieces: request and status lines, header grammar, the hop-by-hop headers that never cross, how an
answer is written and copied, and an artifact package's sandbox and CSP. proxy.py keeps every name (assigned from here).
"""

from __future__ import annotations

import asyncio
import re

from ech0_plugin.platform.processes import unix_peer
from ..domain import panel as panel_rules
from ..domain import rules as artifact_rules
from ..features.layer import handler as vcp


HEAD_MAX = 64 * 1024
# What does not travel to the app: the viewer's credentials and the headers the
# proxy decides on its own.
NEVER_UP = {
    "cookie", "authorization", "host", "connection", "keep-alive", "expect",
    "proxy-authorization", "proxy-connection", "te", "upgrade",
}
NEVER_DOWN = {"set-cookie", "x-frame-options", "connection", "keep-alive", "transfer-encoding-ignored"}


# The head allowlist (RFC 9110): a method and a header name are tchar only;
# a request target is visible ASCII or obs-text; a header value is HTAB,
# visible ASCII, space or obs-text. No other byte, and no CR or LF but the
# CRLF that ends each line.
TCHAR = rb"[!#$%&'*+\-.^_`|~0-9A-Za-z]"
REQUEST_LINE = re.compile(TCHAR + rb"+ [\x21-\x7e\x80-\xff]+ HTTP/1\.[01]")
STATUS_LINE = re.compile(rb"HTTP/1\.[01] [0-9]{3}(?: [\t\x20-\x7e\x80-\xff]*)?")
HEADER_NAME = re.compile(TCHAR + rb"+")
HEADER_VALUE = re.compile(rb"[\t\x20-\x7e\x80-\xff]*")


# An authority the layer's script address may be built on: a host name or
# an IPv6 literal, and an optional port. Any other Host gets no layer.
AUTHORITY = re.compile(r"(?:[A-Za-z0-9._-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]{1,5})?")
# The framing headers an injected page (or its HEAD) goes without: its body
# is new, whole and sent with one new Content-Length (none on a HEAD).
UNFRAMED = ("content-length", "transfer-encoding", "trailer")


# A panel origin the package CSP may name in `frame-ancestors`.
ORIGIN = re.compile(r"https?://(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]{1,5})?")


# A script hash source, as the viewer's CSP names its one inline script.
SCRIPT_HASH = re.compile(r"'sha256-[A-Za-z0-9+/]+={0,2}'")


def package_csp(panel_origins, script_hashes=(), hosts=()) -> str:
    """The CSP of a store package's page (package-format.md, «An artifact package»): from `default-src 'none'`, its own origin
    only, framed only by the panel's origins (`panel_origins`; none: no frame). `script_hashes`: ECH0's own inline
    scripts it may also run (the viewer's), each a `'sha256-…'` source. `hosts` (2.6.0): the internet names an
    artifact with panel permissions may reach (domain/panel.py, exact names, 443 only), each `https://<name>` in its
    connect-src."""
    ancestors = " ".join(o for o in panel_origins if isinstance(o, str) and ORIGIN.fullmatch(o)) or "'none'"
    scripts = "".join(f" {h}" for h in script_hashes if isinstance(h, str) and SCRIPT_HASH.fullmatch(h))
    reach = "".join(f" https://{h}" for h in hosts if isinstance(h, str) and panel_rules.request_error({"hosts": [h]}) is None)
    return (f"default-src 'none'; script-src 'self'{scripts}; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            f"font-src 'self' data:; media-src 'self' blob:; connect-src 'self'{reach}; worker-src 'self'; frame-src 'self'; "
            f"object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors {ancestors}")


def sandbox(local: bool) -> str:
    """An app's CSP: no origin through the tunnel; on this Mac, its own
    (127.0.0.1:8767), so that IndexedDB and localStorage work."""
    return artifact_rules.SANDBOX + (" allow-same-origin" if local else "")


def _plain_response(status: str, text: str, extra: str = "") -> bytes:
    body = text.encode()
    return (
        f"HTTP/1.1 {status}\r\nContent-Type: text/plain; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\nConnection: close\r\n{extra}\r\n"
    ).encode() + body


def _parse_head(block: bytes, first=REQUEST_LINE) -> tuple[str, list[tuple[str, str]]]:
    """(first line, [(name, value)]) of a head (a request's, or with
    STATUS_LINE an app's response), read through a closed allowlist: lines
    end in CRLF only, the first line matches `first`, every name is RFC 9110
    tchar and every value holds only HTAB, 0x20-0x7E and 0x80-0xFF. Anything
    else (a bare CR or LF, NUL, any other control byte) is a ValueError, so a
    line the app would split differently never goes through."""
    lines = block.split(b"\r\n")
    if not first.fullmatch(lines[0]):
        raise ValueError("first line out of the allowlist")
    pairs = []
    for line in lines[1:]:
        name, sep, value = line.partition(b":")
        if not sep or not HEADER_NAME.fullmatch(name) or not HEADER_VALUE.fullmatch(value):
            raise ValueError("header out of the allowlist")
        pairs.append((name.decode("latin-1"), value.decode("latin-1").strip(" \t")))
    return lines[0].decode("latin-1"), pairs


async def _pipe(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
    try:
        while True:
            data = await source.read(65536)
            if not data:
                break
            sink.write(data)
            await sink.drain()
    except (ConnectionError, asyncio.CancelledError, OSError):
        pass
    finally:
        try:
            if sink.can_write_eof():
                sink.write_eof()
        except (OSError, RuntimeError):
            pass


async def _open_app(port):
    """The connection to an app: 127.0.0.1:`port`, or a `ServedSocket` (an app's Unix socket), whose
    peer is read before a byte is sent and must pass `peer_ok`; else the connection is dropped (ConnectionRefusedError),
    so a link at that path to another socket (an ssh-agent's, Docker's) never gets the request."""
    if isinstance(port, int):
        return await asyncio.open_connection("127.0.0.1", port, limit=HEAD_MAX)
    reader, writer = await asyncio.open_unix_connection(port.path, limit=HEAD_MAX)
    try:
        pid, uid = unix_peer(writer.get_extra_info("socket"))
        allowed = port.peer_ok(pid, uid)
    except OSError:
        allowed = False
    if not allowed:
        writer.close()
        raise ConnectionRefusedError(f"{port.path}: the process that answered is not the app's")
    return reader, writer


def _injected_head(pairs, nonce: str) -> list[tuple[str, str]]:
    """An injected page's head (or its HEAD's): its framing headers dropped
    (`UNFRAMED`) and its Content-Security-Policy amended for `nonce`."""
    return [(n, vcp.amend_csp(v, nonce) if n.lower() == "content-security-policy" else v)
            for n, v in pairs if n.lower() not in UNFRAMED]
