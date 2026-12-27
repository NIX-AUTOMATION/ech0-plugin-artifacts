"""The plugin's own routes for the live apps (power modes, wake, the LAN switch, each app's address)."""

import json
import os
import sys
import threading
import types

import pytest

from backend.adapters.runner import runs as apps
from artifacts_tests.panel_port import cuerpo_json, dos_cuentas, panel, pedir, post_json  # noqa: F401

PY = sys.executable
SERVIDOR = f'"{PY}" -m http.server $PORT --bind 127.0.0.1'
control = None  # each test's engine under 0.35.0's names (panel_port.control_for)


@pytest.fixture(autouse=True)
def _control_is_the_engine(request, monkeypatch, tmp_path):
    from artifacts_tests.panel_port import control_for

    control_for(request, monkeypatch, tmp_path, sys.modules[__name__])


@pytest.fixture
def gestor(tmp_path, monkeypatch):
    g = apps.AppManager(tmp_path / "home", wait=10, vetted=lambda: True)
    monkeypatch.setattr(control, "APPS", g)
    yield g
    g.stop_all()


# ── S-021-c: each artifact's own address, and the LAN switch ───────────────


@pytest.fixture
def store(tmp_path, monkeypatch):
    from backend.adapters.git import store as artifact_store
    root = tmp_path / "artifacts"
    artifact_store.create(root, "demo", "Demo")
    monkeypatch.setattr(control, "ARTEFACTOS", root)
    monkeypatch.setattr(control.lan_names, "lan_zone", lambda hostname=None: "mac.local")
    return root


def _lan(on):
    control.LAN_PATH.write_text('{"on": %s}' % ("true" if on else "false"))


@pytest.mark.parametrize("lan, lan_address", [(False, None), (True, "http://demo.mac.local:8767/")])
def test_an_app_that_is_a_folder_artifact_has_its_address(dos_cuentas, gestor, store, lan, lan_address):  # noqa: F811
    _lan(lan)
    gestor.start("demo", SERVIDOR, str(store / "demo"))
    gestor.start("loose", SERVIDOR, str(store))
    apps_ = {a["name"]: a for a in cuerpo_json(pedir(dos_cuentas["puerto"], "GET", "/apps"))}
    assert apps_["demo"]["address"] == "http://demo.localhost:8767/"
    assert apps_["demo"]["lan_address"] == lan_address
    # An app that is no folder artifact has no address of its own.
    assert apps_["loose"]["address"] is None and apps_["loose"]["lan_address"] is None


def test_a_reserved_folder_has_no_address(store):
    import json as json_
    (store / "demo").rename(store / "docs")
    (store / "docs" / "artifact.json").write_text(json_.dumps({"name": "docs", "title": "Docs"}))
    _lan(True)
    assert control._address("docs") is None and control._lan_address("docs") is None
    assert control._address("demo") is None


def test_the_artifacts_list_gives_folders_their_address(dos_cuentas, store):  # noqa: F811
    (store / "loose.html").write_text("<p>x</p>")
    _lan(True)
    rows = {a["name"]: a for a in cuerpo_json(pedir(dos_cuentas["puerto"], "GET", "/artifacts"))}
    assert rows["demo"]["address"] == "http://demo.localhost:8767/"
    assert rows["demo"]["lan_address"] == "http://demo.mac.local:8767/"
    assert "address" not in rows["loose.html"] and "lan_address" not in rows["loose.html"]


def test_the_lan_switch(dos_cuentas, store, monkeypatch):  # noqa: F811
    puerto = dos_cuentas["puerto"]
    applied = []
    monkeypatch.setattr(control, "_apply_lan", applied.append)
    assert cuerpo_json(pedir(puerto, "GET", "/lan")) == {
        "on": False, "zone": "mac.local", "names": False, "example": "http://<artifact>.mac.local:8767/"}
    assert cuerpo_json(post_json(puerto, "/lan/toggle", {"on": True}))["on"] is True
    assert control.LAN_PATH.read_bytes() == b'{"on": true}\n'
    assert post_json(puerto, "/lan/toggle", {"on": "yes"}).status == 400
    assert cuerpo_json(post_json(puerto, "/lan/toggle", {"on": False}))["on"] is False
    assert applied == [True, False]


