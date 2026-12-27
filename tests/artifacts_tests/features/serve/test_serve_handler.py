"""serve: what the handler asks of the manager and says in the journal, with the manager handed in as a fake (the routes and the
tool run it over the real server in test_apps_panel.py and test_servir.py)."""

import pytest

from backend.domain.model import RunStatus
from backend.features.serve import handler


def row(name="dash", **changes):
    base = {"name": name, "path": f"/apps/{name}/", "command": "node p.js", "cwd": "/x", "port": 51001, "strip_prefix": False,
            "mode": None, "running": True, "listening": False}
    return {**base, **changes}


class Apps:
    """The manager's four calls the use cases make, recorded."""

    def __init__(self, error=None):
        self.calls, self.error = [], error

    def _answer(self, what, *args):
        self.calls.append((what, *args))
        if self.error:
            raise self.error
        return row(args[0])

    def start(self, *args):
        return self._answer("start", *args)

    def stop(self, name):
        return self._answer("stop", name)

    def restart(self, name):
        return self._answer("restart", name)

    def remove(self, name):
        self.calls.append(("remove", name))
        if self.error:
            raise self.error

    def list_apps(self):
        return [row("b"), row("a")]

    def logs(self, name, lines):
        self.calls.append(("logs", name, lines))
        return "line\n"


class Approvals:
    def __init__(self):
        self.dropped = []

    def drop(self, names):
        self.dropped.append(names)


def run(use_case, *args, **kw):
    journal = []
    result = use_case(*args, journal=lambda kind, text: journal.append((kind, text)), **kw)
    return result, journal


def test_start_passes_the_body_to_the_manager_and_says_what_started():
    apps = Apps()
    status, journal = run(handler.start, apps, "dash", {"command": "node a.js", "cwd": "/w", "port": 3000, "strip_prefix": True})
    assert apps.calls == [("start", "dash", "node a.js", "/w", 3000, True)]
    assert isinstance(status, RunStatus) and status.name == "dash" and status.running
    assert journal == [("apps", "dash arrancada: node p.js")]


def test_start_without_a_command_asks_for_the_one_it_had():
    apps = Apps()
    run(handler.start, apps, "dash", {})
    assert apps.calls == [("start", "dash", None, None, None, None)]


@pytest.mark.parametrize("by_panel, line", [(False, "dash parada"), (True, "dash parada desde el panel")])
def test_stop_says_who_did_it(by_panel, line):
    status, journal = run(handler.stop, Apps(), "dash", by_panel=by_panel)
    assert status.name == "dash" and journal == [("apps", line)]


def test_restart_and_the_panels_start_are_a_restart_with_their_own_line():
    apps = Apps()
    _, restarted = run(handler.restart, apps, "dash")
    _, started = run(handler.start_from_panel, apps, "dash")
    assert apps.calls == [("restart", "dash"), ("restart", "dash")]
    assert restarted == [("apps", "dash reiniciada")] and started == [("apps", "dash arrancada desde el panel")]


def test_a_failure_of_the_manager_is_the_callers_and_nothing_is_journaled():
    journal = []
    with pytest.raises(ValueError, match="no app"):
        handler.start(Apps(ValueError("no app")), "dash", {}, lambda kind, text: journal.append(text))
    assert journal == []


def test_panel_action_dispatches_start_stop_remove_and_knows_when_it_does_not_know():
    apps, approvals, said = Apps(), Approvals(), []
    journal = lambda kind, text: said.append(text)  # noqa: E731
    assert handler.panel_action(apps, approvals, "dash", "start", journal).name == "dash"
    assert handler.panel_action(apps, approvals, "dash", "stop", journal).name == "dash"
    assert handler.panel_action(apps, approvals, "dash", "remove", journal) == handler.Removed()
    assert handler.panel_action(apps, approvals, "dash", "dance", journal) == handler.Unknown()
    assert said == ["dash arrancada desde el panel", "dash parada desde el panel", "dash quitada desde el panel"]
    assert approvals.dropped == [["dash"]]


def request(body, apps=None):
    apps = apps or Apps()
    journal = []
    answer = handler.agent_request(apps, Approvals(), body, lambda: [{"name": "x"}], lambda r: {**r, "urls": "stub"},
                                   lambda kind, text: journal.append(text))
    return answer, apps, journal


def test_the_agents_actions_answer_as_the_tools_read_them():
    assert request({"action": "list"})[0] == {"apps": [{"name": "x"}]}
    assert request({"action": "start", "name": "dash", "command": "node q.js"})[0]["app"]["urls"] == "stub"
    assert request({"action": "remove", "name": "dash"})[0] == {"removed": "dash"}
    answer, apps, _ = request({"action": "logs", "name": "dash"})
    assert answer == {"name": "dash", "logs": "line\n"} and apps.calls == [("logs", "dash", 100)]
    assert request({"action": "logs", "name": "dash", "lines": 7})[1].calls == [("logs", "dash", 7)]


def test_the_agent_gets_the_error_as_a_sentence_and_never_a_traceback():
    assert request({"action": "dance"})[0] == {"error": "action tiene que ser start, stop, restart, remove, list o logs"}
    assert request({"action": "stop", "name": "x"}, Apps(ValueError("no such app")))[0] == {"error": "no such app"}
    assert request({"action": "stop", "name": "x"}, Apps(TypeError("bad port")))[0] == {"error": "bad port"}
    assert request({"action": "stop", "name": "x"}, Apps(OSError("disk")))[0] == {"error": "no pude: disk"}


def test_the_folder_to_show_is_only_an_apps():
    seen = []
    assert handler.folder_of("dash", lambda name: seen.append(name) or "/folder") == "/folder"
    assert handler.folder_of("BAD NAME", lambda name: seen.append(name)) is None and seen == ["dash"]
