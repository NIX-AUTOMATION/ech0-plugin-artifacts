"""Every folder artifact keeps its own git (Hector, 18-dic-2026): at start, a folder artifact with no `.git` gets its
history (Engine.sweep_history), once migration v2 is finished; a store package and a folder that is no artifact are
left alone."""

from __future__ import annotations

import json

import pytest
from dulwich.repo import Repo

from backend.adapters import migration
from backend.engine import HISTORY_START, Engine

from ..delete.test_delete import FakePeers


@pytest.fixture
def engine(tmp_path):
    made = Engine(tmp_path, FakePeers(), lambda kind, text: None)
    made.ARTEFACTOS.mkdir(parents=True)
    yield made
    made.close()


def _finished(engine) -> None:
    record = engine.RAIZ / migration.WORK / migration.V2 / migration.RECORD
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({"version": 2, "status": "finished"}))


def _artifact(engine, slug: str) -> None:
    folder = engine.ARTEFACTOS / slug
    folder.mkdir()
    (folder / "artifact.json").write_text(json.dumps({"name": slug, "title": slug}))
    (folder / "index.html").write_text("<h1>hola</h1>")


def _messages(folder) -> list[str]:
    repo = Repo(str(folder))
    try:
        return [e.commit.message.decode() for e in repo.get_walker()]
    finally:
        repo.close()


def test_a_folder_artifact_with_no_git_gets_its_history_at_start(engine):
    _finished(engine)
    _artifact(engine, "hecho-a-mano")
    (engine.ARTEFACTOS / "no-es-artifact").mkdir()
    engine.sweep_history()
    assert _messages(engine.ARTEFACTOS / "hecho-a-mano") == [HISTORY_START]
    assert not (engine.ARTEFACTOS / "no-es-artifact" / ".git").exists()
    engine.sweep_history()  # once: a second start adds nothing
    assert _messages(engine.ARTEFACTOS / "hecho-a-mano") == [HISTORY_START]


def test_nothing_is_touched_before_the_migration_is_finished(engine):
    _artifact(engine, "esperando")
    engine.sweep_history()
    assert not (engine.ARTEFACTOS / "esperando" / ".git").exists()


def test_a_store_package_is_left_as_the_store_made_it(engine):
    _finished(engine)
    _artifact(engine, "de-la-tienda")
    record = engine.RAIZ / "plugins" / "de-la-tienda" / "install.json"
    record.parent.mkdir(parents=True)
    record.write_text("{}")
    engine.sweep_history()
    assert not (engine.ARTEFACTOS / "de-la-tienda" / ".git").exists()