def test_the_lan_state_without_a_lan_name(dos_cuentas, monkeypatch):  # noqa: F811
    monkeypatch.setattr(control.lan_names, "lan_zone", lambda hostname=None: None)
    assert cuerpo_json(pedir(dos_cuentas["puerto"], "GET", "/lan")) == {"on": False, "zone": None, "names": False, "example": None}


class FakeProxy:
    def __init__(self, wide_ok=True):
        self.lan = False
        self.wide_ok = wide_ok
        self.calls = []

    def set_lan(self, on):
        self.calls.append(on)
        self.lan = on and self.wide_ok


class FakeResponder:
    made = []

    def __init__(self, zone, fail=False, log=None):
        self.zone, self.fail, self.running, self.log = zone, fail, False, log
        FakeResponder.made.append(self)

    def start(self):
        if self.fail:
            raise OSError("port 5353 refused")
        self.running = True

    def stop(self):
        self.running = False

    @property
    def serving(self):
        return self.running


@pytest.fixture
def lan_parts(monkeypatch):
    FakeResponder.made = []
    monkeypatch.setattr(control.lan_names, "Responder", FakeResponder)
    monkeypatch.setattr(control.lan_names, "lan_zone", lambda hostname=None: "mac.local")
    return FakeResponder.made


def test_apply_lan_opens_the_bridge_and_the_names(monkeypatch, lan_parts):
    proxy = FakeProxy()
    monkeypatch.setattr(control, "PROXY", proxy)
    control._apply_lan(True)
    assert proxy.calls == [True] and control.RESPONDER is lan_parts[0] and lan_parts[0].running
    assert lan_parts[0].zone == "mac.local"
    control._apply_lan(False)
    assert proxy.calls == [True, False] and control.RESPONDER is None and not lan_parts[0].running
    assert len(lan_parts) == 1


def test_a_failed_wide_bind_starts_no_names(monkeypatch, lan_parts):
    monkeypatch.setattr(control, "PROXY", FakeProxy(wide_ok=False))
    control._apply_lan(True)
    assert control.RESPONDER is None and lan_parts == []
    assert control._lan_state()["on"] is False


def test_names_that_cannot_start_are_logged(monkeypatch, lan_parts):
    monkeypatch.setattr(control.lan_names, "Responder", lambda zone, log=None: FakeResponder(zone, fail=True, log=log))
    control._apply_lan(True)
    assert control.RESPONDER is None
    assert "the LAN names could not start: port 5353 refused" in control.diario.path.read_text()


def test_no_lan_name_no_responder(monkeypatch, lan_parts):
    monkeypatch.setattr(control.lan_names, "lan_zone", lambda hostname=None: None)
    control._apply_lan(True)
    assert control.RESPONDER is None and lan_parts == []


