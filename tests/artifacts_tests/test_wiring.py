"""The ports of artifacts: plugin.py connects the adapters before anything runs, a module used on its own connects the
real ones on first use, and every name a feature reaches a port by is bound."""

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from backend import plugin, wiring
from backend.adapters import file_ports
from backend.features.visibility import handler as visibility
from backend.lib import unconnected as unconnected_module
from artifacts_tests.fakes import FakeArtifactRepository

PLUGIN = Path(wiring.__file__).resolve().parents[1]
SDK = PLUGIN.parents[1] / "sdk" / "python"
FEATURES = Path(wiring.__file__).resolve().parent / "features"


def test_a_process_that_only_imports_a_feature_connects_the_real_adapters_on_first_use(tmp_path):
    code = ("from backend import wiring\n"
            "from backend.features.visibility import handler\n"
            "assert wiring._connected is None\n"
            f"print(handler.is_publishable(__import__('pathlib').Path({str(tmp_path)!r}), 'board'), "
            "wiring._connected is not None)\n")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(PLUGIN), str(SDK)])}
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=tmp_path, env=env)
    assert (done.returncode, done.stdout.strip()) == (0, "False True"), done.stderr[-800:]


def test_connecting_its_own_overrides_the_default(monkeypatch, tmp_path):
    fake = FakeArtifactRepository()
    fake.create(tmp_path, "board", "My board")
    handed = file_ports()
    monkeypatch.setattr(wiring, "_connected", None)
    monkeypatch.setattr(visibility, "repo", handed.repository)
    wiring.connect(type("Ports", (), {**{n: getattr(handed, n) for n in handed.__dataclass_fields__}, "repository": fake})())
    try:
        assert visibility.is_publishable(tmp_path, "board")
    finally:
        wiring.connect(handed)
    assert visibility.repo is handed.repository


def test_with_no_default_a_port_used_before_anything_connected_says_so(monkeypatch, tmp_path):
    monkeypatch.setattr(visibility, "repo", unconnected_module.unconnected("artifacts", "repo", lambda: visibility.repo))
    monkeypatch.setitem(unconnected_module._defaults, "artifacts", lambda: None)
    with pytest.raises(RuntimeError, match="hands the ports in"):
        visibility.is_publishable(tmp_path, "board")


def test_the_plugin_connects_the_adapters_before_anything_runs():
    text = Path(plugin.__file__).read_text(encoding="utf-8")
    assert "wiring.connect(file_ports(), store_pages=self.pages)" in text
    assert text.index("wiring.connect(file_ports(), store_pages=self.pages)") < text.index("Engine(")


def _seams(folder=None) -> dict[str, set[str]]:
    """{feature module (its path under features/): the names it declares a port by (`name: Port = unconnected(...)`)}."""
    found = {}
    folder = folder or FEATURES
    for path in sorted(folder.rglob("*.py")):
        if path.name.startswith("test_"):
            continue
        names = {n.target.id for n in ast.parse(path.read_text(encoding="utf-8")).body if isinstance(n, ast.AnnAssign)
                 and isinstance(n.value, ast.Call) and ast.unparse(n.value.func) == "unconnected"}
        if names:
            found[path.relative_to(folder).with_suffix("").as_posix()] = names
    return found


def test_connecting_binds_every_name_a_feature_declares_a_port_by():
    import importlib

    wiring.connect(file_ports())
    seams = _seams()
    assert seams
    unbound = []
    for module, names in seams.items():
        loaded = importlib.import_module("backend.features." + module.replace("/", "."))
        unbound += [f"{module}.{name}" for name in sorted(names)
                    if type(getattr(loaded, name)).__name__ == "_Unconnected"]
    assert unbound == [], "a feature declares a port that wiring.connect does not bind"


def test_the_canvas_tools_use_the_ports_wiring_hands_them(monkeypatch, tmp_path):
    from backend import tools

    fake = FakeArtifactRepository()
    fake.create(tmp_path, "board", "My board")
    handed = file_ports()
    wiring.connect(type("Ports", (), {**{n: getattr(handed, n) for n in handed.__dataclass_fields__}, "repository": fake})())
    try:
        listed = json.loads(tools.ejecutar("artifacts", {"action": "list"}, tmp_path, tmp_path / "canvas.json")
                            .content[0].text)
        assert [row["name"] for row in listed] == ["board"]
        made = tools.ejecutar("artifacts_create", {"name": "second", "title": "Second"}, tmp_path,
                              tmp_path / "canvas.json", held=lambda name: False)
        assert not made.is_error and fake.is_folder(tmp_path, "second") and not (tmp_path / "second").exists()
    finally:
        wiring.connect(handed)


def test_with_no_store_pages_connected_a_name_with_an_install_record_is_refused(monkeypatch, tmp_path):
    # Without nix-marketplace's answer a store package is never served as the owner's.
    from backend.adapters import store_pages
    from ech0_plugin.platform import paths

    monkeypatch.setattr(paths, "home", lambda: tmp_path)
    (tmp_path / "plugins" / "habit-tracker").mkdir(parents=True)
    (tmp_path / "plugins" / "habit-tracker" / "install.json").write_text("{}")
    pages = store_pages.RecordsOnly()
    assert pages.is_store_installed("habit-tracker") and pages.page_refusal("habit-tracker")
    assert not pages.is_store_installed("board") and pages.page_refusal("board") is None
    assert pages.page_csp("board") is None and "default-src 'none'" in pages.page_csp("habit-tracker")
    assert pages.is_store_installed("../x") and pages.is_store_installed("")
