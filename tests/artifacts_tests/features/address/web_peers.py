"""The edge's web peers, as the tests of the web side of the edge (test_address.py `web`) drive them since 2.0.0.

The edge's gates (is it visible, is this the owner, a hand-off code) are other plugins' answers, asked over the
contracts:

- nix-publish (nix.publish@1 `gate.visible`, `gate.clean_digest`): `Gate` below, 0.35.0's `check_public` as the edge
  sees it. The review's own rules (what is a finding, accepted personal data, the scan's limits, the registry's
  shape) are nix-publish's and tested there; here a file with an AWS key, the login name (conftest's fake user,
  personal data the owner did not accept) or a symlink is a finding, enough for the
  edge's side of every row.
- Entrada (nix.entry@1 `handoff.redeem`, `owner_session.check`): `Codes`, `Sessions`, `PanelSessions` and `Accounts`
  below, 0.35.0's rules (one use, 60 s, one label; 30 days; the panel's logout; the account's user). Their own tests
  are nix-tunnel's (tests/test_door_entry.py); here they stand in so each row's edge side runs: whatever the door
  refuses, the edge answers ECH0's missing page and sets no cookie.

`Core` gathers them under the names the 0.35.0 tests read (`control.VISIBILITY`, `control.HANDOFFS`,
`control.ARTIFACT_SESSIONS`, `control.cuentas`, `control.diario`, `control._origenes_ok`, `control._with_visibility`),
so each test body stays the one that pinned 0.35.0.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

from backend.adapters import reviewed_bytes
from backend.features.owner_handoff import handler as owner_handoff

# The review reads with the same rule as the edge (no symlink, at most SCAN_BYTES_MAX), bound here: a test that
# patches the edge's reader (`proxy_apps.publishing.read_reviewed`) patches the edge's read, not the review's.
_read = reviewed_bytes.read_reviewed
FINDINGS = (b"AKIA", b"ech0tester")
CODE_SECONDS = 60
SESSION_SECONDS = 30 * 86400
PANEL_ORIGINS = ("http://127.0.0.1:8766", "http://localhost:8766")


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def Account(**fields):  # noqa: N802 - the 0.35.0 name the tests call
    return SimpleNamespace(**fields)


class Diary:
    """The journal the edge's peers write to: one JSON line per entry, as 0.35.0's diario."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def append(self, kind: str, detail: str) -> None:
        with self._lock, self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"kind": kind, "detail": detail}) + "\n")


