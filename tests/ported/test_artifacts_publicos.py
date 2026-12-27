"""The loose file's `/p/` registry is retired (S-033).

A loose file goes public as a folder artifact: the panel folds it first
(`/artifacts/<name>/fold`, the plugin's http_routes.py) and the folder
takes its one public/private choice. An old `/p/<link>` answers with a 302
to the folder artifact of that name (nix-publish).
The migration folds every loose file once and reads the old links one last
time (tests/test_artifact_migration_v2.py).
"""

import pytest

from backend.adapters.files import loose_files as artifacts
from backend import tools as lienzo
from backend import engine


@pytest.mark.parametrize("name", ["ENLACE", "enlaces", "publicar", "despublicar", "publico", "PublishRefused",
                                  "_guardar_enlaces"])
def test_the_link_registry_is_gone(name):
    assert not hasattr(artifacts, name)


def test_borrar_takes_no_registry(tmp_path):
    (tmp_path / "a.html").write_text("<p>a</p>")
    assert artifacts.borrar(tmp_path, "a.html") is True
    assert not (tmp_path / "a.html").exists()
    assert artifacts.borrar(tmp_path, "a.html") is False


def test_no_module_keeps_a_links_path():
    assert not hasattr(engine.Engine, "PUBLICADOS_PATH")
    assert "publicados" not in lienzo.ejecutar.__code__.co_varnames
    assert "publicados" not in lienzo.llamar.__code__.co_varnames
