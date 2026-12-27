"""«Abrir junto al chat» (Artefactos 2.5.0, «Panel de artefactos», phase 1): each artifact's ⋯, in the list and in
the Canvas, opens it in the artifacts' panel beside the chat (/v1/chat#panel/<name>, agent 2.9.0) where the frame has
a side region (nix-ui 2.7.0) and Chat's screen is here; without them the menus are exactly what they were. Drawn by
the real screen script outside a browser (tests/screen_harness.js)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCREEN = HERE.parent / "ui" / "screen.js"
NODE = shutil.which("node")
LOCAL = {"artifacts": [
    {"name": "ventas.html", "title": "Ventas", "kind": "file", "public": False, "modified": 1700000000},
    {"name": "tienda", "title": "Tienda de Ana", "kind": "folder", "public": False, "modified": 1700000000},
], "groups": [], "apps": []}

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed here")


def draw(tmp_path, *, view="", side=True, has=("chat",), actions=(), lang="es") -> dict:
    spec = {"screen": "artifacts", "view": view, "lang": lang, "orbit": None, "local": LOCAL, "side": side,
            "has": list(has), "actions": list(actions)}
    path = tmp_path / "spec-beside.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    run = subprocess.run([NODE, str(HERE / "screen_harness.js"), str(SCREEN), str(path)], capture_output=True,
                         text=True, timeout=60, env={**os.environ, "TZ": "UTC"})
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def walk(node):
    if isinstance(node, str):
        return
    yield node
    for c in node["c"]:
        yield from walk(c)


def words(node) -> str:
    return node if isinstance(node, str) else "".join(words(c) for c in node["c"])


def items(tree) -> list[tuple[str, str]]:
    return [(n["a"].get("value", ""), words(n)) for n in walk(tree) if n["t"] == "gr-menu-item"]


def pick(name: str) -> dict:
    return {"event": "gr-select", "on": f'gr-menu[label="Acciones de {name}"]', "init": {"detail": {"value": "junto"}}}


def test_the_lists_menu_opens_an_artifact_beside_the_chat(tmp_path):
    got = draw(tmp_path, actions=[pick("Tienda de Ana")])
    assert ("junto", "Abrir junto al chat") in items(got["page"])
    assert got["steps"][0]["calls"] == [["go", "/v1/chat#panel/tienda"]]


def test_the_canvass_menu_opens_it_beside_the_chat(tmp_path):
    got = draw(tmp_path, view="canvas/ventas.html", actions=[
        {"event": "gr-select", "on": "gr-menu", "init": {"detail": {"value": "junto"}}, "look": True}])
    end = got["steps"][0]["end"]
    assert ("junto", "Abrir junto al chat") == items(end)[0]
    assert ["go", "/v1/chat#panel/ventas.html"] in got["steps"][0]["calls"]


def test_a_name_goes_in_the_link_encoded(tmp_path):
    local = dict(LOCAL, artifacts=[{"name": "mi plan #2.html", "title": "Plan", "kind": "file", "public": False, "modified": 1}])
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps({"screen": "artifacts", "view": "", "lang": "en", "orbit": None, "local": local,
                                     "side": True, "has": ["chat"], "actions": [
                                         {"event": "gr-select", "on": 'gr-menu[label="Actions for Plan"]',
                                          "init": {"detail": {"value": "junto"}}}]}), encoding="utf-8")
    run = subprocess.run([NODE, str(HERE / "screen_harness.js"), str(SCREEN), str(spec_path)], capture_output=True,
                         text=True, timeout=60, env={**os.environ, "TZ": "UTC"})
    got = json.loads(run.stdout)
    assert ("junto", "Open beside the chat") in items(got["page"])
    assert got["steps"][0]["calls"] == [["go", "/v1/chat#panel/mi%20plan%20%232.html"]]


@pytest.mark.parametrize(("side", "has"), [(False, ("chat",)), (True, ())])
def test_without_a_side_region_or_chat_the_menus_are_as_they_were(tmp_path, side, has):
    listed = draw(tmp_path, side=side, has=has)
    assert all(value != "junto" for value, _ in items(listed["page"]))
    canvas = draw(tmp_path, view="canvas/ventas.html", side=side, has=has, actions=[{"wait": 1, "look": True}])
    assert all(value != "junto" for value, _ in items(canvas["steps"][0]["end"]))
