"""Running a folder artifact: the rules the keeper and the manager apply, and the status row they give back.

The numbers are the ones the owner was promised (a restart after `2 * 2**(n-1)` seconds, at most 300; five restarts in a
row and it is failed; 120 seconds up and the count goes back to zero; fifteen minutes idle and an `on_demand` one is
stopped); a rule that moves breaks a row here."""

import hashlib
import json

import pytest

from backend.domain import model, rules

ALL_KEYS = {"start": ["node", "server.js"], "cwd": "web", "port": 4000, "strip_prefix": True, "mode": "always"}


@pytest.mark.parametrize("crashes, wait", [(1, 2.0), (2, 4.0), (3, 8.0), (4, 16.0), (5, 32.0), (6, 64.0), (7, 128.0), (8, 256.0), (9, 300.0),
                                           (10, 300.0), (40, 300.0)])
def test_the_backoff_doubles_up_to_five_minutes(crashes, wait):
    assert rules.backoff(rules.BACKOFF_BASE, crashes) == wait
    assert rules.backoff(0.5, 1) == 0.5 and rules.backoff(0.5, 3) == 2.0


@pytest.mark.parametrize("crashes, failed", [(0, False), (4, False), (5, False), (6, True), (7, True)])
def test_the_sixth_end_in_a_row_is_a_failure(crashes, failed):
    assert rules.CRASH_LIMIT == 5 and rules.gave_up(crashes) is failed


def test_two_minutes_up_is_stable_and_fifteen_idle_stops_an_on_demand_one():
    assert rules.STABLE_UP == 120.0 and rules.IDLE_STOP == 900.0
    assert not rules.is_stable(119.9, 0.0) and rules.is_stable(120.0, 0.0)
    assert rules.is_idle(0, 900.0, 0.0, rules.IDLE_STOP) and not rules.is_idle(0, 899.9, 0.0, rules.IDLE_STOP)
    assert not rules.is_idle(1, 10_000.0, 0.0, rules.IDLE_STOP)  # an open connection is never idle


def test_a_crashed_artifact_waits_only_once_it_ended_and_the_delay_is_asked_then():
    asked = []
    assert rules.is_waiting(5.0, None, lambda: asked.append(1) or 1.0) is False and asked == []
    assert rules.is_waiting(5.0, 4.0, lambda: asked.append(1) or 2.0) is True and asked == [1]
    assert rules.is_waiting(7.0, 4.0, lambda: 2.0) is False


def test_who_may_wake_it_and_how_often_a_visitor_may():
    assert rules.may_wake("always", False) and rules.may_wake("on_demand", False) and rules.may_wake("on_demand", True)
    assert not rules.may_wake(None, False) and not rules.may_wake("always", True) and not rules.may_wake(None, True)
    assert rules.in_cooldown(59.9, 0.0) and not rules.in_cooldown(60.0, 0.0) and not rules.in_cooldown(1.0, float("-inf"))
    assert not rules.visitors_full(1) and rules.visitors_full(2) and rules.visitors_full(3)
    reads = []
    assert rules.is_starting(lambda: reads.append(1) or 10.0, None) is False and reads == []
    assert rules.is_starting(lambda: 119.0, 0.0) and not rules.is_starting(lambda: 120.0, 0.0)


def test_the_digest_covers_the_name_and_the_run_keys_only():
    blob = json.dumps({"name": "demo", "keys": {k: ALL_KEYS.get(k) for k in rules.POWER_KEYS}}, sort_keys=True, separators=(",", ":"))
    assert rules.run_keys_digest("demo", ALL_KEYS) == hashlib.sha256(blob.encode()).hexdigest()
    assert rules.run_keys_digest("demo", {**ALL_KEYS, "title": "other", "runtime": "node"}) == rules.run_keys_digest("demo", ALL_KEYS)
    for key, other in (("start", ["node", "evil.js"]), ("cwd", "elsewhere"), ("port", 4001), ("strip_prefix", False), ("mode", "on_demand")):
        assert rules.run_keys_digest("demo", {**ALL_KEYS, key: other}) != rules.run_keys_digest("demo", ALL_KEYS)
    assert rules.run_keys_digest("demo", ALL_KEYS) != rules.run_keys_digest("other", ALL_KEYS)


