"""The person's panel permissions on disk: `<home>/artifact-panel.json` (2.6.0), the pattern of the power approvals
(approvals.py): `{"version": 1, "grants": {name: {"digest", "granted", "at"}}}`, written whole and 0600 by this
plugin's process. `digest` is what the grant was given for (domain/panel.digest of the request then); `granted` what
the person allowed (domain/panel's canonical form); `at` when, in seconds since the epoch.

Only `panel.grant` and `panel.revoke` write it, with the person's own click (features/panel); ArtifactDeleted drops
the artifact's entry. A file that cannot be read grants nothing (fail closed) and is never written over."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterable
from pathlib import Path

from ech0_plugin.platform.paths import save_registry

from ...domain import panel as rules
from ...domain.rules import DIGEST

FILE_NAME = "artifact-panel.json"


class PanelGrants:
    def __init__(self, path: Path, log: Callable[[str], None] = lambda message: None) -> None:
        self.path = Path(path)
        self.log = log
        self._lock = threading.Lock()
        self._error: str | None = None

    def _fail(self, why: str) -> None:
        if self._error != why:
            self._error = why
            self.log(f"{FILE_NAME} cannot be read: {why}; no artifact in the panel has any permission")

    def _read(self) -> dict | None:
        """{name: record}; {} with no file; None (said once per distinct error) when it cannot be read or is not a
        well-formed registry."""
        try:
            text = self.path.read_text()
        except FileNotFoundError:
            self._error = None
            return {}
        except OSError as err:
            self._fail(str(err))
            return None
        try:
            data = json.loads(text)
        except ValueError as err:
            self._fail(str(err))
            return None
        grants = data.get("grants") if isinstance(data, dict) and data.get("version") == 1 else None
        if not isinstance(grants, dict) or not all(_well_formed(k, v) for k, v in grants.items()):
            self._fail("not a version 1 registry of panel permissions")
            return None
        self._error = None
        return {k: {"digest": v["digest"], "granted": rules.canonical(v["granted"]), "at": v["at"]}
                for k, v in grants.items()}

    def load(self) -> dict[str, dict]:
        """Every record; none when the file cannot be read (fail closed)."""
        with self._lock:
            found = self._read()
        return {} if found is None else found

    def get(self, name: str) -> dict | None:
        return self.load().get(name)

    def put(self, name: str, digest: str, granted: dict, at: float) -> dict:
        """The record of `name`, written whole. A file that cannot be read is never written over (ValueError)."""
        if not DIGEST.fullmatch(digest or ""):
            raise ValueError("a panel permission names the request's SHA-256 digest")
        record = {"digest": digest, "granted": rules.canonical(granted), "at": float(at)}
        with self._lock:
            current = self._read()
            if current is None:
                raise ValueError(f"{FILE_NAME} cannot be read: the permission is not saved")
            current[name] = record
            save_registry(self.path, {"version": 1, "grants": current})
        return record

    def drop(self, names: Iterable[str]) -> bool:
        """Forget the records of `names`. False when the file cannot be read or written (nothing is written over)."""
        with self._lock:
            current = self._read()
            if current is None:
                return False
            gone = [n for n in names if n in current]
            if not gone:
                return True
            for name in gone:
                del current[name]
            try:
                save_registry(self.path, {"version": 1, "grants": current})
            except OSError as err:
                self.log(f"{FILE_NAME} could not be written: {err}")
                return False
            return True


def _well_formed(name: object, record: object) -> bool:
    return (isinstance(name, str) and isinstance(record, dict) and isinstance(record.get("digest"), str)
            and DIGEST.fullmatch(record["digest"]) is not None and rules.request_error(record.get("granted")) is None
            and isinstance(record.get("at"), (int, float)) and not isinstance(record.get("at"), bool))
