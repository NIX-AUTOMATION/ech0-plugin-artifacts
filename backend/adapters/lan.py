"""Names for the artifacts on the local network: `<slug>.<mac>.local`.

While the user turns the LAN on (Settings), other devices on the network
reach an artifact at `http://<slug>.<mac>.local:8767/`, where `<mac>.local`
is this Mac's own Bonjour name. macOS answers `<mac>.local` itself, but not
the names under it, so ECH0 answers those: a small multicast DNS responder
(RFC 6762) that gives this Mac's LAN addresses for `<slug>.<zone>`, and
nothing else. It claims no name of its own (no probing): every name it
answers sits under the Mac's, which the system already defends.

`answer` is pure (bytes in, bytes out); `Responder` owns the socket, in a
thread, and takes a socket factory so tests never touch the network. It
tells `log` (the panel diary) whatever goes wrong: a socket that stops (it
is opened again every REOPEN_EVERY seconds until it is back, and `serving`
is False meanwhile), an answer it could not send, addresses it could not
read.
"""

from __future__ import annotations

import re
import socket
import struct
import threading
import time

from .git import store as artifact_store

MDNS_GROUP = "224.0.0.251"
MDNS_PORT = 5353
TTL = 120
# A legacy (one-shot, unicast) resolver gets a short TTL (RFC 6762 §6.7).
LEGACY_TTL = 10
TYPE_A, TYPE_AAAA, TYPE_NSEC, TYPE_ANY = 1, 28, 47, 255
CLASS_IN, CLASS_ANY = 1, 255
QU_BIT = 0x8000
CACHE_FLUSH = 0x8000
ADDRESSES_EVERY = 60.0
# How often a socket that stopped is opened again.
REOPEN_EVERY = 5.0

_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def lan_label(hostname: str | None = None) -> str | None:
    """This Mac's Bonjour label: `gethostname()` when it ends in `.local`,
    lowercased, if it is a valid DNS label; else None."""
    name = (socket.gethostname() if hostname is None else hostname).lower()
    if not name.endswith(".local"):
        return None
    label = name[: -len(".local")]
    return label if _LABEL.match(label) else None


def lan_zone(hostname: str | None = None) -> str | None:
    """`<label>.local`, the zone the artifacts' LAN names sit under, or None."""
    label = lan_label(hostname)
    return f"{label}.local" if label else None


def lan_addresses(hostname: str | None = None, resolve=socket.getaddrinfo) -> list[str]:
    """The IPv4 addresses of this Mac's name, without loopback or link-local.
    A name that does not resolve raises (the responder logs it)."""
    name = socket.gethostname() if hostname is None else hostname
    found = set()
    for info in resolve(name, None, socket.AF_INET):
        ip = info[4][0]
        if ip.startswith(("127.", "169.254.")):
            continue
        found.add(ip)
    return sorted(found)


# ── the packets ─────────────────────────────────────────────────────────────


def _read_name(data: bytes, offset: int) -> tuple[list[bytes], int]:
    """The labels of the name at `offset` and where the name ends, following
    compression pointers (at most 16, so a loop cannot hang)."""
    labels: list[bytes] = []
    end = None
    hops = 0
    while True:
        if offset >= len(data):
            raise ValueError("name runs past the packet")
        size = data[offset]
        if size == 0:
            offset += 1
            break
        if size & 0xC0 == 0xC0:
            if offset + 1 >= len(data):
                raise ValueError("cut pointer")
            if end is None:
                end = offset + 2
            hops += 1
            if hops > 16:
                raise ValueError("pointer loop")
            offset = ((size & 0x3F) << 8) | data[offset + 1]
            continue
        if size & 0xC0:
            raise ValueError("unknown label type")
        labels.append(data[offset + 1: offset + 1 + size])
        offset += 1 + size
    return labels, end if end is not None else offset


def _wire(name: str) -> bytes:
    return b"".join(bytes([len(p)]) + p.encode("ascii") for p in name.split(".")) + b"\x00"