def test_a_mode_starts_only_what_the_owner_approved_as_it_is():
    mine = rules.run_keys_digest("demo", ALL_KEYS)
    assert rules.power_refusal(True, "demo", ALL_KEYS, mine) is None
    assert rules.power_refusal(False, "demo", ALL_KEYS, mine) == "not vetted"
    assert rules.power_refusal(True, "demo", None, mine) == "no app"
    assert rules.power_refusal(True, "demo", {k: v for k, v in ALL_KEYS.items() if k != "start"}, mine) == "no start"
    assert rules.power_refusal(True, "demo", {**ALL_KEYS, "mode": None}, mine) == "no mode"
    assert rules.power_refusal(True, "demo", {**ALL_KEYS, "mode": "manual"}, mine) == "no mode"
    assert rules.power_refusal(True, "demo", ALL_KEYS, None) == "not approved"
    assert rules.power_refusal(True, "demo", ALL_KEYS, 7) == "not approved"
    # the owner approved one command; the keys changed since: nothing starts
    assert rules.power_refusal(True, "demo", {**ALL_KEYS, "start": ["node", "evil.js"]}, mine) == "not approved"
    assert rules.power_refusal(True, "demo", {**ALL_KEYS, "port": 4001}, mine) == "not approved"
    assert rules.power_refusal(True, "other", ALL_KEYS, mine) == "not approved"
    # the order of the refusals is the order the manager always told them
    assert rules.power_refusal(False, "demo", None, None) == "not vetted"


ROWS = [
    {"name": "a", "path": "/app/a/", "command": "node s.js", "cwd": "/x", "port": 4000, "strip_prefix": False, "mode": None,
     "running": True, "listening": False},
    {"name": "ñ", "path": "/app/ñ/", "command": "", "cwd": "", "port": None, "strip_prefix": True, "mode": "always",
     "running": False, "listening": False, "exit_code": 3},
    {"name": "b", "path": "/app/b/", "command": "x", "cwd": "y", "port": "4001", "strip_prefix": 0, "mode": "weird",
     "running": None, "listening": 1, "exit_code": None},   # nothing is coerced
]


@pytest.mark.parametrize("row", ROWS, ids=["running", "ended", "raw values"])
def test_a_status_row_comes_back_key_for_key(row):
    back = model.RunStatus.from_row(row).to_row()
    assert list(back) == list(row) and back == row and repr(back) == repr(row)
    assert model.RunStatus.from_row(row).spec.command == row["command"]


def test_the_run_spec_is_the_run_keys_of_a_row():
    spec = model.RunStatus.from_row(ROWS[0]).spec
    assert spec == model.RunSpec("node s.js", "/x", 4000, False, None)


def test_a_child_is_given_only_the_allow_list_then_ech0s_own():
    parent = {"PATH": "/bin", "ANTHROPIC_API_KEY": "k", "HOME": "/h", "LC_CTYPE": "UTF-8", "GITHUB_TOKEN": "t",
              "PORT": "1", "LCX": "no", "path": "lower case is another name"}
    env = rules.child_environment(parent, {"PORT": "4000", "HOST": "127.0.0.1"})
    assert env == {"PATH": "/bin", "HOME": "/h", "LC_CTYPE": "UTF-8", "PORT": "4000", "HOST": "127.0.0.1"}
    assert list(env) == ["PATH", "HOME", "LC_CTYPE", "PORT", "HOST"]
    assert parent["ANTHROPIC_API_KEY"] == "k"  # the parent's own mapping is not touched


def test_the_allow_list_holds_no_secret_by_its_name():
    words = ("KEY", "TOKEN", "SECRET", "PASSWORD", "AUTH", "SOCK", "CREDENTIAL")
    assert not [name for name in rules.CHILD_ENV if any(w in name for w in words)]


def test_the_proxy_and_ca_go_but_a_proxy_with_its_password_stays():
    parent = {"PATH": "/bin", "HTTPS_PROXY": "http://proxy:8080", "no_proxy": "localhost,127.0.0.1",
              "NODE_EXTRA_CA_CERTS": "/etc/ca.pem", "JAVA_HOME": "/jdk", "http_proxy": "http://ana:pw@proxy:8080",
              "ALL_PROXY": "socks5://u:p@proxy:1080"}
    assert rules.child_environment(parent, {}) == {"PATH": "/bin", "HTTPS_PROXY": "http://proxy:8080",
                                                   "no_proxy": "localhost,127.0.0.1",
                                                   "NODE_EXTRA_CA_CERTS": "/etc/ca.pem", "JAVA_HOME": "/jdk"}


def test_the_agent_socket_goes_only_where_it_is_given():
    parent = {"PATH": "/bin", "SSH_AUTH_SOCK": "/tmp/agent.sock", "SSH_AGENT_PID": "42"}
    assert rules.child_environment(parent, {}) == {"PATH": "/bin"}
    assert rules.child_environment(parent, {}, agent_socket=True) == {"PATH": "/bin", "SSH_AUTH_SOCK": "/tmp/agent.sock"}
    assert rules.AGENT_SOCKET not in rules.CHILD_ENV
