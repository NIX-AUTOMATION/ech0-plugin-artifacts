"""The owner across subdomains: what is left on artifacts' side of the one-time hand-off.

The panel session is host-only: it never reaches `<user>--<artifact>.<domain>`. So the owner crosses over once per
artifact (0.35.0's owner_handoff.py):

1. On the panel's host, the signed-in owner asks `/ech0/handoff?artifact=<label>&form=flat`. Entrada (nix-tunnel)
   answers it: it asks artifacts for the flat host (`nix.artifacts@1 address.owner_host {label}`) and mints a one-time
   code (60 s, kept as a digest in Entrada's memory).
2. The browser is sent to `https://<user>--<label>.<domain>/.ech0/handoff?code=…`. artifacts' edge redeems it with
   Entrada (`nix.entry@1 handoff.redeem {code, label}`: the first try burns it), and Entrada mints the artifact
   session in `artifact-sessions.json` (its file).
3. The edge sets `__Host-ech0_owner` on that host only (`cookie_header`), and later asks Entrada whether a cookie is a
   live owner session (`owner_session.check {label, token}`).

Here: the cookie's header and reading it back (`owner_token`), and the path the hand-off lands on (`safe_path`).
The codes and the sessions' file were copied here by the carve and are gone since Entrada serves both (seams/nix-
tunnel.md).
"""

from __future__ import annotations

from ...domain.rules import OWNER_COOKIE as COOKIE
from ...domain.rules import SESSION_SECONDS
from ...domain.rules import handoff_path as safe_path  # noqa: F401 - the edge's landing path (proxy.py)


def cookie_header(token: str) -> str:
    """The owner cookie: `__Host-`, so never a Domain, always Secure and
    Path=/; HttpOnly and SameSite=Lax like the panel's."""
    return f"{COOKIE}={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age={SESSION_SECONDS}; Secure"


def owner_token(headers) -> str | None:
    """The owner cookie's value when exactly one pair with that exact name
    arrives, across every Cookie header; else None."""
    found = []
    for name, value in headers:
        if name.lower() != "cookie":
            continue
        for chunk in value.split(";"):
            key, sep, token = chunk.strip().partition("=")
            if sep and key == COOKIE:
                found.append(token)
    return found[0] if len(found) == 1 and found[0] else None
