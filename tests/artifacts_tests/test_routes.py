"""An artifact's public/private choice from the panel. No tool of the agent
calls these routes: publishing is the user's call. A loose file is folded
into a folder artifact first (S-033)."""

import json
import secrets
import subprocess

import pytest

from ech0_plugin.platform import opener
from artifacts_tests.panel_port import cuerpo_json, dos_cuentas, panel, pedir, post_json  # noqa: F401

from backend.adapters.runner import runs as apps
from backend.adapters.git import store as artifact_store

control = None  # each test's engine under 0.35.0's names (panel_port.control_for)


@pytest.fixture
def carpeta(tmp_path, monkeypatch):
    c = tmp_path / "artifacts"
    c.mkdir()
    (c / "informe.html").write_text("<h1>informe</h1>")
    (c / "otro.html").write_text("<h1>otro</h1>")
    monkeypatch.setattr(control, "ARTEFACTOS", c)
    return c


def por_nombre(lista):
    return {a["name"]: a for a in lista}


# ── S-033: a loose file is folded into a folder artifact, then goes public ──

AWS = "AWS_ACCESS_KEY_ID=" + "AKIA" + "IOSFODNN7EXAMPLE"


@pytest.mark.parametrize(("name", "status"), [
    ("nope.html", 404),
    ("board", 404),
    ("..%2Finforme.html", 404),
    ("tool.json", 400),
])
def test_fold_refuses_with_nothing_written(dos_cuentas, carpeta, tmp_path, monkeypatch, name, status):  # noqa: F811
    artifact_store.create(carpeta, "board", "Board")
    (carpeta / "tool.json").write_text("{}")
    tools = tmp_path / "custom-tools"
    tools.mkdir()
    (tools / "t.json").write_text(json.dumps({"code": "read('tool.json')"}))
    monkeypatch.setattr(control, "RAIZ", tmp_path)
    before = sorted(p.name for p in carpeta.iterdir())
    r = post_json(dos_cuentas["puerto"], f"/artifacts/{name}/fold", {})
    assert r.status == status, cuerpo_json(r)
    assert sorted(p.name for p in carpeta.iterdir()) == before


def test_fold_while_the_migration_runs_is_409(carpeta, tmp_path, monkeypatch):  # noqa: F811
    """The plugin's own fold route (http_routes.py) answers the migration's Busy with a 409, as the panel did."""
    from backend.adapters import migration as artifact_migration
    from backend.http_routes import Routes, Who

    def busy(*args, **kwargs):
        raise artifact_migration.Busy("the artifacts are being migrated: try again in a moment")

    monkeypatch.setattr(artifact_migration, "fold_loose", busy)
    monkeypatch.setattr(artifact_migration, "is_loose_file", lambda folder, name: True)
    peers = type("Peers", (), {"owner_slug": lambda self: None, "publications": lambda self: None})()
    engine = type("Engine", (), {"ARTEFACTOS": carpeta, "RAIZ": tmp_path, "peers": peers})()
    status, _, body = Routes({}, engine, requester=lambda headers: None).fold("informe.html")
    assert status == 409 and json.loads(body)["error"].startswith("the artifacts are being migrated")


@pytest.mark.parametrize("route", ["publish", "unpublish"])
def test_the_old_loose_publish_routes_are_gone(dos_cuentas, carpeta, route):  # noqa: F811
    r = post_json(dos_cuentas["puerto"], f"/artifacts/informe.html/{route}", {"slug": "x"})
    assert r.status == 404


def test_delete_still_deletes_a_loose_file(dos_cuentas, carpeta):  # noqa: F811
    r = post_json(dos_cuentas["puerto"], "/artifacts/otro.html/delete", {})
    assert r.status == 200 and cuerpo_json(r) == {"ok": True}
    assert not (carpeta / "otro.html").exists()
    assert post_json(dos_cuentas["puerto"], "/artifacts/otro.html/delete", {}).status == 404


@pytest.fixture
def folders(carpeta):
    artifact_store.create(carpeta, "board", "Board")
    artifact_store.create(carpeta, "leaky", "Leaky")
    home = carpeta.parent
    (carpeta / "leaky" / "notes.md").write_text(f"{AWS}\nat {home}/x\n")
    return carpeta


HANDOFF = "https://ana.nix-ai.com/ech0/handoff?artifact=board&path=%2F&form=flat"


# S-024-d: one level only. Both web addresses are the flat `<user>--<name>`
# host, and a name whose flat label would not fit one DNS label gets none.


# S-035: the rows that carry `remote_url` (the owner's hand-off of a private
# artifact) answer only the owner: loopback with the account, or the tunnel
# with the owner's live panel session. Anyone else gets 401 with no name.

TUNNEL = {"Host": "ana.nix-ai.com", "X-Forwarded-Proto": "https"}


# ── presenter mode (S-021-i): the owner's switch per artifact ──────────────

OPEN_FIRST = "Open it in a tab first, then present it with ECH0."


