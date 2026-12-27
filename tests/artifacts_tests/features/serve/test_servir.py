"""La tool `serve`: pasa el pedido al panel y devuelve lo que diga."""

import json

from backend import serve_tools as servir
from backend import tools as lienzo


def test_pasa_solo_sus_campos():
    visto = {}

    def pedir(cuerpo):
        visto.update(cuerpo)
        return {"app": {"name": "demo", "running": True}}

    r = servir.llamar({"action": "start", "name": "demo", "command": "x", "subject": "t", "raro": 1}, pedir)
    assert not r.is_error
    assert visto == {"action": "start", "name": "demo", "command": "x"}
    assert json.loads(r.content[0].text)["app"]["running"]


def test_errores():
    assert servir.llamar({"action": "publish"}, lambda c: {}).is_error
    r = servir.llamar({"action": "stop", "name": "x"}, lambda c: {"error": "no existe la app 'x'"})
    assert r.is_error and "no existe" in r.content[0].text

    def caido(c):
        raise OSError("El panel local no responde")  # the engine's answer failing

    assert servir.llamar({"action": "list"}, caido).is_error


def test_logs_en_texto():
    r = servir.llamar({"action": "logs", "name": "x"}, lambda c: {"logs": "linea 1\nlinea 2"}, nombre="serve_status")
    assert r.content[0].text == "linea 1\nlinea 2"


def test_catalogo():
    # The agent's switch rows (which tool sits in which group of Ajustes) are the agent plugin's, not tested here.
    assert [t.name for t in servir.TOOLS] == ["serve", "serve_status", "serve_remove"]
    assert set(servir.ESQUEMA["required"]) == {"action"}


def test_cada_tool_solo_sus_acciones():
    """`serve` no lista ni borra; `serve_status` no arranca; `serve_remove`
    no necesita `action`."""
    pedidos = []
    pedir = lambda c: pedidos.append(c) or {"ok": True}
    assert servir.llamar({"action": "remove", "name": "x"}, pedir, nombre="serve").is_error
    assert servir.llamar({"action": "start", "name": "x", "command": "y"}, pedir, nombre="serve_status").is_error
    assert not servir.llamar({"name": "x"}, pedir, nombre="serve_remove").is_error
    assert pedidos == [{"name": "x", "action": "remove"}]
    pistas = {t.name: t.annotations for t in servir.TOOLS}
    assert pistas["serve_status"].read_only_hint and not pistas["serve"].read_only_hint
    assert pistas["serve_remove"].destructive_hint and pistas["serve"].open_world_hint


def test_publicar_es_cosa_del_usuario_en_el_panel():
    """Problema 3 de la sesión de voz: el agente editó el registro de apps a
    mano para publicar. Las instrucciones dicen cuál es la vía: el panel
    (también el público) y nunca los archivos de ECH0; since S-033 an
    app's manifest is that file (artifact.json), the retired registry is
    never named."""
    # Artefactos 1.2.0 (ECH0 0.35.0): «the user's own step in the panel», with no file named.
    for texto in (servir.DESCRIPCION, lienzo.instruccion()):
        assert "user's own step in" in texto and "panel" in texto
        assert "apps" + ".json" not in texto


def test_cwd_defaults_to_a_new_ech0_artifact():
    cwd = servir.ESQUEMA["properties"]["cwd"]["description"]
    assert cwd == "Folder to run it in (start). Default: a new ECH0 artifact folder named after the app"
    assert "Without cwd, a new app runs in a new ECH0 artifact folder named after it" in servir.DESCRIPCION


def test_ech0_starts_an_app_only_by_its_power_mode():
    # Rule change 1 (S-029, S-036): the user's power mode, set in Settings, is the only automatic start.
    assert ("Whether ECH0 starts it again by itself is the power mode the user sets in Settings › Artifacts; a new "
            "command turns that off.") in servir.DESCRIPCION  # Artefactos 1.2.0's words
    assert "http://<name>.localhost:8767/" in servir.DESCRIPCION
    assert "ECH0 never starts an app by itself" not in servir.DESCRIPCION
    assert "across restarts" not in servir.DESCRIPCION and "keep it running" not in servir.DESCRIPCION
    # the agent never sets a mode: the tool's schema has none
    assert "mode" not in servir.ESQUEMA["properties"]
