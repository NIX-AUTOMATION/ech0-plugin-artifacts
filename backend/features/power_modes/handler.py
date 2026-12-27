"""Power modes: ECH0 starts an artifact by itself, by the mode its owner set.

Rule change 1 (S-029, Hector 2026-10-19): an app (apps.py) whose manifest
says `mode` starts by itself.

- `always`: at the panel's launch (`Keeper.boot`), and again after it ends
  by itself (a crash), after a backoff of min(2 * 2**(n - 1), 300) seconds
  for its n-th end in a row. Up 120 seconds in a row resets n. It restarts
  after each of its first CRASH_LIMIT (5) ends in a row; at the 6th it is
  `failed` until the owner wakes it, sets its mode, starts it, or the next
  launch. A busy port at a start counts as such an end.
- `on_demand`: when it is opened (`Keeper.wake`, from the bridge or the
  canvas), and stopped once IDLE_STOP (900) seconds pass with no open
  connection through the bridge (`Keeper.activity`).
- No mode, or a mode nobody approved: manual. Nothing starts it but the
  user or the agent on the user's request; it is never restarted nor
  stopped for being idle.

An app the owner or the agent stopped is held (`apps.AppManager.stop`): no mode
starts it until it is started again or its mode is set again.

Trust. The mode is a run key (artifact_store.RUN_KEYS), but before this
phase nothing wrote it and the agent's own file tools (the DC `write` and
`edit`) can still write `artifact.json` raw. So a mode starts nothing by
itself: the owner's approval does. `<home>/app-power.json` (`Approvals`,
0600, written by the panel process; the agent's `write` and `edit` (group
archivos) refuse it, fachada.py) holds {name: the SHA-256 of the
name and the run keys start, cwd, port, strip_prefix and mode}
(`apps.run_keys_digest`), set by the owner's route `/apps/<n>/mode` with
the digest `apps.AppManager.set_mode` returns, and dropped for manual, by
`/apps/<n>/remove`, `serve_remove`, a new artifact of that name, the
panel's delete and a start-time sweep of names with no app. An unreadable
or malformed file approves nothing and is said once per distinct error
(fail closed). Every automatic start goes through `apps.AppManager.auto_start`:
one read of the manifest, checked, hashed and launched as read. A raw edit
of any of those keys, an approval copied to another name, or a start
deduced from content (`runtime: node` and a `package.json` the agent wrote,
ech0#101: only an explicit `start` qualifies) starts nothing.

Who triggers a start. The owner: this Mac, the web owner with a session,
and the panel's `/apps/<n>/wake`. A visitor (the web, or the LAN): only an
`on_demand` app that is public (control._wake; on the web the bridge's
`visible` gate passed first), at most once per VISITOR_COOLDOWN (60)
seconds per app (a start that failed counts), and at most
VISITOR_RUNNING_MAX (2) apps a visitor started running at once; the idle
stop ends them. The agent: never by itself; `serve start` runs on the
user's request, and a new command breaks the approval. The publishing
review (control._review_public_artifacts, control._visible,
publishing.Visibility.check, apps.review_folder) never starts an app, and
the path form `/app/<name>/` never wakes one.

Residual risks, stated and not fenced here (ech0#115): the digest is
no secret, so a tool that runs as the user can forge `app-power.json` or
reach the panel's loopback as the owner: `shell` and `shell_input` (group
terminal) and the tools the agent creates (group agente, `tool_create` and
`tool_update`, js or sh). Of the agent's tools, only `write` and `edit`
(group archivos) refuse that file and `visibility.json` (fachada.py). And
the approval covers the command, not the code it runs: app code changed
through `artifacts_write` keeps the approval. A `docker compose up` gets
SIGTERM on its process group; past the grace period a SIGKILL can leave its
containers running (ech0#116).
"""

from __future__ import annotations

import threading

from ...lib.unconnected import unconnected
from ech0_plugin.platform import clock as kclock
from ...domain import rules
from ...domain.model import RunStatus
from ...domain.rules import (
    BACKOFF_BASE,
    BACKOFF_MAX,
    CRASH_LIMIT,
    IDLE_STOP,
    STABLE_UP,
    STARTING_MAX,
    TICK,
    VISITOR_COOLDOWN,
    VISITOR_RUNNING_MAX,
)
from ...application.approvals import approvals_of
from ...ports.runner import KeeperRunner, PowerApprovals

