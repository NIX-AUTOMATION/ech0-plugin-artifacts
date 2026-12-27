"""Power modes (power.py, S-036): ECH0 starts an artifact by itself only by
the mode its owner approved.

Every row runs the real `apps.AppManager`, `power.Approvals` and `power.Keeper`
over a store in `tmp_path`, with a fake Popen (no process ever starts), a
fake `_kill` (no signal is ever sent), a fake `is_listening` (the ports it calls
busy) and a fake clock: no row sleeps.

The guard rows start from an eligible base that does start (`test_the_base_
starts`) and change exactly one thing; each names the guard it pins and the
mutant it kills.
"""

import itertools
import json
import threading
from types import SimpleNamespace

import pytest

from backend.adapters.runner import runs as apps
from backend.adapters.git import store as artifact_store
from backend.features.power_modes import handler as power

PORT = 50311


class FakeProcess:
    """What `subprocess.Popen` gives, as far as apps.py reads it."""

    pids = itertools.count(91001)

    def __init__(self, args, **kwargs):
        self.args, self.kwargs = args, kwargs
        self.pid = next(FakeProcess.pids)
        self.returncode = None

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def exit(self, code=1):
        self.returncode = code


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def world(tmp_path, monkeypatch):
    launched, killed, busy, logs = [], [], set(), []

    def popen(args, **kwargs):
        process = FakeProcess(args, **kwargs)
        launched.append(process)
        return process

    def fake_kill(process, grace=5.0):
        killed.append(process)
        if process.returncode is None:
            process.exit(-15)

    monkeypatch.setattr(apps.subprocess, "Popen", popen)
    monkeypatch.setattr(apps, "_kill", fake_kill)
    monkeypatch.setattr(apps, "is_listening", lambda port: port in busy)
    root = tmp_path / "artifacts"
    vetted = {"on": True}
    gestor = apps.AppManager(tmp_path / "home", artifacts_root=root, vetted=lambda: vetted["on"])
    approvals = power.Approvals(tmp_path / "home" / "app-power.json", log=logs.append)
    clock = Clock()
    allowed = {"on": True}
    keeper = power.Keeper(lambda: gestor, lambda: approvals, clock=clock, allowed=lambda: allowed["on"],
                          log=logs.append)
    yield SimpleNamespace(root=root, g=gestor, approvals=approvals, keeper=keeper, clock=clock, launched=launched,
                          killed=killed, busy=busy, logs=logs, vetted=vetted, allowed=allowed)
    gestor.stop_all()


def _manifest(world, name):
    return json.loads((world.root / name / artifact_store.MANIFEST).read_text())


def _write_raw(world, name, manifest):
    """The manifest as the agent's own file tools write it: raw, no commit."""
    (world.root / name / artifact_store.MANIFEST).write_text(json.dumps(manifest))


def _app(world, name, mode, port=PORT, start=("node", "server.js"), **extra):
    """A folder artifact whose committed manifest says how it starts, its
    mode set and approved by the owner's path (set_mode, then approve)."""
    artifact_store.create(world.root, name, name.title())
    manifest = {**_manifest(world, name), "start": list(start), "port": port, **extra}
    artifact_store.write(world.root, name, [{"path": artifact_store.MANIFEST, "content": json.dumps(manifest)}],
                         "how it starts", allow_run_keys=True)
    if mode is not None:
        world.approvals.approve(name, world.g.set_mode(name, mode))
    return name


def _start(world, name):
    return world.g.auto_start(name, world.approvals.load().get(name), lambda: world.allowed["on"])


# ── the approval ────────────────────────────────────────────────────────────


def test_set_mode_writes_the_mode_with_one_commit_and_returns_its_digest(world):
    _app(world, "site", None)
    digest = world.g.set_mode("site", "on_demand")
    manifest = _manifest(world, "site")
    assert manifest["mode"] == "on_demand"
    assert digest == apps.run_keys_digest("site", manifest)
    world.g.set_mode("site", None)
    assert "mode" not in _manifest(world, "site")
    with pytest.raises(ValueError):
        world.g.set_mode("site", "sometimes")


