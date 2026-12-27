"""nix-publish's public/private registry as artifacts' migration and its rollback reach it (`known`, `entries`, `drop`,
`adopt_public`, `restore`), over the same `visibility.json` with the same shapes: a test double copied from
nix-publish's `Visibility` (plugins/nix-publish/backend/features/review/handler.py), the parts the migration calls.
In the running set these go to nix-publish over `nix.publish@1` (adapters/peers.py `Publications`); nix-publish keeps
its own tests of the real class. A broken file reads as None (nothing written), as there."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path


class RegistryFile:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()

    def _read(self) -> dict | None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"names": {}}
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or not isinstance(data.get("names"), dict):
            return None
        return data

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + f".tmp{os.getpid()}")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        os.replace(tmp, self.path)

    def known(self):
        with self._lock:
            data = self._read()
        if data is None:
            return None
        return set(data["names"]), data.get("migrated_app_flags") is True

    def adopt_public(self, names, mark_flags: bool = False):
        with self._lock:
            data = self._read()
            if data is None:
                return None
            marked = data.get("migrated_app_flags") is True
            if mark_flags and marked:
                return []
            made = sorted({n for n in names if isinstance(n, str) and n not in data["names"]})
            for name in made:
                data["names"][name] = {"public": True, "scan": None}
            if mark_flags:
                data["migrated_app_flags"] = True
            if made or (mark_flags and not marked):
                self._save(data)
            return made

    def entries(self, names):
        with self._lock:
            data = self._read()
        if data is None:
            return None
        return {n: data["names"][n] for n in names if n in data["names"]}

    def restore(self, entries: dict):
        with self._lock:
            data = self._read()
            if data is None:
                return None
            made = sorted(n for n in entries if isinstance(n, str) and n not in data["names"])
            for name in made:
                data["names"][name] = entries[name]
            if made:
                self._save(data)
            return made

    def drop(self, names, unmark_flags: bool = False) -> bool:
        with self._lock:
            data = self._read()
            if data is None:
                return False
            gone = [n for n in names if n in data["names"]]
            for name in gone:
                del data["names"][name]
            if unmark_flags and "migrated_app_flags" in data:
                del data["migrated_app_flags"]
            elif not gone:
                return True
            self._save(data)
            return True

    def unpublish(self, name: str) -> None:
        """The owner's choice as nix-publish writes it: private, the acceptance of personal data forgotten, the last
        review kept."""
        with self._lock:
            data = self._read() or {"names": {}}
            entry = data["names"].get(name) if isinstance(data["names"].get(name), dict) else {}
            entry = {**entry, "public": False}
            entry.pop("accepted", None)
            entry.pop("personal_accepted", None)
            data["names"][name] = entry
            self._save(data)

    # What the tests read back (nix-publish's `is_public`, `public_names_at`).
    def is_public(self, name: str) -> bool:
        data = self._read() or {"names": {}}
        entry = data["names"].get(name)
        return isinstance(entry, dict) and entry.get("public") is True
