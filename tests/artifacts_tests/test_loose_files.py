"""El canvas: una carpeta de archivos que el panel sirve en /artifacts/.

Lo que importa aqui es la puerta: un nombre es un nombre (nada de rutas), solo
se sirve lo que es de un tipo conocido, y todo sale con sandbox para que un
HTML escrito por un agente no pueda hablarle al panel con la cookie de quien
lo mira.
"""

import time

import pytest

from backend.adapters.git import store as artifact_store
from backend.adapters.files import loose_files as artifacts
from artifacts_tests.panel_port import cuerpo_json, dos_cuentas, layered, panel, pedir, post_json  # noqa: F401


# A browser navigation: the only kind of request whose HTML page gets the
# ECH0 layer (vcp.document_request).
DOCUMENT = {"Sec-Fetch-Dest": "document"}


@pytest.fixture
def carpeta(tmp_path):
    return tmp_path / "artifacts"  # the engine's ARTEFACTOS on the test's home (panel_port.py)


def test_sin_sesion_no_se_lista_ni_se_sirve(panel, carpeta):  # noqa: F811
    carpeta.mkdir()
    (carpeta / "a.html").write_text("<h1>a</h1>")
    # 2.0.0: the door answers a request with no session (its 401 or the sign-in page); what reaches the plugin without
    # the door's word is nobody's, 404.
    assert pedir(panel, "GET", "/artifacts").status == 404
    assert pedir(panel, "GET", "/artifacts/a.html").status == 404


def test_se_listan_los_mas_recientes_primero(dos_cuentas, carpeta):  # noqa: F811
    carpeta.mkdir()
    (carpeta / "viejo.html").write_text("<p>1</p>")
    viejo = time.time() - 100
    import os
    os.utime(carpeta / "viejo.html", (viejo, viejo))
    (carpeta / "nuevo.svg").write_text("<svg/>")
    (carpeta / "binario.bin").write_bytes(b"\x00")  # tipo desconocido: no es un artifact
    r = pedir(dos_cuentas["puerto"], "GET", "/artifacts", dos_cuentas["cookie_owner"])
    assert r.status == 200
    lista = cuerpo_json(r)
    assert [a["name"] for a in lista] == ["nuevo.svg", "viejo.html"]
    assert lista[0]["viewable"] is True and lista[0]["size"] == 6


def test_una_carpeta_que_no_existe_es_una_lista_vacia(dos_cuentas, carpeta):  # noqa: F811
    r = pedir(dos_cuentas["puerto"], "GET", "/artifacts", dos_cuentas["cookie_owner"])
    assert cuerpo_json(r) == []


def test_se_sirve_con_su_tipo_y_con_sandbox(dos_cuentas, carpeta):  # noqa: F811
    carpeta.mkdir()
    (carpeta / "grafico.html").write_text("<h1>hola</h1>")
    r = pedir(dos_cuentas["puerto"], "GET", "/artifacts/grafico.html", {**dos_cuentas["cookie_owner"], **DOCUMENT})
    assert r.status == 200
    assert r.getheader("Content-Type") == "text/html; charset=utf-8"
    assert r.getheader("Content-Security-Policy").startswith("sandbox ")
    assert "allow-same-origin" not in r.getheader("Content-Security-Policy")
    assert r.getheader("X-Content-Type-Options") == "nosniff"
    assert r.read() == layered(b"<h1>hola</h1>")


@pytest.mark.parametrize(
    "nombre",
    ["../config.toml", "..%2Fconfig.toml", ".oculto.html", "sub/dir.html", "", "a.bin", "no-existe.html"],
)
def test_lo_que_no_es_un_artifact_es_404(dos_cuentas, carpeta, nombre):  # noqa: F811
    carpeta.mkdir()
    (carpeta / "a.bin").write_bytes(b"\x00")
    (carpeta / ".oculto.html").write_text("x")
    r = pedir(dos_cuentas["puerto"], "GET", f"/artifacts/{nombre}", dos_cuentas["cookie_owner"])
    assert r.status == 404


def test_asegurar_crea_la_carpeta_sin_bienvenida(tmp_path):
    c = tmp_path / "artifacts"
    artifacts.asegurar(c)
    assert c.is_dir() and not (c / artifacts.BIENVENIDA).exists()