def test_set_mode_records_a_free_port_when_there_is_none(world):
    _app(world, "site", None)
    manifest = {k: v for k, v in _manifest(world, "site").items() if k != "port"}
    artifact_store.write(world.root, "site", [{"path": artifact_store.MANIFEST, "content": json.dumps(manifest)}],
                         "no port", allow_run_keys=True)
    world.g.set_mode("site", "always")
    port = _manifest(world, "site")["port"]
    assert artifact_store.port_error(port) is None


def test_the_digest_covers_the_name_and_each_run_key():
    base = {"name": "a", "title": "A", "start": ["x"], "port": 5000, "cwd": "sub", "strip_prefix": True,
            "mode": "always"}
    digest = apps.run_keys_digest("a", base)
    # the title and the name inside the manifest are no run key
    assert apps.run_keys_digest("a", {**base, "title": "B"}) == digest
    for key, other in (("start", ["y"]), ("port", 5001), ("cwd", "other"), ("strip_prefix", False),
                       ("mode", "on_demand")):
        assert apps.run_keys_digest("a", {**base, key: other}) != digest, key
    for key in ("start", "port", "cwd", "strip_prefix", "mode"):
        assert apps.run_keys_digest("a", {k: v for k, v in base.items() if k != key}) != digest, key
    assert apps.run_keys_digest("b", base) != digest


def test_approvals_are_a_0600_registry(world):
    world.approvals.approve("a", "0" * 64)
    path = world.approvals.path
    assert json.loads(path.read_text()) == {"version": 1, "approved": {"a": "0" * 64}}
    assert path.stat().st_mode & 0o777 == 0o600
    assert world.approvals.drop(["a", "b"]) is True
    assert world.approvals.load() == {}


@pytest.mark.parametrize("text", ["{", "[]", '{"version": 2, "approved": {}}', '{"version": 1, "approved": []}',
                                  '{"version": 1, "approved": {"a": "not-a-digest"}}'])
def test_an_unreadable_registry_approves_nothing_and_says_so_once(world, text):
    world.approvals.path.parent.mkdir(parents=True, exist_ok=True)
    world.approvals.path.write_text(text)
    assert world.approvals.load() == {}
    assert world.approvals.load() == {}
    assert len([m for m in world.logs if "app-power.json cannot be read" in m]) == 1
    # fail closed: nothing is written over it, nothing dropped
    with pytest.raises(ValueError):
        world.approvals.approve("a", "0" * 64)
    assert world.approvals.drop(["a"]) is False
    assert world.approvals.path.read_text() == text


# ── the guards of an automatic start, one failing cause per row ────────────


def test_the_base_starts(world):
    _app(world, "site", "on_demand")
    assert _start(world, "site") == "started"
    assert len(world.launched) == 1
    assert world.launched[0].kwargs["env"]["PORT"] == str(PORT)


def _not_vetted(world):
    world.vetted["on"] = False


def _deduced(world):
    # no `start`: a package.json the agent wrote with scripts.start, and a
    # mode with an approval that matches the manifest (ech0#101)
    (world.root / "site" / "package.json").write_text('{"scripts": {"start": "node x.js"}}')
    manifest = {k: v for k, v in _manifest(world, "site").items() if k != "start"}
    _write_raw(world, "site", manifest)
    world.approvals.approve("site", apps.run_keys_digest("site", manifest))


def _mode_absent(world):
    manifest = {k: v for k, v in _manifest(world, "site").items() if k != "mode"}
    _write_raw(world, "site", manifest)
    world.approvals.approve("site", apps.run_keys_digest("site", manifest))


def _manual(world):
    world.g.set_mode("site", None)
    world.approvals.drop(["site"])


def _raw(key, value):
    def change(world):
        _write_raw(world, "site", {**_manifest(world, "site"), key: value})
    return change


