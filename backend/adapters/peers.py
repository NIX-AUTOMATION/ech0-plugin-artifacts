"""The other plugins, as artifacts reaches them: each crossing the core made in-process (app/panel_artifacts.py, the
edge's 15 callbacks of app/http.py) is one method here over a contract operation (seams/artifacts.md, "What artifacts
calls"). None of them defaults to "allowed": a peer that is absent, slow, broken or not the one the directory names
answers the closed side.

- nix.publish v1 (nix-publish): the web gate (`gate.visible`, `gate.clean_digest`), the rows' public state
  (`rows.decorate`), deletes and sweeps (`publications.forget`, `publications.sweep`), names held by a deleted
  artifact's choice (`publications.holds_entry`), and the migration's writes (`Publications` below).
- nix.entry v1 (Entrada): the owner's cookie on an artifact's host (`owner_session.check`), the hand-off code
  (`handoff.redeem`), the panel's origins (`panel.origins`).
- nix.account v1 (nix-sign-in): the account's facts (`identity.get`: slug, hostname, user id, public url;
  `plan.get`: locked, billing), cached and refreshed off the caller's thread, since the edge asks some of them on its
  event loop; refreshed at `OwnerSignedIn`, `OwnerSignedOut`, `PlanChanged`.

Caches: a public answer of the gate is kept until `PublicationChanged` or `ArtifactDeleted` names the artifact, and at
most `VISIBLE_TTL_S`; a "not visible" is never kept. An owner session is kept at most `OWNER_TTL_S` and dropped at
`OwnerSignedOut`.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from collections.abc import Callable
from typing import Any

PUBLISH = ("nix.publish", 1)
ENTRY = ("nix.entry", 1)
ACCOUNT = ("nix.account", 1)
MARKETPLACE = ("nix.marketplace", 1)
PAGES_TIMEOUT_S = 2.0

VISIBLE_TIMEOUT_S = 3.0
DIGEST_TIMEOUT_S = 1.0
OWNER_TIMEOUT_S = 3.0
REDEEM_TIMEOUT_S = 5.0
ROWS_TIMEOUT_S = 5.0
SHORT_TIMEOUT_S = 5.0
WRITE_TIMEOUT_S = 10.0
MIGRATION_TIMEOUT_S = 30.0

VISIBLE_TTL_S = 30.0
OWNER_TTL_S = 60.0
ACCOUNT_TTL_S = 60.0
ORIGINS_TTL_S = 30.0

DEV_FLAG = "ECH0_DEV"


def _dev_mode() -> bool:
    """The development flag the suite and a checkout run with (account rules `modo_desarrollo`): apps run without a
    plan only there."""
    return os.environ.get(DEV_FLAG, "").strip().lower() not in ("", "0", "false", "no")


class Peers:
    """Every call artifacts makes to another plugin. `ctx` is the plugin's context; `log(text)` the journal."""

    def __init__(self, ctx: Any, log: Callable[[str], None] = lambda text: None) -> None:
        self._ctx = ctx
        self._log = log
        self._lock = threading.Lock()
        self._visible: dict[str, float] = {}
        self._owners: dict[tuple[str, str], float] = {}
        self._account: dict | None = None
        self._account_at = 0.0
        self._account_busy = False
        self._origins: list[str] = []
        self._origins_at = 0.0
        self._origins_busy = False

    # ── the call ───────────────────────────────────────────────────────────────────────────────────────────────────
    def _call(self, contract: tuple[str, int], operation: str, arguments: dict | None, timeout: float) -> Any:
        """The result of the provider the directory NAMES for the contract while it is ready (`ctx.principal`,
        SEAMS.md 16:37): every answer here decides something closed or open (the gate, an owner session, the plan, the
        web zone), so it is believed only from that one. With nobody named (the carried provider starting, stopped,
        held; or none installed) it raises Unavailable and the caller takes its closed side."""
        provider = self._ctx.principal(*contract)
        if not isinstance(provider, str) or not provider:
            raise self._ctx.Unavailable(f"the directory names no provider of {contract[0]}@{contract[1]} now")
        return self._ctx.call(contract[0], contract[1], operation, arguments or {}, plugin=provider, timeout=timeout,
                              requester={"who": "plugin", "via": "local"})

    def _try(self, contract: tuple[str, int], operation: str, arguments: dict | None, timeout: float,
             default: Any) -> Any:
        try:
            return self._call(contract, operation, arguments, timeout)
        except Exception as err:  # noqa: BLE001 - a peer that is absent, slow or broken answers `default`
            self._ctx.log.debug("%s.%s did not answer: %s", contract[0], operation, err)
            return default

    # ── nix.marketplace: a store package's pages ───────────────────────────────────────────────────────────────────
    def store_page_state(self, name: str) -> Any:
        """`pages.state {name}`: whether `name` is a store package, why it is not served now, and its pages' policy.
        Raises when nobody answers (adapters/store_pages.py MarketplacePages then fails closed)."""
        return self._call(MARKETPLACE, "pages.state", {"name": name}, PAGES_TIMEOUT_S)

    # ── nix.publish: the web gate ──────────────────────────────────────────────────────────────────────────────────
    def visible(self, name: str, folder: Any, cache: bool = True) -> bool:
        """Whether a visitor may see `name` now (public, and its review passes). Fail closed.

        `cache=False` (an app: its answers are not digest-checked, the edge forwards them as they come) asks
        nix-publish on every request, as 0.35.0's `check_public` did, so a write into a public app's folder is
        reviewed before the next visitor gets anything (security PUBLIC-2). A folder artifact's `True` is kept
        VISIBLE_TTL_S: every file it serves is still checked against `gate.clean_digest`, asked each time."""
        if not isinstance(name, str) or not name:
            return False
        now = time.monotonic()
        with self._lock:
            until = self._visible.get(name) if cache else None
            if until is not None and until > now:
                return True
            self._visible.pop(name, None)
        answer = self._try(PUBLISH, "gate.visible", {"name": name, "folder": None if folder is None else str(folder)},
                           VISIBLE_TIMEOUT_S, None)
        ok = isinstance(answer, dict) and answer.get("visible") is True
        if ok and cache:
            with self._lock:
                self._visible[name] = time.monotonic() + VISIBLE_TTL_S
        return ok

    def clean_digest(self, name: str, rel: str) -> str | None:
        """The SHA-256 of the clean bytes of `rel` in `name`, or None (the file is then not served)."""
        answer = self._try(PUBLISH, "gate.clean_digest", {"name": name, "rel": rel}, DIGEST_TIMEOUT_S, None)
        sha = answer.get("sha256") if isinstance(answer, dict) else None
        return sha if isinstance(sha, str) and sha else None

    def forget_visible(self, name: str | None = None) -> None:
        """Drop the gate's cached public answer of `name` (every name with None)."""
        with self._lock:
            if name is None:
                self._visible.clear()
            else:
                self._visible.pop(name, None)

    # ── nix.publish: rows, deletes, names ──────────────────────────────────────────────────────────────────────────
    def decorate(self, names: list[str]) -> dict[str, dict]:
        """{name: {public, scan, web_url, public_address, remote_url}}; private and without web addresses for a name
        nix-publish does not answer."""
        answer = self._try(PUBLISH, "rows.decorate", {"names": list(names)}, ROWS_TIMEOUT_S, None)
        rows = answer if isinstance(answer, dict) else {}
        out = {}
        for name in names:
            row = rows.get(name) if isinstance(rows.get(name), dict) else {}
            public = row.get("public") is True
            out[name] = {"public": public, "scan": row.get("scan"), "web_url": row.get("web_url"),
                         "public_address": row.get("public_address") if public else None,
                         "remote_url": row.get("remote_url")}
        return out

    def is_public(self, name: str) -> bool:
        answer = self._try(PUBLISH, "publications.get", {"name": name}, SHORT_TIMEOUT_S, None)
        return isinstance(answer, dict) and answer.get("public") is True

    def forget(self, names: list[str]) -> bool:
        """Tell nix-publish these names are gone (idempotent; the startup sweep re-sends what it missed)."""
        if not names:
            return True
        self.forget_visible()
        try:
            self._call(PUBLISH, "publications.forget", {"names": list(names)}, WRITE_TIMEOUT_S)
        except Exception as err:  # noqa: BLE001 - the startup sweep reconciles it
            self._log(f"nix-publish did not hear that {', '.join(names)[:200]} is gone: {err}")
            return False
        return True

    def sweep(self, existing: list[str]) -> list[str] | None:
        answer = self._try(PUBLISH, "publications.sweep", {"existing": list(existing)}, WRITE_TIMEOUT_S, None)
        if not isinstance(answer, dict):
            return None
        return [n for n in answer.get("forgotten") or [] if isinstance(n, str)]

    def holds_entry(self, name: str) -> bool:
        """Whether a deleted artifact's choice still holds `name`. No answer holds it (a new artifact must not inherit
        a public choice)."""
        answer = self._try(PUBLISH, "publications.holds_entry", {"name": name}, SHORT_TIMEOUT_S, True)
        return answer is not False

    def publications(self) -> Publications:
        return Publications(self)

    # ── nix.entry: the owner on an artifact's own host ─────────────────────────────────────────────────────────────
    def owner(self, label: str, token: str | None) -> bool:
        """Whether `token` (the owner cookie's) is a live owner session for `label`. Fail closed."""
        if not token or not isinstance(label, str) or not label:
            return False
        key = (label, hashlib.sha256(token.encode("utf-8", "replace")).hexdigest())
        now = time.monotonic()
        with self._lock:
            until = self._owners.get(key)
            if until is not None and until > now:
                return True
            self._owners.pop(key, None)
        ok = self._try(ENTRY, "owner_session.check", {"label": label, "token": token}, OWNER_TIMEOUT_S, False) is True
        if ok:
            with self._lock:
                self._owners[key] = time.monotonic() + OWNER_TTL_S
        return ok

    def forget_owners(self) -> None:
        with self._lock:
            self._owners.clear()

    def redeem(self, code: str, label: str) -> str | None:
        """The owner cookie's token for a good hand-off code, or None."""
        answer = self._try(ENTRY, "handoff.redeem", {"code": code, "label": label}, REDEEM_TIMEOUT_S, None)
        token = answer.get("token") if isinstance(answer, dict) else None
        return token if isinstance(token, str) and token else None

    def panel_origins(self) -> list[str]:
        """The panel's origins the layer may relay to, from a cache refreshed off the caller's thread."""
        now = time.monotonic()
        with self._lock:
            stale = now - self._origins_at > ORIGINS_TTL_S and not self._origins_busy
            if stale:
                self._origins_busy = True
            cached = list(self._origins)
        if stale:
            threading.Thread(target=self._refresh_origins, daemon=True, name="artifacts-origins").start()
        return cached

    def refresh_origins(self) -> list[str]:
        self._refresh_origins()
        with self._lock:
            return list(self._origins)

    def _refresh_origins(self) -> None:
        answer = self._try(ENTRY, "panel.origins", {}, SHORT_TIMEOUT_S, None)
        origins = answer.get("origins") if isinstance(answer, dict) else None
        with self._lock:
            if isinstance(origins, list):
                self._origins = sorted(o for o in origins if isinstance(o, str))
            self._origins_at = time.monotonic()
            self._origins_busy = False

    # ── nix.account: the account's facts ───────────────────────────────────────────────────────────────────────────
    def account(self) -> dict | None:
        """The last account facts (None: signed out, or nobody answered yet). Never blocks on the network: a stale
        cache is refreshed in a thread."""
        now = time.monotonic()
        with self._lock:
            stale = now - self._account_at > ACCOUNT_TTL_S and not self._account_busy
            if stale:
                self._account_busy = True
            account = self._account
        if stale:
            threading.Thread(target=self._refresh_account, daemon=True, name="artifacts-account").start()
        return account

    def refresh_account(self) -> dict | None:
        """Ask now (at start and when an account event arrives)."""
        with self._lock:
            self._account_busy = True
        self._refresh_account()
        with self._lock:
            return self._account

    def _refresh_account(self) -> None:
        """nix-sign-in's `identity.get` (who the owner is) and `plan.get` (whether the plan lets apps run), as one
        dict: `{slug, hostname, user_id, public_url, locked, billing}`; None when nobody is signed in or nobody
        answers."""
        identity = self._try(ACCOUNT, "identity.get", {}, SHORT_TIMEOUT_S, None)
        owner = identity.get("owner") if isinstance(identity, dict) and identity.get("signed_in") else None
        account = None
        if isinstance(owner, dict):
            plan = self._try(ACCOUNT, "plan.get", {}, SHORT_TIMEOUT_S, None)
            plan = plan if isinstance(plan, dict) else {}
            account = {key: owner.get(key) for key in ("user_id", "slug", "hostname", "public_url")}
            account["locked"] = plan.get("locked") is not False
            account["billing"] = plan.get("billing") is True
        with self._lock:
            self._account = account
            self._account_at = time.monotonic()
            self._account_busy = False

    def owner_slug(self) -> str | None:
        slug = (self.account() or {}).get("slug")
        return slug if isinstance(slug, str) and slug else None

    def web_zone(self) -> str | None:
        """The account's hostname (`<user>.<domain>`): the edge's web zone, or None."""
        host = (self.account() or {}).get("hostname")
        return host if isinstance(host, str) and host else None

    def apps_allowed(self) -> bool:
        """Whether the plan lets the apps run. No account (or no answer) is not allowed, as the core's
        `bloqueado(None)`; the development flag opens it."""
        if _dev_mode():
            return True
        return (self.account() or {}).get("locked") is False

    def billing(self) -> bool:
        return (self.account() or {}).get("billing") is True

    def user_id(self) -> str | None:
        uid = (self.account() or {}).get("user_id")
        return uid if isinstance(uid, str) and uid else None