@pytest.fixture
def presence(monkeypatch):
    from backend.features.layer import handler as vcp
    fresh = vcp.Presence()
    monkeypatch.setattr(control, "VCP", fresh)
    return fresh


def _open_tab(presence, slug="board", view="a" * 22):
    presence.report(f"{slug}.localhost:8767", "mac", "owner",
                    {"v": 1, "view": view, "url": f"http://{slug}.localhost:8767/", "title": slug, "visible": True,
                     "focused": True}, label=slug)


def test_the_owner_presents_an_open_artifact_and_stops(dos_cuentas, folders, presence):  # noqa: F811
    port = dos_cuentas["puerto"]
    row = por_nombre(cuerpo_json(pedir(port, "GET", "/artifacts")))["board"]
    assert row["presenting"] is False, "off by default"
    _open_tab(presence)
    r = post_json(port, "/artifacts/board/present", {"on": True})
    assert r.status == 200 and cuerpo_json(r) == {"name": "board", "presenting": True}
    assert presence.presenter() == "board"
    rows = por_nombre(cuerpo_json(pedir(port, "GET", "/artifacts")))
    assert rows["board"]["presenting"] is True and rows["leaky"]["presenting"] is False
    assert "presenting" not in rows["informe.html"], "a loose file is never presented"
    r = post_json(port, "/artifacts/board/present", {"on": False})
    assert r.status == 200 and cuerpo_json(r) == {"name": "board", "presenting": False}
    assert presence.presenter() is None
    assert por_nombre(cuerpo_json(pedir(port, "GET", "/artifacts")))["board"]["presenting"] is False


def test_presenting_needs_the_artifact_open_in_a_tab(dos_cuentas, folders, presence):  # noqa: F811
    r = post_json(dos_cuentas["puerto"], "/artifacts/board/present", {"on": True})
    assert r.status == 409 and cuerpo_json(r) == {"error": OPEN_FIRST}
    assert presence.presenter() is None


def test_off_for_another_artifact_changes_nothing(dos_cuentas, folders, presence):  # noqa: F811
    _open_tab(presence)
    assert post_json(dos_cuentas["puerto"], "/artifacts/board/present", {"on": True}).status == 200
    r = post_json(dos_cuentas["puerto"], "/artifacts/leaky/present", {"on": False})
    assert r.status == 200 and cuerpo_json(r) == {"name": "leaky", "presenting": False}
    assert presence.presenter() == "board"


@pytest.mark.parametrize("path, body, status", [
    ("/artifacts/board/present", {"on": "yes"}, 400),
    ("/artifacts/board/present", {}, 400),
    ("/artifacts/board/present", {"on": True, "x": 1}, 400),
    ("/artifacts/nope/present", {"on": True}, 404),
    ("/artifacts/informe.html/present", {"on": True}, 404),
    ("/artifacts/www/present", {"on": True}, 404),
])
def test_present_refuses_a_bad_request(dos_cuentas, folders, presence, path, body, status):  # noqa: F811
    _open_tab(presence)
    _open_tab(presence, "www", "b" * 22)
    assert post_json(dos_cuentas["puerto"], path, body).status == status
    assert presence.presenter() is None


# ── An artifact in the computer's file manager (ECH0 v2: Show in Finder) ────


@pytest.fixture
def shown(monkeypatch):
    calls = []
    monkeypatch.setattr(control, "_mostrar_en_carpeta", calls.append)
    return calls


def test_reveal_shows_a_folder_or_a_file_artifact(dos_cuentas, folders, shown):  # noqa: F811
    port = dos_cuentas["puerto"]
    r = post_json(port, "/artifacts/board/reveal", {})
    assert r.status == 200 and cuerpo_json(r) == {"ok": True}
    r = post_json(port, "/artifacts/informe.html/reveal", {})
    assert r.status == 200
    assert shown == [folders / "board", folders / "informe.html"]


@pytest.mark.parametrize("path", ["/artifacts/nope/reveal", "/artifacts/..%2Fx/reveal", "/apps/nope/reveal"])
def test_reveal_of_nothing_is_404(dos_cuentas, folders, shown, path):  # noqa: F811
    assert post_json(dos_cuentas["puerto"], path, {}).status == 404 and shown == []


@pytest.mark.parametrize("platform, order", [
    ("win32", ["explorer"]),
    ("linux", ["xdg-open"]),
])
def test_reveal_opens_the_file_manager_without_a_shell(tmp_path, monkeypatch, platform, order):
    # Windows and Linux start it and do not wait: `explorer` exits 1 even
    # when it worked. A Mac runs `open` and reads its answer (below).
    started = []
    monkeypatch.delenv("ECH0_NO_DESKTOP")  # the system below is faked: the reveal itself is what is tested
    monkeypatch.setattr(control.sys, "platform", platform)
    monkeypatch.setattr(opener, "command", lambda **kw: ["xdg-open"])  # a Linux desktop (opener.py)
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: started.append((args, kw)))
    (tmp_path / "a.html").write_text("x")
    assert control._mostrar_en_carpeta(tmp_path / "a.html") is None
    args, kw = started[0]
    assert args[:len(order)] == order and "shell" not in kw
    if platform == "linux":
        assert args[-1] == str(tmp_path)
    else:
        assert args[1] == "/select," + str(tmp_path / "a.html")