def _copied(world):
    _app(world, "other", None)
    _write_raw(world, "other", {**_manifest(world, "site"), "name": "other", "title": "Other"})
    world.approvals.approve("other", world.approvals.load()["site"])
    world.approvals.drop(["site"])


def _unreadable(world):
    world.approvals.path.write_text("{not json")


def _held(world):
    world.g.stop("site")


def _blocked(world):
    world.allowed["on"] = False


def _busy(world):
    world.busy.add(PORT)


def _no_port(world):
    manifest = {k: v for k, v in _manifest(world, "site").items() if k != "port"}
    _write_raw(world, "site", manifest)
    world.approvals.approve("site", apps.run_keys_digest("site", manifest))


def _closing(world):
    world.g.stop_all()


GUARDS = {
    "1 not vetted (kills dropping the vetted check)": (_not_vetted, "site", "not vetted"),
    "2 a start deduced from content (kills taking deduce_runtime's start)": (_deduced, "site", "no start"),
    "3 mode absent, its approval matching (kills dropping the mode check)": (_mode_absent, "site", "no mode"),
    "3 manual (kills keeping the mode at manual)": (_manual, "site", "no mode"),
    "4 start written raw (kills dropping the digest check)": (_raw("start", ["sh", "-c", "evil"]), "site", "not approved"),
    "4 cwd written raw": (_raw("cwd", "/tmp"), "site", "not approved"),
    "4 port written raw": (_raw("port", PORT + 1), "site", "not approved"),
    "4 strip_prefix written raw": (_raw("strip_prefix", True), "site", "not approved"),
    "4 mode written raw (always for on_demand)": (_raw("mode", "always"), "site", "not approved"),
    "4 an approval copied to another name (kills a digest without the name)": (_copied, "other", "not approved"),
    "4 app-power.json unreadable (kills failing open)": (_unreadable, "site", "not approved"),
    "5 held after a stop (kills dropping the held check)": (_held, "site", "held"),
    "7 the plan blocked (kills dropping permitido)": (_blocked, "site", "blocked"),
    "6 its port busy (kills dropping the port check)": (_busy, "site", "port busy"),
    "6 no port at all, its approval matching (kills launching with no port)": (_no_port, "site", "no port"),
    "the panel closing (kills dropping the closing check)": (_closing, "site", "closing"),
}


@pytest.mark.parametrize("change, name, reason", list(GUARDS.values()), ids=list(GUARDS))
def test_each_guard_refuses_on_its_own(world, change, name, reason):
    _app(world, "site", "on_demand")
    change(world)
    assert _start(world, name) == reason
    assert world.launched == []
    # the keeper's paths refuse the same way
    world.keeper.boot()
    world.keeper.tick()
    assert world.keeper.wake(name, visitor=False) is False
    assert world.launched == []


def test_a_running_app_is_not_started_twice(world):
    _app(world, "site", "on_demand")
    assert _start(world, "site") == "started"
    assert _start(world, "site") == "running"
    assert len(world.launched) == 1


def test_a_mode_nobody_approved_is_manual(world):
    _app(world, "always-raw", None)
    _write_raw(world, "always-raw", {**_manifest(world, "always-raw"), "mode": "always"})
    assert world.g.current_state("always-raw")["mode"] == "always"
    world.keeper.boot()
    world.keeper.tick()
    assert world.launched == []
    assert world.keeper.state("always-raw") is None


# ── always: at launch, and after a crash on a bounded backoff ──────────────


def test_boot_starts_only_approved_always_apps(world):
    _app(world, "on", "always")
    _app(world, "lazy", "on_demand", port=PORT + 1)
    _app(world, "plain", None, port=PORT + 2)
    world.keeper.boot()
    assert [p.kwargs["env"]["PORT"] for p in world.launched] == [str(PORT)]


def _crash(world):
    world.launched[-1].exit(1)