def _questions(query: bytes):
    """[(name, qtype, qclass)] of a standard query, or None when it is not
    one (a response, another opcode, a cut packet)."""
    if len(query) < 12:
        return None
    _ident, flags, count = struct.unpack("!HHH", query[:6])
    if flags & 0x8000 or (flags >> 11) & 0xF:
        return None
    out = []
    offset = 12
    try:
        for _ in range(count):
            labels, offset = _read_name(query, offset)
            if offset + 4 > len(query):
                return None
            qtype, qclass = struct.unpack("!HH", query[offset: offset + 4])
            offset += 4
            out.append((labels, qtype, qclass))
    except ValueError:
        return None
    return out


def asks_unicast(query: bytes) -> bool:
    """Whether any question sets the QU bit (the asker wants a unicast reply)."""
    return any(qclass & QU_BIT for _l, _t, qclass in _questions(query) or [])


def answer(query: bytes, zone: str, addresses: list[str], legacy: bool = False) -> bytes | None:
    """The mDNS response to `query`, or None. Only questions for
    `<slug>.<zone>`, with a valid, non-reserved slug, are answered: A (or
    ANY) with one A record per address, and AAAA with an NSEC record that
    says the name has only A (RFC 6762 §6.1), so a resolver asking both
    does not wait for an IPv6 answer that never comes. Never the zone
    itself or any other name.

    Multicast form: ID 0, no question section, TTL 120 and the cache-flush
    bit. `legacy` (a resolver asking from a port other than 5353): its ID,
    its questions echoed, TTL 10 and no cache-flush bit. Each record's name
    points back to the name written first (name compression)."""
    questions = _questions(query)
    if not questions or not addresses:
        return None
    zone_labels = zone.lower().split(".")
    wanted: dict[str, list[int]] = {}
    echoed: list[tuple[str, int]] = []
    for labels, qtype, qclass in questions:
        if qtype not in (TYPE_A, TYPE_ANY, TYPE_AAAA) or (qclass & ~QU_BIT) not in (CLASS_IN, CLASS_ANY):
            continue
        try:
            parts = [label.decode("ascii").lower() for label in labels]
        except UnicodeDecodeError:
            continue
        if len(parts) != len(zone_labels) + 1 or parts[1:] != zone_labels:
            continue
        slug = parts[0]
        if artifact_store.SLUG.match(slug) is None or slug in artifact_store.RESERVED:
            continue
        name = ".".join(parts)
        rtype = TYPE_NSEC if qtype == TYPE_AAAA else TYPE_A
        if rtype not in wanted.setdefault(name, []):
            wanted[name].append(rtype)
            echoed.append((name, qtype))
    if not wanted:
        return None
    packed = [socket.inet_aton(ip) for ip in addresses]
    records = [(name, rtype) for name, types in wanted.items() for rtype in types]
    count = sum(len(packed) if rtype == TYPE_A else 1 for _name, rtype in records)
    ident = struct.unpack("!H", query[:2])[0] if legacy else 0
    body = bytearray(struct.pack("!6H", ident, 0x8400, len(echoed) if legacy else 0, count, 0, 0))
    where: dict[str, int] = {}

    def name_here(name: str) -> None:
        if name in where:
            body.extend(struct.pack("!H", 0xC000 | where[name]))
        else:
            where[name] = len(body)
            body.extend(_wire(name))

    if legacy:
        for name, qtype in echoed:
            name_here(name)
            body.extend(struct.pack("!HH", qtype, CLASS_IN))
    ttl = LEGACY_TTL if legacy else TTL
    rclass = CLASS_IN if legacy else CLASS_IN | CACHE_FLUSH
    for name, rtype in records:
        if rtype == TYPE_A:
            for address in packed:
                name_here(name)
                body.extend(struct.pack("!HHIH", TYPE_A, rclass, ttl, 4) + address)
        else:
            # NSEC: next name = its own name, bitmap window 0 with only A.
            rdata = _wire(name) + bytes([0, 1, 0x40])
            name_here(name)
            body.extend(struct.pack("!HHIH", TYPE_NSEC, rclass, ttl, len(rdata)) + rdata)
    return bytes(body)


