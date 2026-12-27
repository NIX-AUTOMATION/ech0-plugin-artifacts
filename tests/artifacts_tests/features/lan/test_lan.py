"""The LAN names: `<slug>.<mac>.local` answered by ECH0's mDNS responder.

Pure packets in and out, and a fake socket: no network, no port 5353.
"""

import socket
import struct
import threading
import time

import pytest

from backend.adapters.git import store as artifact_store
from backend.adapters import lan as lan_names

ZONE = "mac-mini.local"
ADDRS = ["192.168.1.8"]


def wire(name):
    return b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"


def query(*questions, ident=0x1234, flags=0):
    """A DNS query: each question is (name, qtype, qclass) or name (A, IN)."""
    body = struct.pack("!6H", ident, flags, len(questions), 0, 0, 0)
    for q in questions:
        name, qtype, qclass = (q, 1, 1) if isinstance(q, str) else q
        body += wire(name) + struct.pack("!HH", qtype, qclass)
    return body


def read_name(data, offset):
    labels, end = lan_names._read_name(data, offset)
    return ".".join(label.decode() for label in labels), end


def parse(reply):
    """(header, questions, records) of a response, records as dicts."""
    ident, flags, qd, an, ns, ar = struct.unpack("!6H", reply[:12])
    offset, questions, records = 12, [], []
    for _ in range(qd):
        name, offset = read_name(reply, offset)
        questions.append((name,) + struct.unpack("!HH", reply[offset: offset + 4]))
        offset += 4
    for _ in range(an):
        name, offset = read_name(reply, offset)
        rtype, rclass, ttl, size = struct.unpack("!HHIH", reply[offset: offset + 10])
        offset += 10
        rdata = reply[offset: offset + size]
        offset += size
        records.append({"name": name, "type": rtype, "class": rclass, "ttl": ttl, "rdata": rdata})
    assert offset == len(reply)
    return {"id": ident, "flags": flags, "ns": ns, "ar": ar}, questions, records


def test_an_a_question_gets_the_macs_addresses():
    reply = lan_names.answer(query(f"codeworld.{ZONE}"), ZONE, ["192.168.1.8", "10.0.0.2"])
    head, questions, records = parse(reply)
    assert head == {"id": 0, "flags": 0x8400, "ns": 0, "ar": 0}
    assert questions == []
    assert [(r["name"], r["type"], r["class"], r["ttl"], socket.inet_ntoa(r["rdata"])) for r in records] == [
        (f"codeworld.{ZONE}", 1, 0x8001, 120, "192.168.1.8"),
        (f"codeworld.{ZONE}", 1, 0x8001, 120, "10.0.0.2"),
    ]


def test_the_second_record_points_back_to_the_first_name():
    reply = lan_names.answer(query(f"codeworld.{ZONE}"), ZONE, ["192.168.1.8", "10.0.0.2"])
    first = 12 + len(wire(f"codeworld.{ZONE}")) + 10 + 4
    assert reply[first: first + 2] == struct.pack("!H", 0xC000 | 12)


def test_an_any_question_and_the_qu_bit():
    for qtype, qclass in ((255, 1), (1, 0x8001), (1, 255)):
        reply = lan_names.answer(query((f"site.{ZONE}", qtype, qclass)), ZONE, ADDRS)
        assert [r["type"] for r in parse(reply)[2]] == [1], (qtype, qclass)


def test_an_aaaa_question_gets_an_nsec_that_says_only_a():
    reply = lan_names.answer(query((f"site.{ZONE}", 28, 1)), ZONE, ADDRS)
    [record] = parse(reply)[2]
    assert record["type"] == 47 and record["class"] == 0x8001 and record["ttl"] == 120
    assert record["rdata"] == wire(f"site.{ZONE}") + bytes([0, 1, 0x40])


def test_a_and_aaaa_together():
    reply = lan_names.answer(query(f"site.{ZONE}", (f"site.{ZONE}", 28, 1)), ZONE, ADDRS)
    assert [r["type"] for r in parse(reply)[2]] == [1, 47]


