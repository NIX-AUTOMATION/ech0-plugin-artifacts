"""El gestor de apps vivas: arranque, parada, logs y lo que decide el
usuario. Con apps de verdad: `python -m http.server`. How an app starts
lives in its folder artifact's manifest (S-033): there is no apps.json."""

import json
import os
import stat
import sys
import urllib.request

import pytest
from dulwich.repo import Repo

from backend.adapters.runner import runs as apps
from backend.adapters.git import store as artifact_store

PY = sys.executable
SERVIDOR = f'"{PY}" -m http.server $PORT --bind 127.0.0.1'


@pytest.fixture
def gestor(tmp_path):
    g = apps.AppManager(tmp_path / "home", wait=10, vetted=lambda: True)
    yield g
    g.stop_all()


def _carpeta(tmp_path, texto="hola"):
    c = tmp_path / "sitio"
    c.mkdir(exist_ok=True)
    (c / "index.html").write_text(texto)
    return c


def test_arranca_sirve_y_para(gestor, tmp_path):
    carpeta = _carpeta(tmp_path)
    e = gestor.start("demo", SERVIDOR, str(carpeta))
    assert e["running"] and e["listening"] and e["path"] == "/app/demo/"
    with urllib.request.urlopen(f"http://127.0.0.1:{e['port']}/index.html", timeout=5) as r:
        assert r.read() == b"hola"
    assert gestor.target("demo") == (e["port"], False, False)
    parada = gestor.stop("demo")
    assert not parada["running"] and not apps.is_listening(e["port"])
    assert gestor.target("demo") is None
    # El registro sigue: se puede volver a arrancar sin repetir el comando.
    otra = gestor.restart("demo")
    assert otra["running"] and otra["command"] == SERVIDOR


def _manifest(root, name):
    return json.loads((root / name / "artifact.json").read_bytes())


def _messages(folder):
    return [e.commit.message for e in Repo(str(folder)).get_walker()]


def test_start_records_how_it_starts_in_a_pointer(gestor, tmp_path):
    root = tmp_path / "home" / "artifacts"
    carpeta = _carpeta(tmp_path)
    e = gestor.start("demo", SERVIDOR, str(carpeta))
    assert _manifest(root, "demo") == {"name": "demo", "title": "demo", "start": ["sh", "-c", SERVIDOR],
                                       "port": e["port"], "cwd": str(carpeta)}
    assert sorted(os.listdir(root / "demo")) == [".git", "artifact.json"]
    assert _messages(root / "demo") == [b"Record how it starts"]
    # Public or private is not here (visibility.json), nor any keep.
    assert "public" not in e and "keep" not in e
    # The same start again changes nothing: no second commit.
    gestor.start("demo", SERVIDOR, str(carpeta), port=e["port"])
    assert _messages(root / "demo") == [b"Record how it starts"]
    # the app's own folder is never written
    assert sorted(os.listdir(carpeta)) == ["index.html"]


def test_strip_prefix_is_written_only_when_true(gestor, tmp_path):
    root = tmp_path / "home" / "artifacts"
    gestor.start("demo", SERVIDOR, str(_carpeta(tmp_path)), strip_prefix=True)
    assert _manifest(root, "demo")["strip_prefix"] is True
    gestor.start("demo", None, None, strip_prefix=False)
    assert "strip_prefix" not in _manifest(root, "demo")


def test_a_cwd_inside_the_folder_is_relative(tmp_path):
    root = tmp_path / "store"
    artifact_store.create(root, "site", "Site")
    (root / "site" / "public").mkdir()
    (root / "site" / "public" / "index.html").write_text("hola")
    g = apps.AppManager(tmp_path / "home", wait=10, artifacts_root=root, vetted=lambda: True)
    try:
        e = g.start("site", SERVIDOR, str(root / "site" / "public"))
        assert _manifest(root, "site")["cwd"] == "public"
        assert e["cwd"] == str(root / "site" / "public") and e["listening"]
        with urllib.request.urlopen(f"http://127.0.0.1:{e['port']}/index.html", timeout=5) as r:
            assert r.read() == b"hola"
        g.start("site", SERVIDOR, str(root / "site"))
        assert "cwd" not in _manifest(root, "site")
    finally:
        g.stop_all()