class Gate:
    """nix-publish's web gate: `check(name, folder, ids)` is 0.35.0's `check_public` (public, and every file clean
    now; a finding turns it private, logged once). `clean_digest(name, rel)` is the SHA-256 of the bytes the last
    clean review read."""

    def __init__(self, path: Path, diary: Diary) -> None:
        self.path = path
        self.diary = diary
        self.digests: dict[str, dict[str, str]] = {}
        self._lock = threading.RLock()

    def _names(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        names = data.get("names") if isinstance(data, dict) else None
        return names if isinstance(names, dict) else {}

    def _set(self, name: str, public: bool) -> None:
        with self._lock:
            names = self._names()
            names[name] = {"public": public}
            self.path.write_text(json.dumps({"names": names}), encoding="utf-8")

    def state(self, name: str) -> dict:
        entry = self._names().get(name)
        return {"public": isinstance(entry, dict) and entry.get("public") is True}

    def _review(self, folder: Path) -> dict[str, str] | None:
        """{relative path: SHA-256} of every file, or None on a finding (a key, a symlink, a file over the cap)."""
        seen: dict[str, str] = {}
        for path in sorted(Path(folder).rglob("*")):
            rel = path.relative_to(folder)
            if ".git" in rel.parts:
                continue
            if path.is_symlink():
                return None
            if path.is_file():
                data = _read(path)
                if data is None or any(found in data for found in FINDINGS):
                    return None
                seen[rel.as_posix()] = reviewed_bytes.digest(data)
        return seen

    def check(self, name, folder, ids=None) -> bool:
        if folder is None or not self.state(name)["public"]:
            return False
        found = self._review(Path(folder))
        if found is None:
            with self._lock:
                if self.state(name)["public"]:
                    self._set(name, False)
                    self.digests.pop(name, None)
                    self.diary.append("artifacts", f"{name} went private: the review found something")
            return False
        self.digests[name] = found
        return True

    def publish(self, name: str, folder) -> dict:
        found = self._review(Path(folder)) if folder is not None else None
        if found is None:
            return {"public": False}
        self._set(name, True)
        self.digests[name] = found
        return {"public": True}

    def unpublish(self, name: str) -> None:
        self._set(name, False)
        self.digests.pop(name, None)

    def clean_digest(self, name: str, rel: str) -> str | None:
        return self.digests.get(name, {}).get(rel)


class Codes:
    """Entrada's hand-off codes: one use, CODE_SECONDS, one label (a code tried on another label is burnt)."""

    def __init__(self, clock=time.monotonic) -> None:
        self.clock = clock
        self._codes: dict[str, tuple[str, str, str, float]] = {}

    def issue(self, label: str, user: str, panel_digest: str) -> str:
        code = secrets.token_urlsafe(32)
        self._codes[code] = (label, user, panel_digest, self.clock())
        return code

    def redeem(self, code, label: str):
        got = self._codes.pop(code, None) if isinstance(code, str) else None
        if got is None or got[0] != label or self.clock() - got[3] > CODE_SECONDS:
            return None
        return got[1], got[2]


class Sessions:
    """Entrada's owner sessions per label: alive for SESSION_SECONDS, for the account's user, while the panel session
    that opened it is."""

    def __init__(self) -> None:
        self.clock = time.time
        self._tokens: dict[str, tuple[str, str, str, float]] = {}

    def issue(self, label: str, user: str, panel_digest: str) -> str:
        token = secrets.token_urlsafe(32)
        self._tokens[token] = (label, user, panel_digest, self.clock())
        return token

    def resolve(self, token, label: str, user_id: str, alive) -> bool:
        got = self._tokens.get(token) if isinstance(token, str) else None
        if got is None or got[0] != label or got[1] != user_id:
            return False
        return self.clock() - got[3] <= SESSION_SECONDS and bool(alive(got[2]))


class PanelSessions:
    """The panel's sign-in sessions (a logout ends the owner sessions it opened)."""

    def __init__(self) -> None:
        self._live: set[str] = set()

    def issue(self, user: str) -> str:
        token = secrets.token_urlsafe(32)
        self._live.add(digest(token))
        return token

    def revoke(self, token: str) -> None:
        self._live.discard(digest(token))

    def alive(self, panel_digest: str) -> bool:
        return panel_digest in self._live


class Accounts:
    def __init__(self) -> None:
        self.current = None

    def save(self, account) -> None:
        self.current = account

    def clear(self) -> None:
        self.current = None


class Core:
    """The peers under 0.35.0's names, for one test's home."""

    ISSUER = "https://nix-ai.com"

    def __init__(self, home: Path, root: Path, apps, web_host: str) -> None:
        self.ARTEFACTOS = root
        self.APPS = apps
        self.web_host = web_host
        self.diario = Diary(home / "journal.jsonl")
        self.VISIBILITY = Gate(home / "visibility.json", self.diario)
        self.HANDOFFS = Codes()
        self.ARTIFACT_SESSIONS = Sessions()
        self.panel = PanelSessions()
        self.cuentas = Accounts()

    # ── what the edge asks ─────────────────────────────────────────────────────────────────────────────────────────
    def _artifact_folder(self, name):
        entry = self.APPS.registered(name) if isinstance(name, str) else None
        if entry is not None and entry.get("cwd"):
            return Path(entry["cwd"])
        folder = self.ARTEFACTOS / name if isinstance(name, str) else None
        return folder if folder is not None and folder.is_dir() else None

    def _visible(self, name) -> bool:
        return self.VISIBILITY.check(name, self._artifact_folder(name), {})

    def _owner(self, label: str, headers) -> bool:
        account = self.cuentas.current
        if account is None:
            return False
        return self.ARTIFACT_SESSIONS.resolve(owner_handoff.owner_token(headers), label, account.user_id,
                                              self.panel.alive)

    def _redeem(self, code, label: str):
        got = self.HANDOFFS.redeem(code, label)
        if got is None:
            return None
        token = self.ARTIFACT_SESSIONS.issue(label, *got)
        self.diario.append("artifacts", f"the owner opened {label} on the web")
        return token

    def _origenes_ok(self) -> set[str]:
        """Entrada's `panel.origins`: this computer's panel, and with an account its panel through the tunnel."""
        return set(PANEL_ORIGINS) | ({f"https://{self.web_host}"} if self.cuentas.current is not None else set())

    # ── what the tests ask ─────────────────────────────────────────────────────────────────────────────────────────
    def publish(self, name: str) -> dict:
        return self.VISIBILITY.publish(name, self._artifact_folder(name))

    def _with_visibility(self, row: dict) -> dict:
        name = row["name"]
        user, _, domain = self.web_host.partition(".")
        public = self.VISIBILITY.state(name)["public"]
        row["public"] = public
        row["web_url"] = f"https://{self.web_host}/ech0/handoff?artifact={quote(name)}&path=%2F&form=flat"
        row["public_address"] = f"https://{user}--{name}.{domain}/" if public else None
        row["remote_url"] = row["public_address"] if public else row["web_url"]
        return row
