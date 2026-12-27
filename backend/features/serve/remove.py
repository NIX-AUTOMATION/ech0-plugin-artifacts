"""serve_remove: an artifact stops being an app.

It stops, its run keys are dropped from its manifest (one commit) and its approval goes; the folder stays. Refused with a
ValueError while the run keys are not vetted and for a name that is no app."""

from __future__ import annotations

from collections.abc import Callable

from ...application.approvals import approvals_of


def remove(apps, approvals, name, journal: Callable[[str, str], None], by_panel: bool = False) -> None:
    """Remove `name`, drop its approval and say so in the journal: "quitada", or "quitada desde el panel" when the owner did it there."""
    apps.remove(name)
    approvals_of(approvals).drop([name])
    journal("apps", f"{name} quitada" + (" desde el panel" if by_panel else ""))
