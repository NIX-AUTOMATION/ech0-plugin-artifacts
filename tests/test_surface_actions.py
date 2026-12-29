"""The AI's actions on Artefactos beside the chat (surfaces.json, plan-panel-ia step 5), all read-only: «buscar» keeps
what the search bar keeps, «grupo» opens a group and «abrir» one artifact's view, each drawn again in the same frame.
Drawn by the real screen script outside a browser (tests/screen_harness.js)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
NODE = shutil.which("node")
LOCAL = {"artifacts": [
    {"name": "ventas.html", "title": "Ventas", "kind": "file", "public": False, "modified": 1700000000},
    {"name": "tienda", "title": "Tienda de Ana", "kind": "folder", "public": False, "modified": 1700000000, "group": "g1"},
], "groups": [{"id": "g1", "name": "Diseño", "count": 1}], "apps": []}

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed here")


def run(tmp_path, actions, *, lang="es") -> dict:
    spec = {"screen": "artifacts", "view": "", "lang": lang, "orbit": None, "local": LOCAL, "inSide": True,
            "actions": list(actions)}
    path = tmp_path / "spec-surface.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    got = subprocess.run([NODE, str(HERE / "screen_harness.js"), str(ROOT / "ui" / "screen.js"), str(path)],
                         capture_output=True, text=True, timeout=60, env={**os.environ, "TZ": "UTC"})
    assert got.returncode == 0, got.stderr
    return json.loads(got.stdout)


def words(node) -> str:
    """Its text and its attributes (a row's title is its heading)."""
    return json.dumps(node, ensure_ascii=False)


def test_every_declared_action_is_registered_and_none_changes_anything():
    surface = json.loads((ROOT / "surfaces.json").read_text(encoding="utf-8"))["artifacts"]
    ids = [a["id"] for a in surface["actions"]]
    assert ids == ["buscar", "grupo", "abrir"]
    assert not any(a.get("changes") for a in surface["actions"])
    assert [p["view"] for p in surface["places"]] == ["", "pantalla"]
    script = (ROOT / "ui" / "screen.js").read_text(encoding="utf-8")
    assert all(f"async {i}(" in script for i in ids)


def test_buscar_keeps_only_what_matches(tmp_path):
    got = run(tmp_path, [{"ai": "buscar", "input": {"texto": "ventas"}}])
    assert got["steps"][0]["result"] == {"done": "Buscando «ventas»."}
    shown = words(got["final"])
    assert "Ventas" in shown and "Tienda de Ana" not in shown


def test_grupo_opens_the_group_by_its_name_without_accents(tmp_path):
    got = run(tmp_path, [{"ai": "grupo", "input": {"grupo": "diseno"}}])
    assert got["steps"][0]["result"] == {"done": "Grupo «Diseño»."}
    assert "Tienda de Ana" in words(got["final"]) and "Ventas" not in words(got["final"])


def test_grupo_that_does_not_exist_says_which_there_are(tmp_path):
    got = run(tmp_path, [{"ai": "grupo", "input": {"grupo": "nada"}}])
    assert got["steps"][0]["result"] == {"failed": "No hay un grupo «nada». Hay: Diseño."}


def test_abrir_opens_the_artifact_by_its_title(tmp_path):
    got = run(tmp_path, [{"ai": "abrir", "input": {"nombre": "tienda de ana"}}], lang="en")
    assert got["steps"][0]["result"] == {"done": "“Tienda de Ana” open."}
    assert any(n == "s-canvas" for n in json.dumps(got["final"]).split('"'))


def test_abrir_an_unknown_one_fails(tmp_path):
    got = run(tmp_path, [{"ai": "abrir", "input": {"nombre": "nada"}}])
    assert got["steps"][0]["result"] == {"failed": "No hay un artefacto «nada»."}