# ── the responder ───────────────────────────────────────────────────────────


def mdns_socket() -> socket.socket:
    """A UDP socket on 5353 that shares the port with the system's own
    responder (SO_REUSEADDR and SO_REUSEPORT) and joins 224.0.0.251."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        sock.bind(("", MDNS_PORT))
        membership = struct.pack("4s4s", socket.inet_aton(MDNS_GROUP), socket.inet_aton("0.0.0.0"))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        sock.settimeout(1.0)
    except OSError:
        sock.close()
        raise
    return sock


class Responder:
    """Answers `<slug>.<zone>` on the LAN, in a thread, until `stop`.

    `addresses()` is read at start and again every minute; a read that
    fails is logged (once per distinct error) and the last list is kept.
    `log(message)` hears every failure: a socket that stops is logged,
    closed and opened again every REOPEN_EVERY seconds (a failed reopen is
    logged once per distinct error) until it is back or `stop` is called,
    and `serving` says whether it answers now. An answer that cannot be
    sent is logged once per distinct error, until one is sent again."""

    def __init__(self, zone: str, addresses=lan_addresses, socket_factory=mdns_socket,
                 log=lambda message: None) -> None:
        self.zone = zone
        self.addresses = addresses
        self.socket_factory = socket_factory
        self.log = log
        self.serving = False
        self._sock = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._known: list[str] = []
        self._address_error: str | None = None
        self._send_error: str | None = None

    def start(self) -> None:
        """Open the socket (an OSError reaches the caller) and serve."""
        self._sock = self.socket_factory()
        self._stop.clear()
        self.serving = True
        self._thread = threading.Thread(target=self._run, daemon=True, name="lan-names")
        self._thread.start()

    def _read_addresses(self) -> list[str]:
        """This Mac's addresses now, or the last ones read when that fails."""
        try:
            self._known = self.addresses()
        except OSError as err:
            if str(err) != self._address_error:
                self._address_error = str(err)
                self.log(f"the LAN addresses of this computer could not be read: {err}")
            return self._known
        self._address_error = None
        return self._known

    def _close(self, sock) -> None:
        try:
            sock.close()
        except OSError as err:
            self.log(f"the LAN names socket did not close: {err}")

    def _reopen(self) -> None:
        """Open the socket again, every REOPEN_EVERY seconds, until it opens
        or `stop` is called."""
        self.serving = False
        self._close(self._sock)
        failed = None
        while not self._stop.wait(REOPEN_EVERY):
            try:
                sock = self.socket_factory()
            except OSError as err:
                if str(err) != failed:
                    failed = str(err)
                    self.log(f"the LAN names could not reopen: {err}")
                continue
            if self._stop.is_set():
                self._close(sock)
                return
            self._sock = sock
            self.serving = True
            self.log("the LAN names are back")
            return

    def _run(self) -> None:
        known, read_at = self._read_addresses(), time.monotonic()
        while not self._stop.is_set():
            try:
                data, (ip, port) = self._sock.recvfrom(9000)
            except TimeoutError:
                continue
            except OSError as err:
                if self._stop.is_set():
                    return
                self.log(f"the LAN names stopped: {err}; reopening")
                self._reopen()
                continue
            if time.monotonic() - read_at > ADDRESSES_EVERY:
                known, read_at = self._read_addresses(), time.monotonic()
            legacy = port != MDNS_PORT
            reply = answer(data, self.zone, known, legacy=legacy)
            if reply is None:
                continue
            target = (ip, port) if legacy or asks_unicast(data) else (MDNS_GROUP, MDNS_PORT)
            try:
                self._sock.sendto(reply, target)
            except OSError as err:
                if str(err) != self._send_error:
                    self._send_error = str(err)
                    self.log(f"the LAN names could not answer {ip}: {err}")
                continue
            self._send_error = None

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            self._close(self._sock)
        if self._thread is not None:
            self._thread.join(3)
        self.serving = False
