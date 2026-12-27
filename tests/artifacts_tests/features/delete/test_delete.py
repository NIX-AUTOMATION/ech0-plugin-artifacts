"""delete: what an artifact leaves behind when it goes.

The owner's delete (`artifacts.delete`, `POST /artifacts/<name>/delete` behind Entrada) announces `ArtifactDeleted` on
the plugin's bus, and the engine reacts: it drops the artifact's power approval and its place in the owner's order, and
nix-publish is told to forget its public or private choice, so that a new artifact of the same name starts private and
manual. A deleted artifact that stayed in those registries would hand its state to whoever creates the name next, with
no review.

The agent's `artifacts_delete` announces nothing: it never dropped them (the start's sweep does), so the same name
stays held until then (the create tool refuses it).
"""

from __future__ import annotations

import json

import pytest

from backend import tools as lienzo
from backend.contract_v1 import handler as contract_v1
from backend.domain.events import ArtifactDeleted
from backend.engine import Engine
from backend.features.create import handler as create
from backend.features.delete import handler
from backend.http_routes import Routes, Who
from backend.application.approvals import approvals_of
from backend.lib.bus import bus

DIGEST = "a" * 64  # an approval is a SHA-256 digest


class FakePeers:
    """nix-publish, nix-entry and nix-account as the engine reads them, recorded."""

    def __init__(self) -> None:
        self.forgotten: list[str] = []
        self.public: set[str] = set()
        self.held: set[str] = set()

    def owner_slug(self):
        return None

    def apps_allowed(self):
        return False

    def forget(self, names):
        self.forgotten.extend(names)
        self.public.difference_update(names)
        self.held.update(names)
        return True

    def forget_visible(self, name=None):
        pass

    def holds_entry(self, name):
        return name in self.held

    def is_public(self, name):
        return name in self.public

    def decorate(self, names):
        return {n: {"public": n in self.public} for n in names}

    def panel_origins(self):
        return []

    def web_zone(self):
        return None


@pytest.fixture
def engine(tmp_path):
    peers = FakePeers()
    made = Engine(tmp_path, peers, lambda kind, text: None)
    made.ARTEFACTOS.mkdir(parents=True)
    yield made
    made.close()


def _made_and_approved(engine, name="board"):
    create.create_artifact(engine.ARTEFACTOS, name, "Board")
    approvals_of(engine.APPROVALS).approve(name, DIGEST)
    engine.peers.public.add(name)
    assert approvals_of(engine.APPROVALS).digest_of(name) == DIGEST


def _ops(engine):
    return contract_v1.provider(engine)


def test_the_owners_delete_clears_the_approval_and_the_order(engine):
    _made_and_approved(engine)
    assert _ops(engine)["artifacts.delete"](name="board") == {"ok": True}
    assert not (engine.ARTEFACTOS / "board").exists()
    assert approvals_of(engine.APPROVALS).digest_of("board") is None


def test_an_artifact_made_again_under_the_name_starts_manual(engine):
    _made_and_approved(engine)
    _ops(engine)["artifacts.delete"](name="board")
    create.create_artifact(engine.ARTEFACTOS, "board", "Another board")
    assert approvals_of(engine.APPROVALS).digest_of("board") is None


def test_a_loose_file_delete_clears_the_approval_too(engine):
    (engine.ARTEFACTOS / "otro.html").write_text("<p>x</p>")
    approvals_of(engine.APPROVALS).approve("otro.html", DIGEST)
    _ops(engine)["artifacts.delete"](name="otro.html")
    assert approvals_of(engine.APPROVALS).digest_of("otro.html") is None


def test_a_name_with_nothing_to_delete_is_missing_and_drops_nothing(engine):
    approvals_of(engine.APPROVALS).approve("ghost", DIGEST)
    with pytest.raises(LookupError):
        _ops(engine)["artifacts.delete"](name="ghost")
    assert approvals_of(engine.APPROVALS).digest_of("ghost") == DIGEST


def test_the_engine_subscribes_to_the_deletion(engine):
    """Without this subscription the delete would leave the approval as it was."""
    assert engine._drop_deleted in bus._subscribers[ArtifactDeleted]


def test_a_delete_with_no_subscriber_leaves_the_approval_and_this_test_would_say_so(engine):
    _made_and_approved(engine)
    engine.close()
    try:
        _ops(engine)["artifacts.delete"](name="board")
    finally:
        engine._unsubscribe = bus.subscribe(ArtifactDeleted, engine._drop_deleted)
    assert approvals_of(engine.APPROVALS).digest_of("board") == DIGEST