def test_a_crash_restarts_after_the_backoff(world):
    _app(world, "on", "always")
    world.keeper.boot()
    t0 = world.clock.t
    for crashes, delay in ((1, 2.0), (2, 4.0), (3, 8.0), (4, 16.0), (5, 32.0)):
        _crash(world)
        world.keeper.tick(t0)  # the crash is noticed at t0
        world.keeper.tick(t0 + delay - 0.001)
        assert len(world.launched) == crashes, f"crash {crashes}: not yet at due - ε"
        world.keeper.tick(t0 + delay)
        assert len(world.launched) == crashes + 1, f"crash {crashes}: at due"
        t0 += delay + 1


def test_the_backoff_is_capped_at_300_seconds(world):
    keeper = world.keeper
    assert [keeper.delay(n) for n in (1, 2, 8, 9, 10, 30)] == [2.0, 4.0, 256.0, 300.0, 300.0, 300.0]


def test_the_sixth_crash_in_a_row_gives_up(world):
    _app(world, "on", "always")
    world.keeper.boot()
    t = world.clock.t
    for _ in range(5):
        _crash(world)
        world.keeper.tick(t)
        t += 400
        world.keeper.tick(t)
    assert len(world.launched) == 6
    _crash(world)
    world.keeper.tick(t)
    world.keeper.tick(t + 10_000)
    assert len(world.launched) == 6
    world.clock.t = t + 10_000
    assert world.keeper.state("on") == "failed"
    assert any("gave up" in m for m in world.logs)


def test_120_seconds_up_resets_the_count(world):
    _app(world, "on", "always")
    world.keeper.boot()
    t = world.clock.t
    for _ in range(5):
        _crash(world)
        world.keeper.tick(t)
        t += 400
        world.keeper.tick(t)
    # up for 120 s: the count starts again, so a sixth crash restarts after 2 s
    world.keeper.tick(t + 120)
    _crash(world)
    world.keeper.tick(t + 121)
    world.keeper.tick(t + 123)
    assert len(world.launched) == 7


def test_119_seconds_up_keeps_the_count(world):
    _app(world, "on", "always")
    world.keeper.boot()
    t = world.clock.t
    for _ in range(5):
        _crash(world)
        world.keeper.tick(t)
        t += 400
        world.keeper.tick(t)
    world.keeper.tick(t + 119)
    _crash(world)
    world.keeper.tick(t + 120)
    world.keeper.tick(t + 10_000)
    assert len(world.launched) == 6


def test_a_busy_port_counts_as_a_crash(world):
    _app(world, "on", "always")
    world.busy.add(PORT)
    world.keeper.boot()
    assert world.launched == []
    t = world.clock.t
    world.busy.discard(PORT)
    world.keeper.tick(t + 1.999)
    assert world.launched == []
    world.keeper.tick(t + 2)
    assert len(world.launched) == 1


def test_an_owner_stop_is_never_restarted(world):
    _app(world, "on", "always")
    world.keeper.boot()
    world.g.stop("on")
    world.keeper.tick(world.clock.t + 10_000)
    assert len(world.launched) == 1
    world.clock.t += 10_000
    assert world.keeper.state("on") == "held"


def test_an_owner_wake_of_a_failed_always_app_starts_it(world):
    _app(world, "on", "always")
    world.keeper.boot()
    t = world.clock.t
    for _ in range(6):
        _crash(world)
        world.keeper.tick(t)
        t += 400
        world.keeper.tick(t)
    world.clock.t = t
    assert world.keeper.state("on") == "failed"
    assert world.keeper.wake("on", visitor=True) is False
    assert world.keeper.wake("on", visitor=False) is True
    assert len(world.launched) == 7
    assert world.keeper.state("on") == "starting"


# ── on_demand: on open, and stopped when idle ──────────────────────────────