@pytest.mark.parametrize(("manifest", "registered"), [
    ({"start": ["node", "x"]}, True),
    ({}, False),
    ({"start": ["node", "x"], "keep": True}, False),
    ({"start": ["node", "x"], "port": 80}, False),
])
def test_only_a_valid_manifest_with_a_start_is_an_app(tmp_path, manifest, registered):
    root = tmp_path / "store"
    artifact_store.create(root, "site", "Site")
    (root / "site" / "artifact.json").write_text(json.dumps({"name": "site", "title": "Site", **manifest}))
    g = apps.AppManager(tmp_path / "home", wait=1, artifacts_root=root, vetted=lambda: True)
    assert (g.registered("site") is not None) is registered
    assert sorted(g._read()) == (["site"] if registered else [])


def test_a_name_longer_than_an_app_name_is_no_app(tmp_path):
    root = tmp_path / "store"
    name = "b" * 41
    artifact_store.create(root, name, "Long")
    (root / name / "artifact.json").write_text(json.dumps({"name": name, "title": "Long", "start": ["x"]}))
    g = apps.AppManager(tmp_path / "home", wait=1, artifacts_root=root, vetted=lambda: True)
    assert g._read() == {} and g.registered(name) is None


def test_an_apps_json_is_never_read(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / ("apps" + ".json")).write_text(json.dumps({
        "demo": {"command": SERVIDOR, "cwd": str(_carpeta(tmp_path)), "port": 50123},
    }))
    g = apps.AppManager(home, wait=1, vetted=lambda: True)
    assert g._read() == {} and g.registered("demo") is None
    with pytest.raises(ValueError, match="no existe la app"):
        g.current_state("demo")


def test_poner_is_gone():
    # The user's choice lives in visibility.json (publishing.py), not here.
    assert not hasattr(apps.AppManager, "poner")


def test_entorno_de_la_app(gestor, tmp_path, monkeypatch):
    monkeypatch.setenv("ECH0_SHUTDOWN_TOKEN", "secreto")
    salida = tmp_path / "env.txt"
    cmd = f'"{PY}" -c "import os;open(r\'{salida}\',\'w\').write(os.environ[\'PORT\']+\'|\'+os.environ[\'BASE_PATH\']+\'|\'+os.environ.get(\'ECH0_SHUTDOWN_TOKEN\',\'-\'))"'
    gestor.wait = 2
    e = gestor.start("envtest", cmd, str(tmp_path))
    import time
    for _ in range(50):
        if salida.exists() and salida.read_text():
            break
        time.sleep(0.1)
    assert salida.read_text() == f"{e['port']}|/app/envtest/|-"
    gestor.start("envtest", None, None, strip_prefix=True)
    for _ in range(50):
        if salida.read_text().split("|")[1:2] == ["/"]:
            break
        time.sleep(0.1)
    assert salida.read_text().split("|")[1] == "/"


def test_logs_y_una_app_que_muere(gestor, tmp_path):
    gestor.wait = 3
    e = gestor.start("rota", f'"{PY}" -c "print(\'arrancando\'); raise SystemExit(3)"', str(tmp_path))
    assert not e["running"] and e["exit_code"] == 3
    assert "arrancando" in gestor.logs("rota")


def test_nombres_y_errores(gestor, tmp_path):
    for malo in ("", "Mayus", "con espacio", "../x", "-empieza", "a" * 41):
        with pytest.raises(ValueError):
            gestor.start(malo, "true", str(tmp_path))
    with pytest.raises(ValueError, match="command"):
        gestor.start("nueva")
    with pytest.raises(ValueError, match="carpeta"):
        gestor.start("nueva", "true", str(tmp_path / "no-existe"))
    with pytest.raises(ValueError, match="no existe la app"):
        gestor.stop("fantasma")
    with pytest.raises(ValueError, match="1024 y 65535"):
        gestor.start("nueva", "true", str(tmp_path), port=80)


def test_puerto_ocupado(gestor, tmp_path):
    e = gestor.start("uno", SERVIDOR, str(_carpeta(tmp_path)))
    with pytest.raises(ValueError, match="ya lo usa"):
        gestor.start("dos", SERVIDOR, str(tmp_path), port=e["port"])


def test_quitar(gestor, tmp_path):
    root = tmp_path / "home" / "artifacts"
    e = gestor.start("demo", SERVIDOR, str(_carpeta(tmp_path)), strip_prefix=True)
    gestor.remove("demo")
    assert gestor.list_apps() == [] and not apps.is_listening(e["port"])
    # The folder artifact stays; every key that made it an app goes, in one commit.
    assert _manifest(root, "demo") == {"name": "demo", "title": "demo"}
    assert _messages(root / "demo")[0] == b"Stop being an app"