Approvals: type[PowerApprovals] = unconnected("artifacts", "Approvals", lambda: Approvals)
keeper_runner: KeeperRunner = unconnected("artifacts", "keeper_runner", lambda: keeper_runner)


class Keeper:
    """Starts, restarts and stops apps by their approved power mode.

    `manager()` and `approvals()` give the apps.AppManager and the Approvals to
    use (read at each call, so the panel's globals can be swapped);
    `clock()` is monotonic seconds; `allowed()` is False while the plan
    is blocked; `log(message)` is the panel's diary. Thread-safe: the
    bridge wakes from its review threads, the panel from its request
    threads, and `run` ticks in its own.

    Two locks. `_work` serializes boot, tick and wake, and every AppManager call
    they make (a launch, a kill, a port probe, a scan of the manifests) runs
    under it. `_data` guards only the keeper's own records and is never held
    across an AppManager call or a log. `activity` runs on the bridge's event
    loop (proxy_apps._forward), so it takes only `_data`: it never waits on
    the keeper's work. A launch that raises is logged and is no start ("launch
    failed"; for an `always` app, one more crash): one bad app never stops
    the others, the panel's start, the bridge or a wake."""

    def __init__(self, manager, approvals, clock=kclock.monotonic, allowed=lambda: True, log=lambda message: None,
                 idle_stop: float = IDLE_STOP, backoff_base: float = BACKOFF_BASE, tick: float = TICK) -> None:
        self._manager = manager
        self._approvals = approvals
        self.clock = clock
        self.allowed = allowed
        self.log = log
        self.idle_stop = idle_stop
        self.backoff_base = backoff_base
        self.every = tick
        self._work = threading.RLock()
        self._data = threading.Lock()
        self._crashes: dict[str, int] = {}
        self._exited_at: dict[str, float] = {}
        self._up_since: dict[str, float] = {}
        self._failed: set[str] = set()
        self._launched_at: dict[str, float] = {}
        self._open: dict[str, int] = {}
        self._last: dict[str, float] = {}
        self._visitor_at: dict[str, float] = {}
        self._visitor_started: set[str] = set()

    def delay(self, crashes: int) -> float:
        """The wait before restarting an `always` app after its `crashes`-th end in a row."""
        return rules.backoff(self.backoff_base, crashes)

    def _launch(self, name: str, approved, now: float) -> str:
        """`auto_start`'s answer, or "launch failed" when the launch raised
        (a moved cwd, a Popen error, a log that cannot be opened): logged."""
        try:
            result = self._manager().auto_start(name, approved, self.allowed)
        except Exception as err:  # boundary: process — the app's process; one that cannot start never stops the keeper
            self.log(f"{name}: its power mode could not start it: {err}")
            return "launch failed"
        if result == "started":
            with self._data:
                self._launched_at[name] = now
                self._up_since[name] = now
                self._last[name] = now
        return result

    def _crashed(self, name: str, now: float) -> None:
        """One more end in a row of an `always` app; past CRASH_LIMIT it is failed."""
        with self._data:
            self._crashes[name] = self._crashes.get(name, 0) + 1
            self._exited_at[name] = now
            self._up_since.pop(name, None)
            gave_up = rules.gave_up(self._crashes[name])
            if gave_up:
                self._failed.add(name)
        if gave_up:
            self.log(f"{name}: its power mode gave up after {CRASH_LIMIT} restarts in a row")

    def _start_always(self, name: str, approved, now: float) -> None:
        result = self._launch(name, approved, now)
        if result == "started":
            with self._data:
                self._exited_at.pop(name, None)
            self.log(f"{name} started by its power mode (always)")
        elif result in ("port busy", "launch failed"):
            self._crashed(name, now)

    def _each(self, modes: dict, look) -> None:
        """`look(name, mode)` for every app, each on its own: one that raises
        is logged and the next one is looked at."""
        for name, mode in modes.items():
            try:
                look(name, mode)
            except Exception as err:  # boundary: process — the app's process; one app's error never starves the others
                self.log(f"{name}: the power keeper could not look at it: {err}")

    def boot(self) -> None:
        """At the panel's launch: start every app whose approved mode is
        `always`, without waiting for any."""
        with self._work:
            now = self.clock()
            approved = approvals_of(self._approvals()).load()

            def look(name, mode):
                if mode == "always":
                    self._start_always(name, approved.get(name), now)
            self._each(self._manager().modes(approved), look)

    def tick(self, now: float | None = None) -> None:
        """One look at every app with an approved mode: restart an `always`
        one that ended, when its backoff is due; stop an idle `on_demand` one.
        First the kill switch's look: a running store-installed artifact it now
        refuses (the store revoked it) is stopped and held."""
        with self._work:
            now = self.clock() if now is None else now
            manager = self._manager()
            refused = getattr(manager, "stop_refused", None)
            for name in refused() if refused is not None else ():
                self.log(f"{name}: stopped by the kill switch")
            approved = approvals_of(self._approvals()).load()

            def look(name, mode):
                alive = manager.alive(name)
                if mode == "always":
                    self._tick_always(manager, name, alive, approved.get(name), now)
                else:
                    self._tick_on_demand(manager, name, alive, now)
            self._each(manager.modes(approved), look)

    def _tick_always(self, manager, name: str, alive, approved, now: float) -> None:
        if alive is True:
            # Up: started by someone (a failure is over, its count with it), and 120 s up resets the count.
            with self._data:
                if name in self._failed:
                    self._failed.discard(name)
                    self._crashes[name] = 0
                self._exited_at.pop(name, None)
                up = self._up_since.setdefault(name, now)
                if rules.is_stable(now, up):
                    self._crashes[name] = 0
            return
        with self._data:
            failed = name in self._failed
        if failed or manager.held(name):
            return
        with self._data:
            noticed = name in self._exited_at
        if alive is False and not noticed:
            self._crashed(name, now)
        with self._data:
            if name in self._failed:
                return
            due = self._exited_at.get(name)
            waiting = rules.is_waiting(now, due, lambda: self.delay(self._crashes.get(name, 0)))
        if not waiting:
            self._start_always(name, approved, now)

    def _tick_on_demand(self, manager, name: str, alive, now: float) -> None:
        with self._data:
            if alive is not True:
                self._last.pop(name, None)
                return
            last = self._last.setdefault(name, now)
            if not rules.is_idle(self._open.get(name, 0), now, last, self.idle_stop):
                return
        manager.idle_stop(name)
        with self._data:
            self._last.pop(name, None)
            self._visitor_started.discard(name)
        self.log(f"{name} stopped by its power mode: idle for {int(self.idle_stop)} s")

    def wake(self, name: str, visitor: bool) -> bool:
        """An open of `name`: start it when its approved mode lets this
        opener (the owner, or a `visitor`, see the module's docstring).
        True when it is starting or running; False when it stays off."""
        with self._work:
            now = self.clock()
            manager = self._manager()
            approved = approvals_of(self._approvals()).load().get(name)
            mode = manager.approved_mode(name, approved)
            if not rules.may_wake(mode, visitor):
                return False
            if manager.alive(name) is True:
                with self._data:
                    self._last[name] = now
                return True
            if visitor:
                with self._data:
                    if rules.in_cooldown(now, self._visitor_at.get(name, float("-inf"))):
                        return False
                    started = set(self._visitor_started)
                running = {n for n in started if manager.alive(n) is True}
                with self._data:
                    self._visitor_started = running
                    if rules.visitors_full(len(running)):
                        return False
                    self._visitor_at[name] = now
            else:
                self.forgive(name)
            if self._launch(name, approved, now) != "started":
                return False
            if visitor:
                with self._data:
                    self._visitor_started.add(name)
            self.log(f"{name} started by its power mode ({mode}), opened by {'a visitor' if visitor else 'the owner'}")
            return True

    def forgive(self, name: str) -> None:
        """An owner's action: a failed `always` app may start again, at the
        next tick (its last end is no new crash, and nothing is due)."""
        with self._data:
            self._failed.discard(name)
            self._crashes.pop(name, None)
            self._exited_at[name] = float("-inf")

    def activity(self, name: str, delta: int) -> None:
        """A connection to `name` through the bridge opened (+1) or closed
        (-1). It runs on the bridge's event loop: it takes only `_data`, so
        it never waits on the keeper's work."""
        with self._data:
            self._open[name] = max(0, self._open.get(name, 0) + delta)
            self._last[name] = self.clock()

    def state(self, name: str) -> str | None:
        """"failed", "held", "starting" (the keeper started it under
        STARTING_MAX seconds ago, it runs and does not listen yet) or None.
        Its records are copied under `_data`; the AppManager is asked with no
        keeper lock held."""
        with self._data:
            failed = name in self._failed
            launched = self._launched_at.get(name)
        if failed:
            return "failed"
        manager = self._manager()
        if manager.held(name):
            return "held"
        if (rules.is_starting(self.clock, launched) and manager.alive(name) is True
                and not manager.listening(name)):
            return "starting"
        return None

    def run(self, stop: threading.Event) -> None:
        """Tick every `every` seconds until `stop` is set. A tick that fails
        is logged and the next one runs."""
        while not stop.wait(self.every):
            try:
                self.tick()
            except Exception as err:  # boundary: process — the apps' processes; one bad tick does not end the keeper
                self.log(f"the power keeper's tick failed: {err}")


