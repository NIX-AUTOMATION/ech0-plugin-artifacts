"""La tool `artifacts`: carpeta, lista, enseñar en el Canvas y borrar."""

import json

import pytest

from backend import tools as lienzo  # Artefactos' own tools
from backend.features.show import handler as show

from artifacts_tests.panel_port import cuerpo_json, dos_cuentas, panel, pedir  # noqa: F401



@pytest.fixture
def lugar(tmp_path):
    carpeta = tmp_path / "artifacts"
    carpeta.mkdir()
    (carpeta / "informe.html").write_text("<h1>hola</h1>")
    (carpeta / "datos.json").write_text("{}")
    return carpeta, tmp_path / "canvas.json"


def llamar(lugar, **args):
    carpeta, canvas = lugar
    return lienzo.llamar(args, carpeta, canvas)


def test_folder(lugar):
    datos = json.loads(llamar(lugar, action="folder").content[0].text)
    assert datos["folder"] == str(lugar[0]) and ".html" in datos["shown_in_canvas"]


def test_list_has_no_public_link(lugar):
    # S-033: a loose file has no /p/ link; it goes public as a folder artifact.
    lista = json.loads(llamar(lugar, action="list").content[0].text)
    assert sorted(a["name"] for a in lista) == ["datos.json", "informe.html"]
    assert all("public_url" not in a for a in lista)


def test_show_deja_el_pedido(lugar):
    r = llamar(lugar, action="show", name="informe.html")
    assert not r.is_error
    assert show.leer_mostrar(lugar[1])["show"] == "informe.html"
    assert llamar(lugar, action="show", name="datos.json").is_error  # el Canvas no enseña json
    assert llamar(lugar, action="show", name="no.html").is_error
    assert llamar(lugar, action="show").is_error


def test_delete_removes_the_file(lugar):
    assert not llamar(lugar, action="delete", name="informe.html").is_error
    assert not (lugar[0] / "informe.html").exists()
    assert llamar(lugar, action="delete", name="../fuera.html").is_error


def test_accion_desconocida(lugar):
    assert llamar(lugar, action="publish", name="informe.html").is_error


def test_el_panel_lee_el_pedido(dos_cuentas, tmp_path, monkeypatch):  # noqa: F811
    ruta = tmp_path / "canvas.json"
    monkeypatch.setattr(dos_cuentas["engine"], "CANVAS_PATH", ruta)
    puerto = dos_cuentas["puerto"]
    assert cuerpo_json(pedir(puerto, "GET", "/canvas")) == {}
    show.pedir_mostrar(ruta, "informe.html")
    assert cuerpo_json(pedir(puerto, "GET", "/canvas"))["show"] == "informe.html"


# ── ECH0 folder artifacts (artifact_store.py) ───────────────────────────────


def text_of(r):
    return r.content[0].text


def test_create_write_and_history_through_the_tools(lugar):
    folder = lugar[0]
    r = llamar(lugar, action="create", name="sales-board", title="Sales board")
    assert not r.is_error and "a blank Graphite page" in text_of(r)
    assert (folder / "sales-board" / "artifact.json").is_file()
    r = llamar(lugar, action="write", name="sales-board",
               files=[{"path": "index.html", "content": "<h1>v2</h1>"}], message="New heading")
    assert not r.is_error and text_of(r).startswith("Committed ")
    r = llamar(lugar, action="write", name="sales-board",
               files=[{"path": "index.html", "content": "<h1>v2</h1>"}], message="Same again")
    assert not r.is_error and "no commit" in text_of(r)
    log = json.loads(text_of(llamar(lugar, action="history", name="sales-board")))
    assert [c["message"] for c in log] == ["New heading", "Create sales-board from the ECH0 template"]
    assert len(json.loads(text_of(llamar(lugar, action="history", name="sales-board", limit=1)))) == 1


def test_store_refusals_are_tool_errors(lugar):
    assert llamar(lugar, action="create", name="Bad Name", title="T").is_error
    assert llamar(lugar, action="create", name="ok", title="").is_error
    llamar(lugar, action="create", name="ok", title="T")
    assert llamar(lugar, action="create", name="ok", title="T").is_error
    assert llamar(lugar, action="write", name="ok", files=[{"path": ".git/config", "content": "x"}],
                  message="m").is_error
    assert llamar(lugar, action="write", name="nope", files=[{"path": "a", "content": "x"}], message="m").is_error
    assert llamar(lugar, action="history", name="nope").is_error
    assert llamar(lugar, action="history", name="ok", limit=0).is_error