def test_remove_drops_every_app_key_and_keeps_the_rest(tmp_path):
    root = tmp_path / "store"
    artifact_store.create(root, "site", "Site")
    full = {"name": "site", "title": "Site", "runtime": "static", "entry": "index.html", "start": ["x"],
            "port": 5000, "cwd": "public", "mode": "always", "strip_prefix": True}
    artifact_store.write(root, "site", [{"path": "artifact.json", "content": json.dumps(full)}], "full",
                         allow_run_keys=True)
    (root / "site" / "public").mkdir()
    g = apps.AppManager(tmp_path / "home", wait=1, artifacts_root=root, vetted=lambda: True)
    g.remove("site")
    assert _manifest(root, "site") == {"name": "site", "title": "Site", "runtime": "static", "entry": "index.html"}
    assert g.registered("site") is None


def test_a_mode_nobody_approved_starts_nothing(tmp_path, monkeypatch):
    """Rule change 1 (S-036): a manifest `mode: always` written raw, with no
    approval in app-power.json (power.py), is manual: neither the keeper's
    boot nor its tick starts it."""
    from backend.features.power_modes import handler as power

    root = tmp_path / "store"
    artifact_store.create(root, "siempre", "Siempre")
    (root / "siempre" / "artifact.json").write_text(json.dumps(
        {"name": "siempre", "title": "Siempre", "start": ["node", "x"], "port": 50123, "mode": "always"}))

    def refused(*args, **kwargs):
        raise AssertionError("nothing may start")

    monkeypatch.setattr(apps.subprocess, "Popen", refused)
    g = apps.AppManager(tmp_path / "home", wait=1, artifacts_root=root, vetted=lambda: True)
    assert not hasattr(g, "arrancar_guardadas")
    state = g.current_state("siempre")
    assert state["running"] is False and state["mode"] == "always" and "keep" not in state
    keeper = power.Keeper(lambda: g, lambda: power.Approvals(tmp_path / "home" / "app-power.json"))
    keeper.boot()
    keeper.tick()
    assert g.target("siempre") is None


def test_parar_mata_a_los_hijos(gestor, tmp_path):
    # Un shell que lanza el servidor como hijo: parar tiene que tumbar al hijo.
    e = gestor.start("hijos", f"sh -c '{SERVIDOR}'", str(_carpeta(tmp_path)))
    assert e["listening"]
    gestor.stop("hijos")
    assert not apps.is_listening(e["port"])


# ── S-021-b: an app with no cwd is born as a folder artifact ────────────────


def test_start_without_cwd_creates_a_folder_artifact(gestor, tmp_path):
    from dulwich.repo import Repo

    from backend.adapters.git import store as artifact_store

    root = tmp_path / "home" / "artifacts"
    e = gestor.start("fresh", SERVIDOR)
    assert e["cwd"] == str(root / "fresh")
    assert artifact_store.is_folder(root, "fresh")
    # its first commit, then how it starts
    assert _messages(root / "fresh") == [b"Record how it starts", b"Create fresh from the ECH0 template"]
    assert e["listening"]
    with urllib.request.urlopen(f"http://127.0.0.1:{e['port']}/index.html", timeout=5) as r:
        assert r.status == 200
    # A restart reuses the folder and its port: no second artifact, no new commit.
    gestor.restart("fresh")
    assert sorted(p.name for p in root.iterdir()) == ["fresh"]
    assert len(list(Repo(str(root / "fresh")).get_walker())) == 2


def test_start_without_cwd_reuses_an_existing_folder_artifact(tmp_path):
    from backend.adapters.git import store as artifact_store

    root = tmp_path / "store"
    artifact_store.create(root, "made", "Made")
    before = (root / "made" / "index.html").read_bytes()
    g = apps.AppManager(tmp_path / "home", wait=10, artifacts_root=root, vetted=lambda: True)
    try:
        e = g.start("made", SERVIDOR)
        assert e["cwd"] == str(root / "made") and e["listening"]
        assert (root / "made" / "index.html").read_bytes() == before
        assert not (tmp_path / "home" / "artifacts").exists()
    finally:
        g.stop_all()


