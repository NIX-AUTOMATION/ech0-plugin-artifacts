"""The keeper's idle stop and tick from the environment (engine.keeper_timings), for the end-to-end scenario
`[power] on demand: an idle app stops by itself` (0.35.0's scripts/e2e_power_modes.py set them in process)."""

from backend import engine


def test_positive_seconds_are_taken_and_anything_else_ignored(monkeypatch):
    monkeypatch.setattr("ech0_plugin.platform.paths.bundled", lambda: False)
    assert engine.keeper_timings({"ECH0_APPS_IDLE_STOP": "3", "ECH0_APPS_TICK": "0.2"}) == {"idle_stop": 3.0,
                                                                                         "tick": 0.2}
    assert engine.keeper_timings({"ECH0_APPS_IDLE_STOP": "0", "ECH0_APPS_TICK": "soon"}) == {}
    assert engine.keeper_timings({"ECH0_APPS_IDLE_STOP": "-1"}) == {}
    assert engine.keeper_timings({}) == {}


def test_a_built_app_keeps_the_defaults(monkeypatch):
    monkeypatch.setattr("ech0_plugin.platform.paths.bundled", lambda: True)
    assert engine.keeper_timings({"ECH0_APPS_IDLE_STOP": "3", "ECH0_APPS_TICK": "0.2"}) == {}


def test_the_engine_builds_its_keeper_with_them(tmp_path, monkeypatch):
    monkeypatch.setenv("ECH0_APPS_IDLE_STOP", "3")
    monkeypatch.setenv("ECH0_APPS_TICK", "0.2")
    from artifacts_tests.panel_port import Peers

    built = engine.Engine(tmp_path, Peers(), lambda kind, text: None)
    try:
        assert (built.KEEPER.idle_stop, built.KEEPER.every) == (3.0, 0.2)
    finally:
        built.close()
