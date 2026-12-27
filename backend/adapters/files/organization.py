"""The owner's own order of the artifacts on disk: `<home>/artifact-organization.json` (domain/organization.py's
shape), written whole and 0600 by the panel's process (kernel.paths.save_registry). Metadata only: no artifact's
file is ever touched here. A file that cannot be read organizes nothing and is never written over."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterable
from pathlib import Path

from ech0_plugin.platform.paths import save_registry
from ...domain import organization as rules

FILE_NAME = "artifact-organization.json"


class OrganizationFile:
    """Reads and changes the registry under one lock. Every call is told which artifacts exist now."""

    def __init__(self, path: Path, log: Callable[[str], None] = lambda message: None) -> None:
        self.path = Path(path)
        self.log = log
        self._lock = threading.Lock()
        self._error: str | None = None

    def _read(self) -> dict:
        try:
            text = self.path.read_text()
        except FileNotFoundError:
            self._error = None
            return rules.empty()
        except OSError as err:
            raise self._unreadable(str(err)) from err
        try:
            data = rules.well_formed(json.loads(text))
        except ValueError as err:
            raise self._unreadable(str(err)) from err
        if data is None:
            raise self._unreadable("not a version 1 organization")
        self._error = None
        return data

    def _unreadable(self, why: str) -> rules.Unreadable:
        if self._error != why:
            self._error = why
            self.log(f"{FILE_NAME} cannot be read: {why}; no artifact is pinned or grouped until it is fixed")
        return rules.Unreadable("no pude leer cómo tienes ordenados los artifacts; no cambié nada")

    def snapshot(self, existing: Iterable[str]) -> dict:
        """What holds now for the artifacts that exist; nothing organized when the file cannot be read."""
        with self._lock:
            try:
                return rules.pruned(self._read(), set(existing))
            except rules.Unreadable:
                return rules.empty()

    def change(self, existing: Iterable[str], change: Callable[[dict], object]) -> object:
        """Applies `change` to the registry (pruned to what exists) and writes it whole; its answer is returned.
        Unreadable when the file cannot be read; what `change` raises leaves the file as it was."""
        with self._lock:
            data = rules.pruned(self._read(), set(existing))
            answer = change(data)
            save_registry(self.path, data)
            return answer

    def forget(self, name: str) -> None:
        """A deleted artifact: its pin and its place in a group go now (an unreadable file is left as it is)."""
        with self._lock:
            try:
                data = self._read()
            except rules.Unreadable:
                return
            if rules.forget(data, name):
                save_registry(self.path, data)