def test_la_bienvenida_de_antes_se_va_si_nadie_la_toco(tmp_path):
    c = tmp_path / "artifacts"
    c.mkdir()
    (c / artifacts.BIENVENIDA).write_text(artifacts._bienvenida(c))
    artifacts.asegurar(c)
    assert not (c / artifacts.BIENVENIDA).exists()
    # Una que el usuario editó ya es suya: se queda.
    (c / artifacts.BIENVENIDA).write_text("<h1>la mía</h1>")
    artifacts.asegurar(c)
    assert (c / artifacts.BIENVENIDA).read_text() == "<h1>la mía</h1>"


def test_borrar(tmp_path):
    c = tmp_path / "artifacts"
    c.mkdir()
    (c / "a.html").write_text("<p/>")
    assert artifacts.borrar(c, "a.html")
    assert not (c / "a.html").exists()
    assert not artifacts.borrar(c, "a.html")
    assert not artifacts.borrar(c, "../fuera.html")


# ── ECH0 folder artifacts ───────────────────────────────────────────────────


@pytest.fixture
def folder_with_board(carpeta):
    artifact_store.create(carpeta, "board", "Board")
    return carpeta


def test_a_folder_redirects_to_its_slash(dos_cuentas, folder_with_board):  # noqa: F811
    r = pedir(dos_cuentas["puerto"], "GET", "/artifacts/board?v=1", dos_cuentas["cookie_owner"])
    assert r.status == 302 and r.getheader("Location") == "/artifacts/board/"


def test_a_folder_serves_its_entry_with_sandbox(dos_cuentas, folder_with_board):  # noqa: F811
    r = pedir(dos_cuentas["puerto"], "GET", "/artifacts/board/", {**dos_cuentas["cookie_owner"], **DOCUMENT})
    assert r.status == 200
    assert r.getheader("Content-Type") == "text/html; charset=utf-8"
    assert r.getheader("Content-Security-Policy") == artifacts.SANDBOX
    assert r.getheader("X-Content-Type-Options") == "nosniff"
    assert r.getheader("Cache-Control") == "no-cache"
    assert r.read() == layered((folder_with_board / "board" / "index.html").read_bytes())


@pytest.mark.parametrize(
    "path",
    ["board/x.js", "board/.git/config", "board/index.html", "board/artifact.json", "Board", "Board/",
     "bare", "bare/", "linked/"],
)
def test_nothing_else_under_a_folder_is_served(dos_cuentas, folder_with_board, tmp_path, path):  # noqa: F811
    root = folder_with_board
    (root / "board" / "x.js").write_text("1")
    (root / "bare").mkdir()
    (root / "bare" / "index.html").write_text("<p>no manifest</p>")
    artifact_store.create(root, "linked", "Linked")
    (tmp_path / "secret.html").write_text("secret")
    (root / "linked" / "index.html").unlink()
    (root / "linked" / "index.html").symlink_to(tmp_path / "secret.html")
    r = pedir(dos_cuentas["puerto"], "GET", f"/artifacts/{path}", dos_cuentas["cookie_owner"])
    assert r.status == 404
    assert b"secret" not in r.read()


def test_the_panel_lists_folders_and_trashes_them(dos_cuentas, folder_with_board, tmp_path, monkeypatch):  # noqa: F811
    root = folder_with_board
    (root / "loose.html").write_text("<p/>")
    port = dos_cuentas["puerto"]
    rows = {a["name"]: a for a in cuerpo_json(pedir(port, "GET", "/artifacts", dos_cuentas["cookie_owner"]))}
    assert rows["board"]["kind"] == "folder" and rows["loose.html"]["kind"] == "file"
    assert rows["board"]["viewable"] is True
    r = post_json(port, "/artifacts/board/delete", {})
    assert r.status == 200
    assert not (root / "board").exists()
    assert len(list((root.parent / "artifacts-trash").iterdir())) == 1


def test_borrar_a_folder_trashes_it(tmp_path):
    c = tmp_path / "artifacts"
    artifact_store.create(c, "board", "Board")
    assert artifacts.borrar(c, "board")
    assert not (c / "board").exists()
    assert len(list((tmp_path / "artifacts-trash").iterdir())) == 1
    assert not artifacts.borrar(c, "board")


def test_listar_mixes_both_kinds_newest_first(tmp_path):
    import os
    c = tmp_path / "artifacts"
    artifact_store.create(c, "board", "Board")
    (c / "old.html").write_text("<p/>")
    os.utime(c / "old.html", (1, 1))
    (c / "new.html").write_text("<p/>")
    future = time.time() + 1000
    os.utime(c / "new.html", (future, future))
    assert [a["name"] for a in artifacts.listar(c)] == ["new.html", "board", "old.html"]
    assert [a["kind"] for a in artifacts.listar(c)] == ["file", "folder", "file"]
