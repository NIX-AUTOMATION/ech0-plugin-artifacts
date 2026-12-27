"""The owner's power-mode approvals as app/ holds them: opaque, so only artifacts' own use cases unwrap them."""

from __future__ import annotations

from ..ports.runner import PowerApprovals


class OpenApprovals:
    """The owner's approvals as app/ holds them (api.open_approvals): it hands them to artifacts' functions and can do
    nothing else with them, so only artifacts' own use case (`change_mode`, the owner's choice in Settings) approves a
    power mode."""

    __slots__ = ("_approvals",)

    def __init__(self, approvals: PowerApprovals):
        self._approvals = approvals


def approvals_of(approvals: OpenApprovals | PowerApprovals) -> PowerApprovals:
    """The approvals behind what a caller handed in: an OpenApprovals, or the approvals themselves (tests swap one in)."""
    return approvals._approvals if isinstance(approvals, OpenApprovals) else approvals