def test_the_same_question_twice_is_answered_once():
    reply = lan_names.answer(query(f"site.{ZONE}", f"SITE.{ZONE.upper()}"), ZONE, ADDRS)
    assert [r["name"] for r in parse(reply)[2]] == [f"site.{ZONE}"]


def test_legacy_unicast_echoes_the_id_and_the_question():
    reply = lan_names.answer(query(f"Site.{ZONE}", ident=0xBEEF), ZONE, ADDRS, legacy=True)
    head, questions, records = parse(reply)
    assert head["id"] == 0xBEEF and questions == [(f"site.{ZONE}", 1, 1)]
    assert [(r["class"], r["ttl"]) for r in records] == [(1, 10)]
    # The answer's name is a pointer to the question's.
    assert reply[12 + len(wire(f"site.{ZONE}")) + 4:][:2] == struct.pack("!H", 0xC000 | 12)


@pytest.mark.parametrize("packet", [
    query(ZONE),                                   # the zone itself: the system's name
    query(f"a.b.{ZONE}"),                          # two labels
    query("site.other.local"),                     # another zone
    query(f"site.{ZONE}.evil"),                    # the zone not at the end
    query("site.local"),                           # the bare .local
    query("www." + ZONE),                          # reserved
    query("docs." + ZONE),
    query("a--b." + ZONE),                         # not a slug
    query("-a." + ZONE),
    query((f"site.{ZONE}", 16, 1)),                # TXT
    query((f"site.{ZONE}", 1, 3)),                 # class CH
    query(f"site.{ZONE}", flags=0x8400),           # a response, not a query
    query(f"site.{ZONE}", flags=0x2800),           # opcode 5 (UPDATE)
    query(f"site.{ZONE}")[:-3],                    # cut in the question
    query(f"site.{ZONE}")[:11],                    # cut in the header
    b"",
    struct.pack("!6H", 0, 0, 1, 0, 0, 0) + b"\xc0\x0c" + b"\x00\x01\x00\x01",   # pointer loop
    struct.pack("!6H", 0, 0, 1, 0, 0, 0) + b"\x80site" + b"\x00\x01\x00\x01",   # bad label type
    struct.pack("!6H", 0, 0, 1, 0, 0, 0) + b"\x04s\xffte" + wire(ZONE) + b"\x00\x01\x00\x01",  # not ASCII
])
def test_nothing_else_is_answered(packet):
    assert lan_names.answer(packet, ZONE, ADDRS) is None


def test_no_addresses_no_answer():
    assert lan_names.answer(query(f"site.{ZONE}"), ZONE, []) is None


@pytest.mark.parametrize("name", sorted(artifact_store.RESERVED))
def test_every_reserved_label_is_unanswered(name):
    assert lan_names.answer(query(f"{name}.{ZONE}"), ZONE, ADDRS) is None


def test_a_compressed_question_is_read():
    packet = query(f"site.{ZONE}", f"other.{ZONE}")
    # Rewrite the second name as "other" + a pointer to the zone in the first.
    first = 12 + len(wire(f"site.{ZONE}")) + 4
    zone_at = 12 + len(wire("site")) - 1
    packet = packet[:first] + b"\x05other" + struct.pack("!H", 0xC000 | zone_at) + b"\x00\x01\x00\x01"
    reply = lan_names.answer(packet, ZONE, ADDRS)
    assert [r["name"] for r in parse(reply)[2]] == [f"site.{ZONE}", f"other.{ZONE}"]


def test_asks_unicast():
    assert lan_names.asks_unicast(query((f"site.{ZONE}", 1, 0x8001)))
    assert not lan_names.asks_unicast(query(f"site.{ZONE}"))
    assert not lan_names.asks_unicast(b"junk")


# ── the Mac's LAN name and addresses ────────────────────────────────────────


@pytest.mark.parametrize("hostname, label", [
    ("Hectors-MacBook-Pro.local", "hectors-macbook-pro"),
    ("mini.local", "mini"),
    ("Mini.LOCAL", "mini"),
    ("mini", None),
    ("mini.lan", None),
    (".local", None),
    ("a.b.local", None),
    ("-mini.local", None),
    ("mini-.local", None),
    ("m" * 64 + ".local", None),
    ("m" * 63 + ".local", "m" * 63),
    ("mac_mini.local", None),
])
def test_lan_label(hostname, label):
    assert lan_names.lan_label(hostname) == label
    assert lan_names.lan_zone(hostname) == (f"{label}.local" if label else None)