def test_list_shows_folders_next_to_loose_files(lugar):
    llamar(lugar, action="create", name="board", title="Board")
    by_name = {a["name"]: a for a in json.loads(text_of(llamar(lugar, action="list")))}
    assert by_name["board"]["kind"] == "folder" and by_name["board"]["title"] == "Board"
    assert by_name["board"]["viewable"] is True and "public_url" not in by_name["board"]
    assert by_name["informe.html"]["kind"] == "file"


def test_show_and_delete_a_folder_artifact(lugar):
    folder, canvas = lugar
    llamar(lugar, action="create", name="board", title="Board")
    assert not llamar(lugar, action="show", name="board").is_error
    assert show.leer_mostrar(canvas)["show"] == "board"
    r = llamar(lugar, action="delete", name="board")
    assert not r.is_error and "artifacts-trash" in text_of(r)
    assert not (folder / "board").exists()
    assert [p.name.startswith("board-") for p in (folder.parent / "artifacts-trash").iterdir()] == [True]


def test_show_refuses_a_folder_without_a_static_entry(lugar):
    llamar(lugar, action="create", name="app", title="App")
    llamar(lugar, action="write", name="app", files=[{"path": "package.json", "content": "{}"}], message="Node")
    assert llamar(lugar, action="show", name="app").is_error


def test_the_new_tools_run_through_ejecutar(lugar):
    folder, canvas = lugar
    r = lienzo.ejecutar("artifacts_create", {"name": "x1", "title": "X"}, folder, canvas)
    assert not r.is_error
    r = lienzo.ejecutar("artifacts_write", {"name": "x1", "files": [{"path": "a.txt", "content": "1"}],
                                            "message": "A"}, folder, canvas)
    assert not r.is_error
    r = lienzo.ejecutar("artifacts", {"action": "history", "name": "x1"}, folder, canvas)
    assert json.loads(text_of(r))[0]["message"] == "A"
    assert lienzo.CAMPOS["artifacts"] == {"action", "name", "limit"}
    assert lienzo.CAMPOS["artifacts_write"] == {"name", "files", "message"}


def test_the_agent_is_told_visibility_json_is_the_users():
    # S-021-d: the one public/private choice lives in visibility.json. Artefactos 1.2.0 (ECH0 0.35.0) says it as the
    # user's own step in the panel, and no longer names ECH0's files.
    text = lienzo.instruccion()
    assert "Publishing artifacts and apps is the user's own step in ECH0's panel" in text
    assert "apps.json" not in text and "publicados" not in text
    assert "after ECH0 checks them for secrets and personal data." in text


# ── S-024-c: the account's slug caps a new folder artifact's name ───────────

TOO_LONG = ("the name is too long: at most 58 characters, so that "
            "ana--<name> fits one 63-character web address label")


def test_create_is_capped_by_the_owner(lugar):
    folder, canvas = lugar
    r = lienzo.ejecutar("artifacts_create", {"name": "b" * 59, "title": "X"}, folder, canvas, owner="ana")
    assert r.is_error and text_of(r) == TOO_LONG and not (folder / ("b" * 59)).exists()
    r = lienzo.ejecutar("artifacts_create", {"name": "b" * 58, "title": "X"}, folder, canvas, owner="ana")
    assert not r.is_error
    r = lienzo.ejecutar("artifacts_create", {"name": "c" * 63, "title": "X"}, folder, canvas)
    assert not r.is_error, "no account: no cap beyond 63"


def test_create_writes_the_first_page_in_the_user_s_language(lugar):
    """start-r4-03: the AI passes the language it speaks with the user; without it, Spanish (ECH0's default)."""
    folder, canvas = lugar[0], lugar[1]
    r = lienzo.ejecutar("artifacts_create", {"name": "board-en", "title": "Board", "language": "en"}, folder, canvas)
    assert not r.is_error
    assert '<html lang="en">' in (folder / "board-en" / "index.html").read_text()
    r = lienzo.ejecutar("artifacts_create", {"name": "tablero", "title": "Tablero"}, folder, canvas)
    assert not r.is_error
    assert '<html lang="es">' in (folder / "tablero" / "index.html").read_text()
    schema = {t.name: t.input_schema for t in lienzo.TOOLS}["artifacts_create"]
    assert schema["properties"]["language"]["enum"] == ["es", "en"]