@pytest.mark.parametrize("name", ["a--b", "trailing-"])
def test_start_without_cwd_refuses_a_name_that_is_no_artifact_name(gestor, tmp_path, name):
    with pytest.raises(ValueError):
        gestor.start(name, SERVIDOR)
    assert not (tmp_path / "home" / "artifacts").exists()
    with pytest.raises(ValueError):
        gestor.start(name, SERVIDOR, str(_carpeta(tmp_path)))
    assert not (tmp_path / "home" / "artifacts").exists()


def test_start_without_cwd_refuses_a_plain_folder_of_that_name(gestor, tmp_path):
    plain = tmp_path / "home" / "artifacts" / "fresh"
    plain.mkdir(parents=True)
    (plain / "mine.txt").write_bytes(b"keep")
    with pytest.raises(ValueError):
        gestor.start("fresh", SERVIDOR)
    assert sorted(p.name for p in plain.iterdir()) == ["mine.txt"]
    with pytest.raises(ValueError, match="no folder artifact"):
        gestor.start("fresh", SERVIDOR, str(_carpeta(tmp_path)))
    assert sorted(p.name for p in plain.iterdir()) == ["mine.txt"]


def test_start_with_an_explicit_cwd_makes_a_pointer(gestor, tmp_path):
    root = tmp_path / "home" / "artifacts"
    e = gestor.start("demo", SERVIDOR, str(_carpeta(tmp_path)))
    assert e["cwd"] == str(tmp_path / "sitio")
    assert artifact_store.is_folder(root, "demo") and sorted(os.listdir(root / "demo")) == [".git", "artifact.json"]


def test_save_registry_is_atomic_and_private(tmp_path):
    path = tmp_path / "registry.json"
    apps.save_registry(path, {"b": {"x": 1}, "a": {}})
    assert path.read_bytes() == b'{\n  "a": {},\n  "b": {\n    "x": 1\n  }\n}\n'
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == ["registry.json"]


def test_start_without_cwd_on_a_busy_port_creates_nothing(gestor, tmp_path):
    e = gestor.start("uno", SERVIDOR, str(_carpeta(tmp_path)))
    with pytest.raises(ValueError, match="ya lo usa"):
        gestor.start("fresh", SERVIDOR, port=e["port"])
    assert os.listdir(tmp_path / "home" / "artifacts") == ["uno"]
    assert sorted(gestor._read()) == ["uno"]


def test_restart_keeps_an_explicit_cwd(gestor, tmp_path):
    carpeta = _carpeta(tmp_path)
    gestor.start("demo", SERVIDOR, str(carpeta))
    e = gestor.start("demo")
    assert e["cwd"] == str(carpeta) and e["listening"]
    assert os.listdir(tmp_path / "home" / "artifacts") == ["demo"]


# ── S-021-c: "on" by name, from the artifact's own content ──────────────────

ECO_APP = (
    "import os\n"
    "from http.server import HTTPServer, SimpleHTTPRequestHandler\n"
    "HTTPServer(('127.0.0.1', int(os.environ['PORT'])), SimpleHTTPRequestHandler).serve_forever()\n"
)


def _server_artifact(root, slug, start):
    from backend.adapters.git import store as artifact_store
    artifact_store.create(root, slug, slug.title())
    folder = root / slug
    (folder / "app.py").write_text(ECO_APP)
    manifest = {"name": slug, "title": slug.title()}
    if start is not None:
        manifest["start"] = start
    (folder / "artifact.json").write_text(json.dumps(manifest))
    return folder


def test_start_by_name_uses_the_artifacts_own_start(tmp_path):
    import shlex
    root = tmp_path / "artifacts"
    folder = _server_artifact(root, "parchis", [PY, "app.py"])
    g = apps.AppManager(tmp_path / "home", wait=10, artifacts_root=root, vetted=lambda: True)
    try:
        e = g.start("parchis")
        assert e["command"] == shlex.join([PY, "app.py"])
        assert e["cwd"] == str(folder)
        assert e["running"] and e["listening"]
    finally:
        g.stop_all()


def test_start_by_name_with_a_content_start(tmp_path, monkeypatch):
    # No manifest start: deduce_runtime reads app.py, ["python", "app.py"].
    root = tmp_path / "artifacts"
    _server_artifact(root, "parchis", None)
    g = apps.AppManager(tmp_path / "home", wait=0.2, artifacts_root=root, vetted=lambda: True)
    launched = []
    monkeypatch.setattr(g, "_start_process", lambda name, entry: launched.append(entry["command"]))
    g.start("parchis")
    assert launched == ["python app.py"]