# S-040: on a Mac, Finder shows the artifact and comes to the front (from a
# background daemon macOS may leave it behind the app's window); a failure
# is logged and returned, never swallowed.


@pytest.fixture
def journal(monkeypatch):
    lines = []
    monkeypatch.setattr(control.diario, "append", lambda kind, text: lines.append((kind, text)))
    return lines


def test_reveal_on_a_mac_selects_it_then_brings_finder_forward(tmp_path, monkeypatch, journal):
    ran = []

    def run(args, **kw):
        ran.append((args, kw))
        return subprocess.CompletedProcess(args, 0, None, b"")

    monkeypatch.delenv("ECH0_NO_DESKTOP")  # the system below is faked: the reveal itself is what is tested
    monkeypatch.setattr(control.sys, "platform", "darwin")
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("no Popen on a Mac"))
    assert control._mostrar_en_carpeta(tmp_path / "a b.html") is None
    assert [args for args, _kw in ran] == [["open", "-R", str(tmp_path / "a b.html")], ["open", "-b", "com.apple.finder"]]
    for _args, kw in ran:
        assert "shell" not in kw and kw["timeout"] == 10 and kw["stderr"] == subprocess.PIPE
        assert kw["stdin"] == subprocess.DEVNULL and kw["stdout"] == subprocess.DEVNULL
    assert journal == []


def _exit_1(args, **kw):
    return subprocess.CompletedProcess(args, 1, None, b"LSOpenURLsWithRole() failed\n")


def _no_open(args, **kw):
    raise FileNotFoundError(2, "No such file or directory", "open")


def _hangs(args, **kw):
    raise subprocess.TimeoutExpired(args, kw.get("timeout"))


def _finder_exit_1(args, **kw):
    code = 1 if args[:2] == ["open", "-b"] else 0
    return subprocess.CompletedProcess(args, code, None, b"")


@pytest.mark.parametrize("platform, run, says", [
    pytest.param("darwin", _exit_1, "LSOpenURLsWithRole() failed", id="mac-open-exits-1"),
    pytest.param("darwin", _finder_exit_1, "exited 1", id="mac-finder-exits-1"),
    pytest.param("darwin", _no_open, "No such file or directory", id="mac-oserror"),
    pytest.param("darwin", _hangs, "timed out", id="mac-timeout"),
    pytest.param("win32", None, "No such file or directory", id="windows-oserror"),
    pytest.param("linux", None, "No such file or directory", id="linux-oserror"),
])
def test_a_failed_reveal_is_logged_and_returned(tmp_path, monkeypatch, journal, platform, run, says):
    monkeypatch.delenv("ECH0_NO_DESKTOP")  # the system below is faked: the reveal itself is what is tested
    monkeypatch.setattr(control.sys, "platform", platform)
    monkeypatch.setattr(opener, "command", lambda **kw: ["xdg-open"])  # a Linux desktop (opener.py)
    monkeypatch.setattr(subprocess, "run", run or (lambda *a, **k: pytest.fail("no run here")))
    monkeypatch.setattr(subprocess, "Popen", _no_open)
    err = control._mostrar_en_carpeta(tmp_path / "a.html")
    assert err is not None and err.startswith("no pude: ") and says in err, err
    assert len(journal) == 1, journal
    kind, text = journal[0]
    assert kind == "panel" and text.startswith("could not show a.html in the file manager: ") and says in text


@pytest.mark.parametrize("path", ["/artifacts/board/reveal", "/apps/board/reveal"])
def test_a_failed_reveal_answers_500_with_why(dos_cuentas, folders, monkeypatch, path):  # noqa: F811
    monkeypatch.setattr(control, "_mostrar_en_carpeta", lambda ruta: "no pude: open exited 1")
    r = post_json(dos_cuentas["puerto"], path, {})
    assert r.status == 500 and cuerpo_json(r) == {"error": "no pude: open exited 1"}


@pytest.mark.parametrize("path", ["/artifacts/board/reveal", "/apps/board/reveal"])
def test_a_reveal_that_worked_answers_ok(dos_cuentas, folders, shown, path):  # noqa: F811
    r = post_json(dos_cuentas["puerto"], path, {})
    assert r.status == 200 and cuerpo_json(r) == {"ok": True} and shown == [folders / "board"]


# ── 2.0.0: the panel is the plugin's own routes over its engine (panel_port.py) ─────────────────────────────────────
@pytest.fixture(autouse=True)
def _control_is_the_engine(request, monkeypatch, tmp_path):
    import sys as _sys
    from artifacts_tests.panel_port import control_for

    control_for(request, monkeypatch, tmp_path, _sys.modules[__name__])


