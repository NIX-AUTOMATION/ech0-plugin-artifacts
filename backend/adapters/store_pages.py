"""`StorePages` when app/ connected none (a process that only imports artifacts' api): a name with an install record
(`<home>/plugins/<name>/install.json`, which the marketplace's install writes and no edit of the artifact removes) is
refused, never served as the owner's; the owner's own are served as always. app/ connects the plugins context's, which
reads the record, the kill switch and the grants."""

from __future__ import annotations

import os

from ech0_plugin.platform import paths

NOT_CONNECTED = "this store package is neither served nor started: the kill switch is not connected in this process"
# The policy a page that is refused anyway would carry: nothing loads, nothing frames it.
CLOSED_CSP = "default-src 'none'; frame-ancestors 'none'"


class RecordsOnly:
    def is_store_installed(self, name: str) -> bool:
        if not name or "/" in name or "\x00" in name or name in (".", ".."):
            return True
        try:
            return os.path.lexists(os.path.join(os.fspath(paths.home()), "plugins", name, "install.json"))
        except (OSError, ValueError):
            return True

    def page_refusal(self, name: str) -> str | None:
        return NOT_CONNECTED if self.is_store_installed(name) else None

    def page_csp(self, name: str) -> str | None:
        return CLOSED_CSP if self.is_store_installed(name) else None


class MarketplacePages:
    """`StorePages` over nix-marketplace (`nix.marketplace@1 pages.state {name}` -> `{"installed", "refusal", "csp"}`):
    the install record, the kill switch and the grants are the marketplace's. Asked off the edge's event loop (the
    edge's `store_package` and its static pages run on its lookup pool). No answer, or a malformed one, falls back to
    RecordsOnly: a name with an install record is refused and gets the closed policy, never served as the owner's.
    Answers are kept `TTL_S` seconds; `forget()` drops them (the marketplace's `PackageChanged`)."""

    TTL_S = 5.0

    def __init__(self, ask, clock=None) -> None:
        import threading
        import time

        self._ask = ask
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._kept: dict[str, tuple[float, dict]] = {}
        self._fallback = RecordsOnly()

    def forget(self) -> None:
        with self._lock:
            self._kept.clear()

    def _state(self, name: str) -> dict | None:
        now = self._clock()
        with self._lock:
            kept = self._kept.get(name)
            if kept is not None and now - kept[0] < self.TTL_S:
                return kept[1]
        try:
            answer = self._ask(name)
        except Exception:  # noqa: BLE001 - a peer that fails is a peer that did not answer
            answer = None
        if not (isinstance(answer, dict) and isinstance(answer.get("installed"), bool)
                and (answer.get("refusal") is None or isinstance(answer.get("refusal"), str))
                and (answer.get("csp") is None or isinstance(answer.get("csp"), str))):
            return None
        if answer["installed"] and answer.get("csp") is None:
            return None  # an installed package always has a policy: a reply without one is not trusted
        with self._lock:
            self._kept[name] = (now, answer)
        return answer

    def is_store_installed(self, name: str) -> bool:
        state = self._state(name)
        return self._fallback.is_store_installed(name) if state is None else state["installed"]

    def page_refusal(self, name: str) -> str | None:
        state = self._state(name)
        if state is None:
            return self._fallback.page_refusal(name)
        return state.get("refusal") if state["installed"] else None

    def page_csp(self, name: str) -> str | None:
        state = self._state(name)
        if state is None:
            return self._fallback.page_csp(name)
        return state.get("csp") if state["installed"] else None