def test_lan_addresses_drop_loopback_and_link_local():
    def resolve(name, port, family):
        assert (name, port, family) == ("mini.local", None, socket.AF_INET)
        return [(family, 0, 0, "", (ip, 0)) for ip in
                ("192.168.1.8", "127.0.0.1", "169.254.3.4", "10.0.0.2", "192.168.1.8")]

    assert lan_names.lan_addresses("mini.local", resolve) == ["10.0.0.2", "192.168.1.8"]


def test_lan_addresses_of_a_name_that_does_not_resolve():
    def resolve(*args):
        raise socket.gaierror("no")

    # The responder logs it and keeps the last list (Responder._read_addresses).
    with pytest.raises(socket.gaierror):
        lan_names.lan_addresses("mini.local", resolve)


# ── the responder, on a fake socket ─────────────────────────────────────────


class FakeSocket:
    def __init__(self, packets):
        self.packets = list(packets)
        self.sent = []
        self.closed = threading.Event()

    def recvfrom(self, size):
        if self.closed.is_set():
            raise OSError("closed")
        if not self.packets:
            time.sleep(0.01)
            raise TimeoutError
        return self.packets.pop(0)

    def sendto(self, data, target):
        self.sent.append((data, target))

    def close(self):
        self.closed.set()


def _run(packets, addresses=lambda: ADDRS):
    fake = FakeSocket(packets)
    responder = lan_names.Responder(ZONE, addresses=addresses, socket_factory=lambda: fake)
    responder.start()
    limit = time.time() + 5
    while fake.packets and time.time() < limit:
        time.sleep(0.01)
    time.sleep(0.05)
    responder.stop()
    return fake


def test_the_responder_replies_by_multicast_by_unicast_and_to_legacy():
    fake = _run([
        (query(f"site.{ZONE}"), ("192.168.1.20", 5353)),
        (query((f"qu.{ZONE}", 1, 0x8001)), ("192.168.1.21", 5353)),
        (query(f"legacy.{ZONE}", ident=7), ("192.168.1.22", 40000)),
        (query("nothing.else.local"), ("192.168.1.23", 5353)),
    ])
    assert [target for _data, target in fake.sent] == [
        ("224.0.0.251", 5353), ("192.168.1.21", 5353), ("192.168.1.22", 40000)]
    assert fake.sent[0][0] == lan_names.answer(query(f"site.{ZONE}"), ZONE, ADDRS)
    assert fake.sent[2][0] == lan_names.answer(query(f"legacy.{ZONE}", ident=7), ZONE, ADDRS, legacy=True)
    assert fake.closed.is_set()


def test_the_responder_survives_a_send_error():
    class Refusing(FakeSocket):
        def sendto(self, data, target):
            super().sendto(data, target)
            raise OSError("no route")

    fake = Refusing([(query(f"a.{ZONE}"), ("192.168.1.20", 5353)), (query(f"b.{ZONE}"), ("192.168.1.20", 5353))])
    responder = lan_names.Responder(ZONE, addresses=lambda: ADDRS, socket_factory=lambda: fake)
    responder.start()
    limit = time.time() + 5
    while len(fake.sent) < 2 and time.time() < limit:
        time.sleep(0.01)
    responder.stop()
    assert len(fake.sent) == 2


def test_the_responder_rereads_the_addresses(monkeypatch):
    reads = []

    def addresses():
        reads.append(1)
        return ADDRS

    monkeypatch.setattr(lan_names, "ADDRESSES_EVERY", 0.0)
    _run([(query(f"a.{ZONE}"), ("192.168.1.20", 5353)), (query(f"b.{ZONE}"), ("192.168.1.20", 5353))], addresses)
    assert len(reads) == 3