def test_the_subscribers_run_after_the_file_is_gone(engine):
    seen = []
    create.create_artifact(engine.ARTEFACTOS, "board", "Board")
    off = bus.subscribe(ArtifactDeleted, lambda e: seen.append((e.name, (engine.ARTEFACTOS / "board").exists())))
    try:
        assert handler.delete_from_panel(engine.ARTEFACTOS, "board") is True
        handler.announce_deletion("board")
    finally:
        off()
    assert seen == [("board", False)]


def test_a_registry_that_cannot_be_written_raises_to_the_caller(engine, monkeypatch):
    """The approvals' file failing (the disk is full) is not "no pude": the file is gone either way and the exception
    goes out, as when the panel called the registries itself."""
    create.create_artifact(engine.ARTEFACTOS, "board", "Board")

    def full(names):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(engine, "_drop_deleted", lambda event: full([event.name]))
    engine.close()
    engine._unsubscribe = bus.subscribe(ArtifactDeleted, engine._drop_deleted)
    with pytest.raises(OSError, match="No space left"):
        _ops(engine)["artifacts.delete"](name="board")
    assert not (engine.ARTEFACTOS / "board").exists()


class _Request:
    def __init__(self, method, path, body=b""):
        self.method, self.path, self.body = method, path, body
        self.headers = {"host": "127.0.0.1:8766"}

    def header(self, name, default=None):
        return self.headers.get(name.lower(), default)

    def json(self):
        return json.loads(self.body) if self.body else None


def _routes(engine, who):
    routes = Routes(_ops(engine), engine, requester=lambda headers: None)
    routes.who = lambda request: who
    return routes


def test_a_delete_that_fails_to_remove_is_still_a_500_with_no_pude(engine, monkeypatch):
    from backend.adapters.files import loose_files

    monkeypatch.setattr(loose_files, "borrar", lambda folder, name: (_ for _ in ()).throw(OSError("disk says no")))
    (engine.ARTEFACTOS / "otro.html").write_text("x")
    owner = Who({"who": "owner", "via": "panel", "click": True})
    status, _, body = _routes(engine, owner).handle(_Request("POST", "/artifacts/otro.html/delete"))
    assert status == 500 and json.loads(body) == {"error": "no pude: disk says no"}


@pytest.mark.parametrize("name", ["informe.html", "board", "nope"])
def test_a_non_owner_gets_the_owners_refusal_and_nothing_goes(engine, name):
    create.create_artifact(engine.ARTEFACTOS, "board", "Board")
    (engine.ARTEFACTOS / "informe.html").write_text("x")
    before = sorted(p.name for p in engine.ARTEFACTOS.iterdir())
    visitor = Who({"who": "outside", "via": "panel"})
    status, _, _ = _routes(engine, visitor).handle(_Request("POST", f"/artifacts/{name}/delete"))
    assert status == 403
    assert sorted(p.name for p in engine.ARTEFACTOS.iterdir()) == before
    fold, _, _ = _routes(engine, visitor).handle(_Request("POST", "/artifacts/informe.html/fold"))
    assert fold == status


def test_a_request_entrada_did_not_forward_is_missing(engine):
    create.create_artifact(engine.ARTEFACTOS, "board", "Board")
    routes = Routes(_ops(engine), engine, requester=lambda headers: None)
    status, _, _ = routes.handle(_Request("POST", "/artifacts/board/delete"))
    assert status == 404 and (engine.ARTEFACTOS / "board").exists()


def test_the_owner_deletes_both_kinds(engine):
    create.create_artifact(engine.ARTEFACTOS, "board", "Board")
    (engine.ARTEFACTOS / "informe.html").write_text("x")
    owner = Who({"who": "owner", "via": "panel", "click": True})
    for name in ("informe.html", "board"):
        status, _, body = _routes(engine, owner).handle(_Request("POST", f"/artifacts/{name}/delete"))
        assert status == 200 and json.loads(body) == {"ok": True}
        assert not (engine.ARTEFACTOS / name).exists()


def test_the_agents_delete_publishes_nothing_and_keeps_the_name_held(engine):
    create.create_artifact(engine.ARTEFACTOS, "board", "Board")
    engine.peers.held.add("board")  # nix-publish still holds its entry until the start's sweep
    seen = []
    off = bus.subscribe(ArtifactDeleted, seen.append)
    try:
        done = lienzo.ejecutar("artifacts_delete", {"name": "board"}, engine.ARTEFACTOS, engine.CANVAS_PATH,
                               held=engine.peers.holds_entry)
    finally:
        off()
    assert not done.is_error and seen == []
    again = lienzo.ejecutar("artifacts_create", {"name": "board", "title": "T"}, engine.ARTEFACTOS, engine.CANVAS_PATH,
                            held=engine.peers.holds_entry)
    assert again.is_error