def test_the_tool_texts_state_the_cap(lugar):
    cap = "at most 61 minus the account name's length, so that <account>--<name> fits one web address label"
    schema = {t.name: t.input_schema for t in lienzo.TOOLS}["artifacts_create"]
    assert cap in schema["properties"]["name"]["description"]
    assert cap in json.loads(llamar(lugar, action="folder").content[0].text)["names"]


# ── S-033 ruling (10): the run keys are privileged ──────────────────────────
# AppManager runs a manifest's `start`, so the agent's artifact writes never add,
# change or remove a run key: only apps.py (serve, the panel's app routes)
# and the migration set them, with `allow_run_keys=True`.

RUN_VALUES = {
    "start": (["node", "a.js"], ["node", "b.js"]),
    "port": (5001, 5002),
    "mode": ("always", "on_demand"),
    "cwd": ("site", "/Users/ana/elsewhere"),
    "strip_prefix": (True, False),
}
RUN_CASES = [(key, op) for key in RUN_VALUES for op in ("add", "change", "remove")]


def _run_manifests(key, op):
    """(the manifest on disk before, the one the write asks for)."""
    first, second = RUN_VALUES[key]
    plain = {"name": "runner", "title": "Runner"}
    if op == "add":
        return plain, {**plain, key: first}
    if op == "change":
        return {**plain, key: first}, {**plain, key: second}
    return {**plain, key: first}, plain


@pytest.mark.parametrize("key, op", RUN_CASES, ids=[f"{k}-{o}" for k, o in RUN_CASES])
def test_an_agent_write_never_touches_a_run_key(lugar, key, op):
    from backend.adapters.git import store as artifact_store

    folder, canvas = lugar
    before, wanted = _run_manifests(key, op)
    artifact_store.create(folder, "runner", "Runner")
    artifact_store.write(folder, "runner", [{"path": "artifact.json", "content": json.dumps(before)}], "Seed",
                         allow_run_keys=True)
    disk = (folder / "runner" / "artifact.json").read_bytes()
    commits = json.loads(text_of(llamar(lugar, action="history", name="runner")))
    r = lienzo.ejecutar("artifacts_write", {"name": "runner", "files": [
        {"path": "artifact.json", "content": json.dumps(wanted)}], "message": "Run it"}, folder, canvas)
    assert r.is_error and text_of(r) == artifact_store.RUN_KEYS_REFUSED
    assert "`serve`" in text_of(r)
    assert (folder / "runner" / "artifact.json").read_bytes() == disk
    assert json.loads(text_of(llamar(lugar, action="history", name="runner"))) == commits
    # the same write through the privileged path is accepted
    sha = artifact_store.write(folder, "runner", [{"path": "artifact.json", "content": json.dumps(wanted)}],
                               "Run it", allow_run_keys=True)
    assert sha and json.loads((folder / "runner" / "artifact.json").read_bytes()) == wanted


def test_an_agent_write_that_keeps_the_run_keys_is_accepted(lugar):
    from backend.adapters.git import store as artifact_store

    folder, canvas = lugar
    artifact_store.create(folder, "runner", "Runner")
    keys = {"name": "runner", "title": "Runner", "start": ["node", "a.js"], "port": 5001, "cwd": "site",
            "strip_prefix": True, "mode": "on_demand"}
    artifact_store.write(folder, "runner", [{"path": "artifact.json", "content": json.dumps(keys)}], "Seed",
                         allow_run_keys=True)
    r = lienzo.ejecutar("artifacts_write", {"name": "runner", "files": [
        {"path": "artifact.json", "content": json.dumps({**keys, "title": "Renamed"})}], "message": "Title"},
        folder, canvas)
    assert not r.is_error, text_of(r)
    assert json.loads((folder / "runner" / "artifact.json").read_bytes())["title"] == "Renamed"
