"""power_modes: the owner's use cases (set a mode and approve its keys, wake, forget what is gone, the panel's start-up, an open
that wakes), with the manager, the approvals and the keeper handed in as fakes. The keeper's own clock, backoff and limits are
test_power.py's."""

import threading

import pytest

from backend.features.power_modes import handler


def row(name="dash", **changes):
    base = {"name": name, "path": f"/apps/{name}/", "command": "node p.js", "cwd": "/x", "port": 51001, "strip_prefix": False,
            "mode": None, "running": False, "listening": False}
    return {**base, **changes}


class Apps:
    def __init__(self, vetted=True, registered=()):
        self.modes, self._vetted, self._registered = [], vetted, set(registered)

    def set_mode(self, name, mode):
        self.modes.append((name, mode))
        return f"digest-of-{name}-{mode}"

    def current_state(self, name):
        if name == "nobody":
            raise ValueError("no such app")
        return row(name, mode=self.modes[-1][1] if self.modes else None)

    def vetted(self):
        return self._vetted

    def registered(self, name):
        return {"name": name} if name in self._registered else None


class Approvals:
    def __init__(self, held=()):
        self.approved, self.dropped, self.held = [], [], {n: "d" for n in held}

    def approve(self, name, digest):
        self.approved.append((name, digest))

    def drop(self, names):
        self.dropped.append(list(names))
        return True

    def load(self):
        return dict(self.held)


class Keeper:
    def __init__(self, woken=True, error=None):
        self.forgiven, self.wakes, self.woken, self.error = [], [], woken, error

    def forgive(self, name):
        self.forgiven.append(name)

    def wake(self, name, visitor):
        if self.error:
            raise self.error
        self.wakes.append((name, visitor))
        return self.woken


def test_always_and_on_demand_approve_the_keys_as_written():
    for mode in ("always", "on_demand"):
        apps, approvals, keeper, journal = Apps(), Approvals(), Keeper(), []
        status = handler.change_mode(apps, approvals, keeper, "dash", mode, lambda kind, text: journal.append((kind, text)))
        assert apps.modes == [("dash", mode)] and approvals.approved == [("dash", f"digest-of-dash-{mode}")] and approvals.dropped == []
        assert keeper.forgiven == ["dash"] and journal == [("apps", f"dash: power mode {mode}")]
        assert status.name == "dash" and status.spec.mode == mode


def test_manual_drops_the_approval_and_approves_nothing():
    apps, approvals, keeper = Apps(), Approvals(), Keeper()
    handler.change_mode(apps, approvals, keeper, "dash", "manual", lambda kind, text: None)
    assert apps.modes == [("dash", None)] and approvals.approved == [] and approvals.dropped == [["dash"]]


@pytest.mark.parametrize("mode", ["weird", None, 3, ""])
def test_a_mode_out_of_the_three_changes_nothing(mode):
    apps, approvals, keeper = Apps(), Approvals(), Keeper()
    with pytest.raises(ValueError, match="mode must be always, on_demand or manual"):
        handler.change_mode(apps, approvals, keeper, "dash", mode, lambda kind, text: None)
    assert apps.modes == [] and approvals.approved == [] and approvals.dropped == [] and keeper.forgiven == []


def test_wake_answers_the_row_and_whether_it_is_starting():
    keeper = Keeper(woken=False)
    status, woken = handler.wake(Apps(), keeper, "dash")
    assert status.name == "dash" and woken is False and keeper.wakes == [("dash", False)]
    with pytest.raises(ValueError, match="no such app"):
        handler.wake(Apps(), keeper, "nobody")
    assert keeper.wakes == [("dash", False)]


def test_forget_gone_drops_only_the_approvals_of_names_that_are_no_app():
    approvals, journal = Approvals(held=("kept", "gone", "also")), []
    handler.forget_gone(Apps(registered=("kept",)), approvals, lambda kind, text: journal.append(text))
    assert approvals.dropped == [["also", "gone"]] and journal == ["power modes of gone apps forgotten: also, gone"]


def test_forget_gone_waits_for_the_keys_to_be_vetted():
    approvals = Approvals(held=("gone",))
    handler.forget_gone(Apps(vetted=False), approvals, lambda kind, text: pytest.fail("nothing to say"))
    assert approvals.dropped == []


def test_forget_gone_that_breaks_is_journaled_and_does_not_raise():
    class Broken(Approvals):
        def load(self):
            raise OSError("no file")

    journal = []
    handler.forget_gone(Apps(), Broken(), lambda kind, text: journal.append(text))
    assert journal == ["the power sweep failed: no file"]


def test_the_panels_start_sweeps_boots_and_starts_the_loop():
    order, stop = [], threading.Event()
    stop.set()

    class Loop:
        def boot(self):
            order.append("boot")

        def run(self, event):
            order.append("run")

    handler.start_keeper(Loop(), lambda: order.append("sweep"), stop, lambda kind, text: order.append(text))
    for t in threading.enumerate():
        if t.name == "ech0-keeper":
            t.join(2)
    assert order == ["sweep", "boot", "run"]


def test_a_boot_that_fails_is_journaled_and_the_loop_starts_anyway():
    journal, stop, ran = [], threading.Event(), threading.Event()

    class Loop:
        def boot(self):
            raise RuntimeError("bad boot")

        def run(self, event):
            ran.set()

    handler.start_keeper(Loop(), lambda: None, stop, lambda kind, text: journal.append(text))
    assert ran.wait(2) and journal == ["the power modes' boot failed: bad boot"]


@pytest.mark.parametrize("viewer, tier, public, visitor, expected", [
    ("owner", "mac", False, False, True), ("owner", "web", False, False, True),
    ("owner", "lan", True, True, True), ("owner", "lan", False, None, False),
    ("visitor", "web", True, True, True), ("visitor", "lan", True, True, True),
    ("visitor", "web", False, None, False), ("visitor", "mac", True, None, False), ("visitor", None, True, None, False),
])
def test_who_may_wake_what(viewer, tier, public, visitor, expected):
    keeper = Keeper()
    got = handler.wake_on_open(keeper, "dash", viewer, tier, lambda name: public, lambda kind, text: None)
    assert got is expected
    assert keeper.wakes == ([] if visitor is None else [("dash", visitor)])


def test_an_open_that_cannot_wake_answers_false_and_is_journaled():
    journal = []
    keeper = Keeper(error=RuntimeError("no wake"))
    assert handler.wake_on_open(keeper, "dash", "owner", "mac", lambda name: True, lambda kind, text: journal.append((kind, text))) is False
    assert journal == [("apps", "dash: the open could not wake it: no wake")]