def test_an_open_starts_it_once(world):
    _app(world, "lazy", "on_demand")
    assert world.keeper.wake("lazy", visitor=False) is True
    assert world.keeper.wake("lazy", visitor=False) is True
    assert len(world.launched) == 1
    assert world.keeper.state("lazy") == "starting"
    world.busy.add(PORT)
    assert world.keeper.state("lazy") is None


def test_starting_lasts_at_most_120_seconds(world):
    _app(world, "lazy", "on_demand")
    t = world.clock.t
    world.keeper.wake("lazy", visitor=False)
    world.clock.t = t + 119.999
    assert world.keeper.state("lazy") == "starting"
    world.clock.t = t + 120
    assert world.keeper.state("lazy") is None


def test_idle_for_899_seconds_keeps_it_900_stops_it(world):
    _app(world, "lazy", "on_demand")
    world.keeper.wake("lazy", visitor=False)
    t = world.clock.t
    world.keeper.tick(t + 899.999)
    assert world.killed == []
    world.keeper.tick(t + 900)
    assert world.killed == world.launched
    # an idle stop is no owner stop: the next open starts it again
    assert world.keeper.state("lazy") is None
    world.clock.t = t + 901
    assert world.keeper.wake("lazy", visitor=False) is True
    assert len(world.launched) == 2


def test_an_open_connection_blocks_the_idle_stop(world):
    _app(world, "lazy", "on_demand")
    world.keeper.wake("lazy", visitor=False)
    world.keeper.activity("lazy", 1)
    t = world.clock.t
    world.keeper.tick(t + 5000)
    assert world.killed == []
    world.clock.t = t + 5000
    world.keeper.activity("lazy", -1)
    world.keeper.tick(t + 5000 + 899)
    assert world.killed == []
    world.keeper.tick(t + 5000 + 900)
    assert len(world.killed) == 1


def test_an_always_app_never_idles(world):
    _app(world, "on", "always")
    world.keeper.boot()
    world.keeper.tick(world.clock.t + 100_000)
    assert world.killed == []


# ── visitors: public on_demand only, bounded ───────────────────────────────


def test_a_visitor_wakes_an_on_demand_app(world):
    _app(world, "lazy", "on_demand")
    assert world.keeper.wake("lazy", visitor=True) is True
    assert len(world.launched) == 1


def test_a_visitor_never_wakes_an_always_app(world):
    _app(world, "on", "always")
    assert world.keeper.wake("on", visitor=True) is False
    assert world.launched == []


def test_a_visitor_cooldown_of_60_seconds(world):
    _app(world, "lazy", "on_demand")
    world.busy.add(PORT)  # its first start fails: the cooldown counts it
    assert world.keeper.wake("lazy", visitor=True) is False
    world.busy.discard(PORT)
    t = world.clock.t
    world.clock.t = t + 59.999
    assert world.keeper.wake("lazy", visitor=True) is False
    assert world.launched == []
    world.clock.t = t + 60
    assert world.keeper.wake("lazy", visitor=True) is True
    assert len(world.launched) == 1


def test_at_most_two_visitor_started_apps_run(world):
    for n in range(3):
        _app(world, f"lazy{n}", "on_demand", port=PORT + n)
    assert world.keeper.wake("lazy0", visitor=True) is True
    assert world.keeper.wake("lazy1", visitor=True) is True
    assert world.keeper.wake("lazy2", visitor=True) is False
    assert len(world.launched) == 2
    # one exits: a slot is free again
    world.launched[0].exit(0)
    assert world.keeper.wake("lazy2", visitor=True) is True
    assert len(world.launched) == 3


def test_the_owner_is_not_capped(world):
    for n in range(3):
        _app(world, f"lazy{n}", "on_demand", port=PORT + n)
    for n in range(3):
        assert world.keeper.wake(f"lazy{n}", visitor=False) is True
    assert len(world.launched) == 3


def test_the_run_loop_ticks_until_stopped(world):
    _app(world, "on", "always")
    ticks = []

    class Event:
        def __init__(self):
            self.n = 0

        def wait(self, timeout):
            ticks.append(timeout)
            self.n += 1
            return self.n > 2

    world.keeper.run(Event())
    assert ticks == [power.TICK] * 3
    assert len(world.launched) == 1