def test_start_by_name_without_an_artifact_still_needs_a_command(gestor):
    with pytest.raises(ValueError, match="falta `command`"):
        gestor.start("nada")


def test_start_by_name_of_a_static_artifact_needs_a_command(tmp_path):
    from backend.adapters.git import store as artifact_store
    root = tmp_path / "artifacts"
    artifact_store.create(root, "site", "Site")
    g = apps.AppManager(tmp_path / "home", wait=1, artifacts_root=root, vetted=lambda: True)
    with pytest.raises(ValueError, match="falta `command`"):
        g.start("site")


def test_start_by_name_with_a_cwd_does_not_read_the_content(tmp_path):
    root = tmp_path / "artifacts"
    _server_artifact(root, "parchis", None)
    g = apps.AppManager(tmp_path / "home", wait=1, artifacts_root=root, vetted=lambda: True)
    with pytest.raises(ValueError, match="falta `command`"):
        g.start("parchis", cwd=str(tmp_path))


def test_start_by_name_keeps_an_earlier_command(tmp_path, monkeypatch):
    root = tmp_path / "artifacts"
    folder = _server_artifact(root, "parchis", [PY, "app.py"])
    g = apps.AppManager(tmp_path / "home", wait=0.2, artifacts_root=root, vetted=lambda: True)
    launched = []
    monkeypatch.setattr(g, "_start_process", lambda name, entry: launched.append(entry["command"]))
    g.start("parchis", "echo mine", str(folder))
    g.start("parchis")
    assert launched == ["echo mine", "echo mine"]


def test_start_by_name_of_a_plain_folder_needs_a_command(tmp_path):
    root = tmp_path / "artifacts"
    (root / "plain").mkdir(parents=True)
    (root / "plain" / "app.py").write_text(ECO_APP)
    g = apps.AppManager(tmp_path / "home", wait=1, artifacts_root=root, vetted=lambda: True)
    with pytest.raises(ValueError, match="falta `command`"):
        g.start("plain")


def test_registered_reads_the_entry_afresh_or_none(gestor, tmp_path):
    gestor.start("demo", SERVIDOR, str(_carpeta(tmp_path)))
    entry = gestor.registered("demo")
    assert entry["command"] == SERVIDOR and entry["strip_prefix"] is False
    entry["strip_prefix"] = True
    assert gestor.registered("demo")["strip_prefix"] is False
    assert gestor.registered("nada") is None
    gestor.stop("demo")
    assert gestor.registered("demo")["command"] == SERVIDOR


# ── S-024-c: the account's slug caps the artifact a registration creates ────

OWNER_37 = "a" * 32 + "-9999"


def test_start_without_cwd_caps_the_new_artifact_by_the_owner(tmp_path):
    root = tmp_path / "store"
    g = apps.AppManager(tmp_path / "home", wait=10, artifacts_root=root, owner=lambda: OWNER_37, vetted=lambda: True)
    try:
        with pytest.raises(ValueError, match="at most 24 characters"):
            g.start("b" * 25, SERVIDOR)
        with pytest.raises(ValueError, match="at most 24 characters"):
            g.start("b" * 25, SERVIDOR, str(_carpeta(tmp_path)))
        assert not root.exists()
        e = g.start("b" * 24, SERVIDOR)
        assert e["cwd"] == str(root / ("b" * 24))
    finally:
        g.stop_all()


def test_the_default_owner_is_none_and_caps_nothing(tmp_path):
    root = tmp_path / "store"
    g = apps.AppManager(tmp_path / "home", wait=10, artifacts_root=root, vetted=lambda: True)
    try:
        assert g.owner() is None
        assert g.start("b" * 40, SERVIDOR)["cwd"] == str(root / ("b" * 40))
    finally:
        g.stop_all()


def test_the_panel_passes_the_account_slug(tmp_path):
    """The apps' owner is the signed-in account's slug, as nix-sign-in's identity.get gives it (through the
    engine's peers)."""
    from artifacts_tests.test_http_routes import Peers
    from backend.engine import Engine

    class Account(Peers):
        slug = None

        def owner_slug(self):
            return self.slug

    peers = Account()
    engine = Engine(tmp_path, peers, lambda kind, text: None)
    try:
        assert engine.APPS.owner() is None
        peers.slug = "ana"
        assert engine.APPS.owner() == "ana"
    finally:
        engine.close()