# ── the use cases: the owner sets a mode and approves its keys, wakes an artifact, and the panel's start-up ─────────
def change_mode(apps, approvals, keeper, name, mode, journal) -> RunStatus:
    """The owner's Settings › Artifacts: `mode` is "always", "on_demand" or "manual". The run keys are written as they
    are and approved as written (manual drops the approval), the keeper forgives a failure, the journal says so.
    ValueError: a mode out of the three, the keys not vetted, no app."""
    if mode not in ("always", "on_demand", "manual"):
        raise ValueError("mode must be always, on_demand or manual")
    approvals = approvals_of(approvals)
    digest = apps.set_mode(name, None if mode == "manual" else mode)
    if mode == "manual":
        approvals.drop([name])
    else:
        approvals.approve(name, digest)
    keeper.forgive(name)
    journal("apps", f"{name}: power mode {mode}")
    return RunStatus.from_row(apps.current_state(name))


def wake(apps, keeper, name) -> tuple[RunStatus, bool]:
    """The owner's open from the canvas: start the app its approved mode lets the owner start. Its row, and whether it is
    starting or running now. ValueError: no app."""
    apps.current_state(name)
    woken = keeper.wake(name, visitor=False)
    return RunStatus.from_row(apps.current_state(name)), woken


def forget_gone(apps, approvals, journal) -> None:
    """Forget every approval whose name is no app any more (an artifact the agent deleted, an app removed while the panel was
    off), so a new app of that name starts manual. Only once the run keys are vetted: before, no app is listed and every
    approval would look gone. A failure is journaled."""
    approvals = approvals_of(approvals)
    try:
        if not apps.vetted():
            return
        gone = sorted(n for n in approvals.load() if apps.registered(n) is None)
        if gone and approvals.drop(gone):
            journal("apps", f"power modes of gone apps forgotten: {', '.join(gone)[:400]}")
    except (OSError, ValueError) as err:  # the panel starts even if the sweep breaks
        journal("apps", f"the power sweep failed: {err}")


def start_keeper(keeper, sweep, stop, journal) -> None:
    """At the panel's start, after the migration: the approvals' sweep, the boot of every approved `always` app and the keeper's
    loop in its thread. A boot that fails is journaled, and the loop and the panel start anyway."""
    sweep()
    try:
        keeper.boot()
    except Exception as err:  # boundary: process — the apps' processes; the panel starts even if the boot breaks
        journal("apps", f"the power modes' boot failed: {err}")
    keeper_runner.start(keeper.run, stop, "ech0-keeper")


def wake_on_open(keeper, label, viewer, tier, is_public, journal) -> bool:
    """The bridge's open of `label` that may start it: the owner on this Mac or the web wakes any approved mode; a visitor (the
    web or the LAN) only a public one, which the keeper bounds further. True when it is starting or running; False, journaled,
    when it raises (the bridge then answers the offline page)."""
    try:
        if viewer == "owner" and tier in ("mac", "web"):
            return keeper.wake(label, visitor=False)
        if tier not in ("web", "lan") or not is_public(label):
            return False
        return keeper.wake(label, visitor=True)
    except Exception as err:  # boundary: process — the app's process; an open that cannot wake answers offline
        journal("apps", f"{label}: the open could not wake it: {err}")
        return False