def test_the_lan_switch_that_cannot_be_saved(dos_cuentas, store, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(control, "LAN_PATH", tmp_path / "missing-folder" / "lan.json")
    monkeypatch.setattr(control, "_apply_lan", lambda on: pytest.fail("nothing is applied"))
    r = post_json(dos_cuentas["puerto"], "/lan/toggle", {"on": True})
    assert r.status == 500 and cuerpo_json(r)["error"].startswith("no pude guardarlo: ")


def test_no_lan_address_without_a_lan_name(store, monkeypatch):
    _lan(True)
    monkeypatch.setattr(control.lan_names, "lan_zone", lambda hostname=None: None)
    assert control._address("demo") == "http://demo.localhost:8767/"
    assert control._lan_address("demo") is None


def test_the_lan_state_follows_the_bridge_once_it_runs(monkeypatch, store):
    _lan(True)
    proxy = FakeProxy()
    monkeypatch.setattr(control, "PROXY", proxy)
    assert control._lan_state()["on"] is False and control._lan_address("demo") is None
    proxy.lan = True
    assert control._lan_state()["on"] is True and control._lan_address("demo") == "http://demo.mac.local:8767/"


# ── S-024-g: an app with no folder artifact has its flat web address ────────


HANDOFF = "https://ana.nix-ai.com/ech0/handoff?artifact=demo&path=%2F&form=flat"


@pytest.mark.parametrize("name", ["a--b", "www"])
def test_an_app_name_that_is_no_artifact_name_is_refused(gestor, tmp_path, name):
    """S-033: every app is a folder artifact, so `--` (no artifact name) and a
    reserved label (its flat name is ECH0's page) never register."""
    site = tmp_path / "site"
    site.mkdir()
    with pytest.raises(ValueError):
        gestor.start(name, SERVIDOR, str(site))
    assert gestor.registered(name) is None and not (tmp_path / "home" / "artifacts").exists()


# ── S-036: Settings › Artifacts, the power mode and the owner's wake ────────


class _Fake:
    """A process that never runs: Popen recorded, nothing signalled."""

    def __init__(self, args, **kwargs):
        self.pid, self.returncode = 0, None
        _Fake.made.append(kwargs["cwd"])

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


@pytest.fixture
def power_apps(tmp_path, monkeypatch):
    import secrets as secrets_

    from backend.adapters.git import store as artifact_store
    from backend.features.power_modes import handler as power
    _Fake.made = []
    monkeypatch.setattr(apps.subprocess, "Popen", _Fake)
    monkeypatch.setattr(apps, "_kill", lambda process, grace=5.0: setattr(process, "returncode", -15))
    monkeypatch.setattr(apps, "is_listening", lambda port: False)
    # control's own `forget` (it reads VISIBILITY and APPROVALS when called)
    g = apps.AppManager(tmp_path / "home", wait=0, vetted=lambda: True, forget=control.APPS.forget)
    approvals = power.Approvals(tmp_path / "home" / "app-power.json")
    monkeypatch.setattr(control, "APPS", g)
    monkeypatch.setattr(control, "APPROVALS", approvals)
    monkeypatch.setattr(control, "KEEPER", power.Keeper(lambda: g, lambda: approvals))
    root = g.artifacts_root
    artifact_store.create(root, "demo", "Demo")
    manifest = json.loads((root / "demo" / "artifact.json").read_text())
    artifact_store.write(root, "demo", [{"path": "artifact.json", "content": json.dumps(
        {**manifest, "start": ["sh", "-c", "serve " + secrets_.token_hex(2)], "port": 50511})}], "how it starts",
        allow_run_keys=True)
    return g, approvals


TUNNEL = {"Host": "ana.nix-ai.com", "X-Forwarded-Proto": "https"}


# Who asks from afar, with or without a session, is the door's word (Entrada, nix-tunnel's tests); a visitor the door
# let in is refused by the plugin (test_http_routes.py, tests/golden/test_panel_golden.py).
POWER_GATE = {"loopback with the account": (dict, 200)}


@pytest.mark.parametrize("route, body", [("/apps/demo/mode", {"mode": "on_demand"}), ("/apps/demo/wake", {})],
                         ids=["mode", "wake"])
@pytest.mark.parametrize("reader", list(POWER_GATE.values()), ids=list(POWER_GATE))
def test_only_the_owner_sets_a_mode_or_wakes(dos_cuentas, power_apps, route, body, reader):  # noqa: F811
    g, approvals = power_apps
    if route.endswith("/wake"):
        approvals.approve("demo", g.set_mode("demo", "on_demand"))
    make, status = reader
    r = post_json(dos_cuentas["puerto"], route, body, make())
    data = cuerpo_json(r)
    assert r.status == status, data
    if status != 200:
        assert _Fake.made == [] and (route.endswith("/wake") or "demo" not in approvals.load())
        return
    if route.endswith("/mode"):
        assert data["mode"] == "on_demand" and data["approved"] is True and data["auto"] is True
        assert approvals.load()["demo"] == apps.run_keys_digest("demo", json.loads(
            (g.artifacts_root / "demo" / "artifact.json").read_text()))
    else:
        assert data["woken"] is True and _Fake.made == [str(g.artifacts_root / "demo")]


@pytest.mark.parametrize("body", [{"mode": "sometimes"}, {"mode": None}, {}, {"mode": ["always"]}])
def test_a_bad_mode_is_refused(dos_cuentas, power_apps, body):  # noqa: F811
    g, approvals = power_apps
    r = post_json(dos_cuentas["puerto"], "/apps/demo/mode", body)
    assert r.status == 400 and approvals.load() == {}


def test_manual_drops_the_mode_and_its_approval(dos_cuentas, power_apps):  # noqa: F811
    g, approvals = power_apps
    port = dos_cuentas["puerto"]
    assert cuerpo_json(post_json(port, "/apps/demo/mode", {"mode": "always"}))["mode"] == "always"
    data = cuerpo_json(post_json(port, "/apps/demo/mode", {"mode": "manual"}))
    assert data["mode"] is None and data["approved"] is False and data["auto"] is False
    assert approvals.load() == {}
    assert post_json(port, "/apps/nope/mode", {"mode": "always"}).status == 400


def test_deleting_the_artifact_drops_its_approval(dos_cuentas, power_apps, monkeypatch):  # noqa: F811
    g, approvals = power_apps
    monkeypatch.setattr(control, "ARTEFACTOS", g.artifacts_root)
    port = dos_cuentas["puerto"]
    post_json(port, "/apps/demo/mode", {"mode": "always"})
    assert cuerpo_json(post_json(port, "/artifacts/demo/delete", {}))["ok"]
    assert approvals.load() == {}


def test_the_start_sweep_drops_approvals_of_gone_apps(power_apps):
    g, approvals = power_apps
    approvals.approve("demo", g.set_mode("demo", "always"))
    approvals.approve("gone", "0" * 64)
    control._sweep_power()
    assert list(approvals.load()) == ["demo"]


def test_the_start_sweep_waits_for_vetted_run_keys(power_apps):
    """Before the migration vets the run keys no app is listed: the sweep
    keeps every approval (kills sweeping unvetted)."""
    g, approvals = power_apps
    approvals.approve("demo", g.set_mode("demo", "always"))
    g.vetted = lambda: False
    control._sweep_power()
    assert list(approvals.load()) == ["demo"]


def test_the_owner_wakes_a_private_app(power_apps):
    g, approvals = power_apps
    approvals.approve("demo", g.set_mode("demo", "on_demand"))
    assert control._wake("demo", "owner", "mac") is True


@pytest.mark.parametrize("viewer, tier", [("owner", "lan"), ("owner", None), ("visitor", "mac"), ("visitor", None)],
                         ids=["an owner word from the LAN (kills an owner on any tier)", "an owner of no tier",
                              "a visitor on this Mac", "a visitor of no tier"])
def test_wake_refuses_a_private_app_off_its_tiers(power_apps, viewer, tier):
    g, approvals = power_apps
    approvals.approve("demo", g.set_mode("demo", "on_demand"))
    assert control._wake("demo", viewer, tier) is False
    assert _Fake.made == []


def test_a_held_app_is_no_auto_one(dos_cuentas, power_apps):  # noqa: F811
    """An app the owner stopped reads held, and the canvas does not wake it
    (kills `auto` ignoring held)."""
    g, approvals = power_apps
    port = dos_cuentas["puerto"]
    post_json(port, "/apps/demo/mode", {"mode": "on_demand"})
    post_json(port, "/apps/demo/stop", {})
    row = {a["name"]: a for a in cuerpo_json(pedir(port, "GET", "/apps"))}["demo"]
    assert row["approved"] is True and row["power"] == "held" and row["auto"] is False


# ── S-036 review 1: a launch error never escapes the keeper ────────────────
# Two approved `always` apps, "a-broken" first. One cause makes its launch
# raise inside `AppManager._start_process`; each path must go on: nothing raises, the
# keeper's thread starts, the other app still launches (a cause that breaks
# every launch: it is still tried), the failure counts as one crash (its
# backoff of 2 s holds), the bridge and the panel's wake get "not started",
# and the error is in the diary.


class _LaunchClock:
    t = 1000.0

    def __call__(self):
        return self.t


class _Running:
    pid, returncode = 0, None

    def poll(self):
        return None

    def wait(self, timeout=None):
        return None


def _cwd_moved(world):
    """A relative cwd that is gone: Popen raises FileNotFoundError."""
    world.manifest("a-broken", cwd="moved-away")


def _popen_denied(world):
    """Any other OSError from Popen."""
    world.denied.add("a-broken")


def _logs_dir_blocked(world):
    """`logs_dir` cannot be made: a file stands where its parent goes. Every launch fails."""
    (world.tmp / "a-file").write_text("x")
    world.g.logs_dir = world.tmp / "a-file" / "apps-logs"


def _log_unopenable(world):
    """The app's log cannot be opened: a folder stands at its path."""
    (world.g.logs_dir / "a-broken.log").mkdir(parents=True)


LAUNCH_CAUSES = {
    "a missing cwd (FileNotFoundError from Popen)": (_cwd_moved, "No such file or directory", ["b-fine"]),
    "any other Popen OSError": (_popen_denied, "Permission denied", ["b-fine"]),
    "logs_dir mkdir failing in _start_process": (_logs_dir_blocked, "a-file", []),
    "log open failing in _start_process": (_log_unopenable, "a-broken.log", ["b-fine"]),
}


@pytest.fixture
def launch_world(tmp_path, monkeypatch):
    from backend.adapters.git import store as artifact_store
    from backend.features.power_modes import handler as power
    tries, made, denied, logged = [], [], set(), []

    def popen(args, **kwargs):
        if not os.path.isdir(kwargs["cwd"]):
            raise FileNotFoundError(2, "No such file or directory", kwargs["cwd"])
        if os.path.basename(kwargs["cwd"]) in denied:
            raise PermissionError(13, "Permission denied", kwargs["cwd"])
        return _Running()

    monkeypatch.setattr(apps.subprocess, "Popen", popen)
    monkeypatch.setattr(apps, "_kill", lambda process, grace=5.0: None)
    monkeypatch.setattr(apps, "is_listening", lambda port: False)
    monkeypatch.setattr(control.diario, "append", lambda kind, detail, project=None: logged.append(detail))
    g = apps.AppManager(tmp_path / "home", wait=0, vetted=lambda: True)
    real = g._start_process

    def counted_launch(name, entry):
        tries.append(name)
        real(name, entry)
        made.append(name)

    monkeypatch.setattr(g, "_start_process", counted_launch)
    approvals = power.Approvals(tmp_path / "home" / "app-power.json")
    clock = _LaunchClock()
    keeper = power.Keeper(lambda: g, lambda: approvals, clock=clock, log=lambda m: control.diario.append("apps", m),
                          tick=3600.0)
    stop = threading.Event()
    monkeypatch.setattr(control, "APPS", g)
    monkeypatch.setattr(control, "APPROVALS", approvals)
    monkeypatch.setattr(control, "KEEPER", keeper)
    monkeypatch.setattr(control, "KEEPER_STOP", stop)
    root = g.artifacts_root

    def manifest(name, **extra):
        current = json.loads((root / name / "artifact.json").read_text())
        current = {k: v for k, v in current.items() if k != "mode"}
        artifact_store.write(root, name, [{"path": "artifact.json", "content": json.dumps({**current, **extra})}],
                             "how it starts", allow_run_keys=True)
        approvals.approve(name, g.set_mode(name, "always"))

    for port, name in ((50611, "a-broken"), (50612, "b-fine")):
        artifact_store.create(root, name, name)
        manifest(name, start=["sh", "-c", "serve"], port=port)
    world = types.SimpleNamespace(g=g, keeper=keeper, clock=clock, tries=tries, made=made,
                                                denied=denied, logged=logged, stop=stop, tmp=tmp_path,
                                                manifest=manifest)
    yield world
    stop.set()
    # The keeper's loop, and the plugins' loops _start_keeper started on the same stop (the panel's full-access loader
    # unloads every plugin of the panel's process when it stops): all of them end here, never during the next test.
    for thread in threading.enumerate():
        if thread.name == "ech0-keeper" or thread.name.startswith("ech0-plugins"):
            thread.join(timeout=5)
    g.stop_all()


def _keeper_threads():
    return [t for t in threading.enumerate() if t.name == "ech0-keeper" and t.is_alive()]


def _boot_path(world, request):
    """Keeper.boot from control._start_keeper in main()."""
    control._start_keeper()
    return {"thread": len(_keeper_threads())}


def _tick_path(world, request):
    world.keeper.tick()
    return {}


def _bridge_path(world, request):
    """Keeper.wake from the bridge (control._wake, what proxy_apps' _off_loop calls)."""
    return {"woken": control._wake("a-broken", "owner", "mac")}


def _post_path(world, request):
    """Keeper.wake from POST /apps/<n>/wake."""
    r = post_json(request.getfixturevalue("dos_cuentas")["puerto"], "/apps/a-broken/wake", {})
    return {"status": r.status, "woken": cuerpo_json(r).get("woken")}


LAUNCH_PATHS = {
    "Keeper.boot from control._start_keeper in main()": (_boot_path, {"thread": 1}, True),
    "Keeper.tick": (_tick_path, {}, True),
    "Keeper.wake from the bridge": (_bridge_path, {"woken": False}, False),
    "Keeper.wake from POST /apps/<n>/wake": (_post_path, {"status": 200, "woken": False}, False),
}


@pytest.mark.parametrize("cause", list(LAUNCH_CAUSES.values()), ids=list(LAUNCH_CAUSES))
@pytest.mark.parametrize("path", list(LAUNCH_PATHS.values()), ids=list(LAUNCH_PATHS))
def test_a_launch_error_never_escapes_the_keeper(launch_world, request, path, cause):
    """Kills: the try dropped from Keeper._launch; "launch failed" not
    counted as a crash; the per-app guard dropped from boot or tick; the
    try dropped from control._wake."""
    world = launch_world
    run, seen, every_app = path
    change, words, launched = cause
    change(world)
    assert run(world, request) == seen
    assert any("a-broken" in line and words in line for line in world.logged), world.logged
    if not every_app:
        assert world.tries == ["a-broken"] and world.made == []
        return
    # The other app was tried after the broken one, and launched unless the cause breaks every launch.
    assert world.tries == ["a-broken", "b-fine"] and world.made == launched
    # One crash each: nothing is tried again before its backoff of 2 s, and it is at 2 s.
    failed = [n for n in ("a-broken", "b-fine") if n not in launched]
    world.clock.t += 1.999
    world.keeper.tick()
    assert world.tries == ["a-broken", "b-fine"]
    world.clock.t += 0.001
    world.keeper.tick()
    assert world.tries == ["a-broken", "b-fine", *failed]


def test_a_boot_that_breaks_never_stops_the_panels_start(launch_world, monkeypatch):
    """A boot that raises before any app (every manifest unreadable): the
    panel's start goes on, the keeper's thread starts, and the diary says
    why (kills the try dropped from control._start_keeper)."""
    def unreadable(approved):
        raise PermissionError(13, "Permission denied", "artifacts")

    monkeypatch.setattr(launch_world.g, "modes", unreadable)
    control._start_keeper()
    assert len(_keeper_threads()) == 1
    assert any("Permission denied" in line for line in launch_world.logged), launch_world.logged


def _wake_port_busy(g, monkeypatch):
    monkeypatch.setattr(apps, "is_listening", lambda port: True)


def _wake_plan_blocked(g, monkeypatch):
    monkeypatch.setattr(control.KEEPER, "allowed", lambda: False)


def _wake_closing(g, monkeypatch):
    g.stop_all()


def _wake_no_port(g, monkeypatch):
    path = g.artifacts_root / "demo" / "artifact.json"
    manifest = {k: v for k, v in json.loads(path.read_text()).items() if k != "port"}
    path.write_text(json.dumps(manifest))
    control.APPROVALS.approve("demo", apps.run_keys_digest("demo", manifest))


def _wake_launch_raises(g, monkeypatch):
    def popen(args, **kwargs):
        raise OSError(8, "Exec format error")

    monkeypatch.setattr(apps.subprocess, "Popen", popen)


@pytest.mark.parametrize("change", [_wake_port_busy, _wake_plan_blocked, _wake_closing, _wake_no_port,
                                    _wake_launch_raises],
                         ids=["the port is busy", "the plan is blocked", "the panel is closing", "no port",
                              "a launch OSError"])
def test_wake_answers_woken_false_when_nothing_starts(dos_cuentas, power_apps, monkeypatch, change):  # noqa: F811
    """What the canvas reads (S-036 review 1): a wake that started nothing
    answers 200 with `woken: false`, never an error, and nothing runs."""
    g, approvals = power_apps
    approvals.approve("demo", g.set_mode("demo", "on_demand"))
    change(g, monkeypatch)
    r = post_json(dos_cuentas["puerto"], "/apps/demo/wake", {})
    data = cuerpo_json(r)
    assert (r.status, data.get("woken"), data.get("running")) == (200, False, False), data
    assert _Fake.made == []


