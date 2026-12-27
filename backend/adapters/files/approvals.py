"""The owner's approvals of power modes on disk: `<home>/app-power.json`. Moved from `features/power_modes/handler.py`
as it was."""

from __future__ import annotations

import json
import threading
from pathlib import Path

from ...domain.rules import DIGEST
from ..runner import runs as apps


class Approvals:
    """The owner's approvals of power modes: `<home>/app-power.json`,
    {"version": 1, "approved": {name: digest}}, written whole and 0600
    (apps.save_registry) by the panel process. `write` and `edit` (group
    archivos) refuse it; `shell` and `shell_input` (group terminal) and the
    tools the agent creates (group agente) can still write it, as the
    user (ech0#115)."""

    def __init__(self, path: Path, log=lambda message: None) -> None:
        self.path = Path(path)
        self.log = log
        self._lock = threading.Lock()
        self._error: str | None = None

    def _fail(self, why: str) -> None:
        if self._error != why:
            self._error = why
            self.log(f"app-power.json cannot be read: {why}; no power mode starts anything")

    def _read(self) -> dict | None:
        """{name: digest}; {} with no file; None (and said once per distinct
        error) when it cannot be read or is not a well-formed registry."""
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
        approved = data.get("approved") if isinstance(data, dict) and data.get("version") == 1 else None
        if not isinstance(approved, dict) or not all(
                isinstance(k, str) and isinstance(v, str) and DIGEST.fullmatch(v) for k, v in approved.items()):
            self._fail("not a version 1 registry of digests")
            return None
        self._error = None
        return dict(approved)

    def load(self) -> dict[str, str]:
        """Every approval; none when the file cannot be read (fail closed)."""
        with self._lock:
            found = self._read()
        return {} if found is None else found

    def digest_of(self, name) -> str | None:
        return self.load().get(name)

    def approve(self, name: str, digest: str) -> None:
        """Approve `name`'s run keys as `digest`. A file that cannot be read
        is never written over (ValueError)."""
        if not DIGEST.fullmatch(digest or ""):
            raise ValueError("an approval is a SHA-256 digest")
        with self._lock:
            current = self._read()
            if current is None:
                raise ValueError("app-power.json cannot be read: the power mode is not saved")
            current[name] = digest
            apps.save_registry(self.path, {"version": 1, "approved": current})

    def drop(self, names) -> bool:
        """Forget the approvals of `names`. False when the file cannot be
        read or written (nothing is written over it)."""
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
                apps.save_registry(self.path, {"version": 1, "approved": current})
            except OSError as err:
                self.log(f"app-power.json could not be written: {err}")
                return False
            return True