def test_a_socket_that_cannot_open_reaches_the_caller():
    def refuse():
        raise OSError("5353 is taken")

    responder = lan_names.Responder(ZONE, addresses=lambda: ADDRS, socket_factory=refuse)
    with pytest.raises(OSError, match="5353 is taken"):
        responder.start()


@pytest.mark.parametrize("packet", [
    struct.pack("!6H", 0, 0, 1, 0, 0, 0) + b"\xc0",                  # a pointer cut in half
    struct.pack("!6H", 0, 0, 1, 0, 0, 0) + b"\x04si",                # a label past the end
    struct.pack("!6H", 0, 0, 1, 0, 0, 0) + b"\x04site",              # no end of name
])
def test_a_cut_name_is_no_question(packet):
    assert lan_names._questions(packet) is None
    assert lan_names.answer(packet, ZONE, ADDRS) is None


class RecordingSocket:
    fail_on = None

    def __init__(self, *args):
        self.args, self.calls, self.closed = args, [], False

    def setsockopt(self, *args):
        self.calls.append(("setsockopt",) + args)
        if RecordingSocket.fail_on == args[1]:
            raise OSError("refused")

    def bind(self, address):
        self.calls.append(("bind", address))

    def settimeout(self, value):
        self.calls.append(("settimeout", value))

    def close(self):
        self.closed = True


def test_mdns_socket_shares_5353_and_joins_the_group(monkeypatch):
    monkeypatch.setattr(lan_names.socket, "socket", RecordingSocket)
    RecordingSocket.fail_on = None
    sock = lan_names.mdns_socket()
    membership = struct.pack("4s4s", socket.inet_aton("224.0.0.251"), socket.inet_aton("0.0.0.0"))
    assert sock.args == (socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    assert sock.calls == [
        ("setsockopt", socket.SOL_SOCKET, socket.SO_REUSEADDR, 1),
        ("setsockopt", socket.SOL_SOCKET, socket.SO_REUSEPORT, 1),
        ("bind", ("", 5353)),
        ("setsockopt", socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership),
        ("setsockopt", socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255),
        ("settimeout", 1.0),
    ]
    assert not sock.closed


def test_mdns_socket_closes_what_it_opened_on_a_failure(monkeypatch):
    made = []
    monkeypatch.setattr(lan_names.socket, "socket", lambda *a: made.append(RecordingSocket(*a)) or made[-1])
    RecordingSocket.fail_on = socket.IP_ADD_MEMBERSHIP
    try:
        with pytest.raises(OSError, match="refused"):
            lan_names.mdns_socket()
    finally:
        RecordingSocket.fail_on = None
    assert made[0].closed


def test_mdns_socket_without_so_reuseport(monkeypatch):
    monkeypatch.setattr(lan_names.socket, "socket", RecordingSocket)
    monkeypatch.delattr(lan_names.socket, "SO_REUSEPORT")
    sock = lan_names.mdns_socket()
    assert [c for c in sock.calls if c[0] == "setsockopt"][0] == ("setsockopt", socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    assert len([c for c in sock.calls if c[0] == "setsockopt"]) == 3


def _pointer_chain(hops):
    """One question whose name is reached through `hops` pointers in a row."""
    header = struct.pack("!6H", 0, 0, 1, 0, 0, 0)
    name_at = 12
    body = wire(f"site.{ZONE}")
    offsets = [name_at]
    for _ in range(hops - 1):
        offsets.append(name_at + len(body))
        body += struct.pack("!H", 0xC000 | offsets[-2])
    question_at = name_at + len(body)
    # The question itself is the last pointer; the other names sit before it.
    packet = header + body + struct.pack("!H", 0xC000 | offsets[-1]) + b"\x00\x01\x00\x01"
    return packet, question_at


def test_a_long_pointer_chain_is_refused():
    # The first "question" is the plain name, then pointers follow it: read
    # only the last one, a chain of exactly `hops` pointers.
    for hops, ok in ((16, True), (17, False)):
        packet, at = _pointer_chain(hops)
        if ok:
            assert lan_names._read_name(packet, at)[0] == [b"site", *[p.encode() for p in ZONE.split(".")]]
        else:
            with pytest.raises(ValueError, match="pointer loop"):
                lan_names._read_name(packet, at)