def test_an_approval_is_a_digest(world):
    with pytest.raises(ValueError):
        world.approvals.approve("a", "not-a-digest")
    assert world.approvals.load() == {}


def test_setting_a_mode_lets_go_of_a_hold(world):
    _app(world, "site", "on_demand")
    world.g.stop("site")
    assert world.keeper.wake("site", visitor=False) is False
    world.approvals.approve("site", world.g.set_mode("site", "on_demand"))
    assert world.g.held("site") is False
    assert world.keeper.wake("site", visitor=False) is True


def test_manual_keeps_a_hold(world):
    _app(world, "site", "on_demand")
    world.g.stop("site")
    world.g.set_mode("site", None)
    assert world.g.held("site") is True


def test_a_start_by_hand_lets_go_of_a_hold(world):
    _app(world, "site", "on_demand")
    world.g.wait = 0
    world.g.stop("site")
    world.g.start("site")
    assert world.g.held("site") is False


def test_a_failed_app_started_by_hand_is_failed_no_more(world):
    _app(world, "on", "always")
    world.g.wait = 0
    world.keeper.boot()
    t = world.clock.t
    for _ in range(6):
        _crash(world)
        world.keeper.tick(t)
        t += 400
        world.keeper.tick(t)
    world.clock.t = t
    assert world.keeper.state("on") == "failed"
    world.g.start("on")
    world.keeper.tick(t)
    assert world.keeper.state("on") is None
    # it may restart again after a crash
    _crash(world)
    world.keeper.tick(t + 1)
    world.keeper.tick(t + 3)
    assert len(world.launched) == 8


def test_an_owner_mode_set_forgives_a_failed_app(world):
    _app(world, "on", "always")
    world.keeper.boot()
    t = world.clock.t
    for _ in range(6):
        _crash(world)
        world.keeper.tick(t)
        t += 400
        world.keeper.tick(t)
    world.keeper.forgive("on")
    world.keeper.tick(t + 1)
    assert len(world.launched) == 7


def test_a_tick_that_fails_is_logged_and_the_loop_goes_on(world):
    class Event:
        def __init__(self):
            self.n = 0

        def wait(self, timeout):
            self.n += 1
            return self.n > 2

    def broken():
        raise OSError("disk gone")

    world.keeper.tick = broken
    world.keeper.run(Event())
    assert world.logs.count("the power keeper's tick failed: disk gone") == 2


# ── the bridge never waits on the keeper's work (S-036 review 1) ───────────
# `activity` runs on the proxy's event loop (proxy_apps._forward, before and
# after every forward): it must never wait while the keeper's work blocks.
# Each blocker gates one slow call the keeper's work makes (a process kill,
# a port probe, a Popen, a scan of every manifest, a port probe for
# `state`) on an Event; each waiter must end while that gate is shut.


def _gated(monkeypatch, target, attr):
    """`target.attr` that says it was entered, then waits for its gate."""
    entered, gate = threading.Event(), threading.Event()
    real = getattr(target, attr)

    def slow(*args, **kwargs):
        entered.set()
        gate.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(target, attr, slow)
    return entered, gate


def _idle_stop_kill(world, monkeypatch):
    _app(world, "lazy", "on_demand")
    assert world.keeper.wake("lazy", visitor=False) is True
    world.clock.t += power.IDLE_STOP
    return (*_gated(monkeypatch, apps, "_kill"), world.keeper.tick)


# The keeper's three starters, each over the app its start reaches.
STARTERS = {
    "boot": ("always", lambda world: world.keeper.boot),
    "tick": ("always", lambda world: world.keeper.tick),
    "wake": ("on_demand", lambda world: lambda: world.keeper.wake("lazy", visitor=False)),
}