class Publications:
    """The registry handle the migration and its rollback were written against (contexts/publishing `Publications`:
    `known`, `entries`, `drop`, `adopt_public`, `restore`), over nix.publish v1, which stays the only writer of
    visibility.json. Every method answers None (or False) when nix-publish does not, as an unreadable file did."""

    def __init__(self, peers: Peers) -> None:
        self._peers = peers

    def _ask(self, operation: str, arguments: dict) -> Any:
        return self._peers._try(PUBLISH, operation, arguments, MIGRATION_TIMEOUT_S, None)

    def known(self) -> tuple[set[str], bool] | None:
        answer = self._ask("publications.known", {})
        if not isinstance(answer, dict) or not isinstance(answer.get("names"), list):
            return None
        return {n for n in answer["names"] if isinstance(n, str)}, bool(answer.get("migrated_app_flags"))

    def entries(self, names: list[str]) -> dict | None:
        answer = self._ask("publications.entries", {"names": list(names)})
        return answer if isinstance(answer, dict) else None

    def drop(self, names: list[str], unmark_flags: bool = False) -> bool:
        return self._ask("publications.drop", {"names": list(names), "unmark_flags": bool(unmark_flags)}) is True

    def adopt_public(self, names: list[str], mark_flags: bool = False) -> list[str] | None:
        answer = self._ask("publications.adopt", {"names": list(names), "mark_flags": bool(mark_flags)})
        if not isinstance(answer, dict) or not isinstance(answer.get("adopted"), list):
            return None
        return [n for n in answer["adopted"] if isinstance(n, str)]

    def restore(self, entries: dict) -> list[str] | None:
        answer = self._ask("publications.restore", {"entries": dict(entries)})
        if not isinstance(answer, dict) or not isinstance(answer.get("restored"), list):
            return None
        return [n for n in answer["restored"] if isinstance(n, str)]
