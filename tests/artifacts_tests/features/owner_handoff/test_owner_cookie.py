"""The edge's own part of the owner's hand-off (features/owner_handoff/handler.py): the host-only cookie it sets, the
one exact cookie pair it reads, and the path it lands on. The codes, the sessions and the mint are Entrada's since
2.0.0 (nix-tunnel's tests); the edge's side of each is in test_address.py (`web`). Bodies as 0.35.0's
test_owner_handoff.py pinned them."""

import pytest

from backend.features.owner_handoff import handler as owner_handoff


# ── the cookie ──────────────────────────────────────────────────────────────


def test_the_owner_cookie_is_host_only():
    value = owner_handoff.cookie_header("tok")
    assert value == f"__Host-ech0_owner=tok; HttpOnly; SameSite=Lax; Path=/; Max-Age={30 * 86400}; Secure"
    assert "domain" not in value.lower()


@pytest.mark.parametrize("headers, token", [
    ([("Cookie", "__Host-ech0_owner=t1")], "t1"),
    ([("Cookie", "a=1; __Host-ech0_owner=t1; b=2")], "t1"),
    ([("cookie", "a=1"), ("COOKIE", "__Host-ech0_owner=t1")], "t1"),
    ([("Cookie", "__Host-ech0_owner=t1; __Host-ech0_owner=t2")], None),
    ([("Cookie", "__Host-ech0_owner=t1"), ("Cookie", "__Host-ech0_owner=t2")], None),
    ([("Cookie", "__host-ech0_owner=t1")], None),
    ([("Cookie", "x__Host-ech0_owner=t1")], None),
    ([("Cookie", "__Host-ech0_owner=")], None),
    ([("Cookie", "a=1")], None),
    ([], None),
    ([("X-Cookie", "__Host-ech0_owner=t1")], None),
])
def test_owner_token_needs_exactly_one_exact_pair(headers, token):
    assert owner_handoff.owner_token(headers) == token


# ── the path after the hand-off ─────────────────────────────────────────────


@pytest.mark.parametrize("path, safe", [
    ("/", "/"),
    ("/a/b.html", "/a/b.html"),
    ("/a?q=1&r=%2F", "/a?q=1&r=%2F"),
    ("//evil.com", "/"),
    ("/\\evil.com", "/"),
    ("/a\\b", "/"),
    ("https://evil.com", "/"),
    ("evil.com", "/"),
    ("/\r\nSet-Cookie:a", "/"),
    ("/a\n", "/"),
    ("/a b", "/"),
    ("/a\tb", "/"),
    ("/a\x00b", "/"),
    ("/a\x7fb", "/"),
    ("/\u00e9", "/"),
    ("/" + "a" * 1023, "/" + "a" * 1023),
    ("/" + "a" * 1024, "/"),
    ("", "/"),
    (None, "/"),
])
def test_safe_path(path, safe):
    assert owner_handoff.safe_path(path) == safe