def _starter(how, target, attr):
    mode, work = STARTERS[how]

    def blocker(world, monkeypatch):
        _app(world, "lazy", mode)
        return (*_gated(monkeypatch, target(world), attr), work(world))
    return blocker


def _state_listening(world, monkeypatch):
    _app(world, "lazy", "on_demand")
    assert world.keeper.wake("lazy", visitor=False) is True
    return (*_gated(monkeypatch, world.g, "listening"), lambda: world.keeper.state("lazy"))


BLOCKERS = {
    "tick -> gestor.idle_stop -> _kill": _idle_stop_kill,
    **{f"{how} -> auto_start -> is_listening": _starter(how, lambda world: apps, "is_listening") for how in STARTERS},
    **{f"{how} -> auto_start -> Popen": _starter(how, lambda world: apps.subprocess, "Popen") for how in STARTERS},
    **{f"{how} -> gestor.modes": _starter(how, lambda world: world.g, "modes") for how in ("boot", "tick")},
    "state -> gestor.listening": _state_listening,
}


@pytest.mark.parametrize("delta", [1, -1], ids=["proxy_apps._forward activity(+1)",
                                               "proxy_apps._forward activity(-1) in its finally"])
@pytest.mark.parametrize("blocker", list(BLOCKERS.values()), ids=list(BLOCKERS))
def test_the_bridge_never_waits_on_the_keepers_work(world, monkeypatch, blocker, delta):
    """Kills `activity` taking the keeper's work lock, and `state` (or any
    work) calling the AppManager under the lock `activity` takes."""
    entered, gate, work = blocker(world, monkeypatch)
    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    try:
        assert entered.wait(5), "the work never reached its blocker"
        waiter = threading.Thread(target=world.keeper.activity, args=("lazy", delta), daemon=True)
        waiter.start()
        waiter.join(timeout=2)
        assert not waiter.is_alive(), "activity waited on the keeper's work"
    finally:
        gate.set()
        worker.join(timeout=10)
    assert not worker.is_alive()


# ── one app's error never starves the others (S-036 review 1) ──────────────
# Past a launch (Keeper._launch logs that one), an app's look can still
# raise: a kill the system refuses at an idle stop, or a diary write that
# fails once. boot and tick look at each app on its own: the next app is
# still looked at, and the error is said.


def _boot_diary_fails_once(world, monkeypatch):
    _app(world, "a-broken", "always")
    _app(world, "b-fine", "always", port=PORT + 1)
    failed = []

    def log(message):
        if message.startswith("a-broken started") and not failed:
            failed.append(message)
            raise OSError(28, "No space left on device")
        world.logs.append(message)

    world.keeper.log = log
    world.keeper.boot()
    return [p.kwargs["env"]["PORT"] for p in world.launched], [str(PORT), str(PORT + 1)]


def _tick_kill_refused(world, monkeypatch):
    _app(world, "a-broken", "on_demand")
    _app(world, "b-fine", "on_demand", port=PORT + 1)
    assert world.keeper.wake("a-broken", visitor=False) and world.keeper.wake("b-fine", visitor=False)
    broken = world.launched[0]

    def fake_kill(process, grace=5.0):
        if process is broken:
            raise PermissionError(1, "Operation not permitted")
        world.killed.append(process)

    monkeypatch.setattr(apps, "_kill", fake_kill)
    world.clock.t += power.IDLE_STOP
    world.keeper.tick()
    return world.killed, [world.launched[1]]


@pytest.mark.parametrize("row", [_boot_diary_fails_once, _tick_kill_refused],
                         ids=["boot: a diary write that fails once (kills boot with no per-app guard)",
                              "tick: an idle stop whose kill is refused (kills tick with no per-app guard)"])
def test_one_apps_error_never_starves_the_others(world, monkeypatch, row):
    seen, expected = row(world, monkeypatch)
    assert seen == expected
    assert any(line.startswith("a-broken: the power keeper could not look at it: ") for line in world.logs), world.logs
