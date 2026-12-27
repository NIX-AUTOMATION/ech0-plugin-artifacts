"""The contract of each port: the same cases against its in-memory fake (tests/fixtures/artifacts_fakes.py, which the use
cases' unit tests use) and its real adapter, so the fake cannot drift from what the adapter does."""

from __future__ import annotations

import pytest

from backend.adapters import repository
from backend.adapters.files import canvas
from backend.adapters.files import loose_files
from backend.domain.model import Located, NewArtifact, Version
from artifacts_tests.fakes import FakeArtifactRepository, FakeCanvasFile, FakeLooseFiles

PAGE = [{"path": "index.html", "content": "<p>hi</p>"}]


class _RealRepository:
    """The real repository over a temp folder: the fake keeps its own state, so only the folder the calls name differs."""

    def __init__(self, folder):
        self.folder = folder

    def __getattr__(self, name):
        function = getattr(repository, name)
        return lambda root, *args, **kwargs: function(self.folder, *args, **kwargs)

    def add_loose(self, name, data=b""):
        (self.folder / name).write_bytes(data)


@pytest.fixture(params=["fake", "real"])
def repo(request, tmp_path):
    return FakeArtifactRepository() if request.param == "fake" else _RealRepository(tmp_path)


def test_contract_repository_creates_a_folder_artifact(repo, tmp_path):
    assert repo.is_folder(tmp_path, "board") is False and repo.locate(tmp_path, "board") is None
    made = repo.create(tmp_path, "board", "My board")
    assert isinstance(made, NewArtifact) and (made.name, made.title) == ("board", "My board")
    assert repo.is_folder(tmp_path, "board") is True and repo.has_entry_page(tmp_path, "board") is True
    assert repo.locate(tmp_path, "board") == Located("folder", "board")
    assert [(a.name, a.kind, a.title) for a in repo.list_all(tmp_path)] == [("board", "folder", "My board")]
    assert repo.entry_file(tmp_path, "board").name == "index.html"


def test_contract_repository_refuses_a_name_taken_or_bad(repo, tmp_path):
    repo.create(tmp_path, "board", "My board")
    with pytest.raises(ValueError, match="already exists"):
        repo.create(tmp_path, "board", "again")
    with pytest.raises(ValueError):
        repo.create(tmp_path, "Bad Name", "x")


def test_contract_repository_keeps_a_history_newest_first(repo, tmp_path):
    first = repo.create(tmp_path, "board", "My board")
    sha = repo.write(tmp_path, "board", PAGE, "second")
    assert sha is not None and sha != first.sha
    assert repo.write(tmp_path, "board", PAGE, "same again") is None  # nothing changed, no commit
    history = repo.history(tmp_path, "board")
    assert all(isinstance(v, Version) for v in history)
    assert [v.sha for v in history] == [sha, first.sha] and history[0].message == "second"
    assert [v.sha for v in repo.history(tmp_path, "board", 1)] == [sha]
    for call in (lambda: repo.write(tmp_path, "ghost", PAGE, "m"), lambda: repo.history(tmp_path, "ghost")):
        with pytest.raises(ValueError, match="no folder artifact called 'ghost'"):
            call()


def test_contract_repository_lists_and_removes_both_kinds(repo, tmp_path):
    repo.create(tmp_path, "board", "My board")
    repo.add_loose("note.html", b"<p>x</p>")
    assert [(a.name, a.kind) for a in repo.list_all(tmp_path)] == [("note.html", "file"), ("board", "folder")]
    assert repo.locate(tmp_path, "note.html") == Located("file", "note.html")
    assert repo.remove(tmp_path, Located("folder", "board")) is True and repo.is_folder(tmp_path, "board") is False
    assert repo.delete_named(tmp_path, "note.html") is True and repo.delete_named(tmp_path, "note.html") is False
    assert repo.list_all(tmp_path) == []


@pytest.fixture(params=["fake", "real"])
def canvas_file(request):
    return FakeCanvasFile() if request.param == "fake" else canvas


def test_contract_canvas_file(canvas_file, tmp_path):
    path = tmp_path / "canvas.json"
    assert canvas_file.leer_mostrar(path) == {}
    canvas_file.pedir_mostrar(path, "report.html")
    assert canvas_file.leer_mostrar(path)["show"] == "report.html" and canvas_file.leer_mostrar(path)["at"] > 0
    canvas_file.pedir_mostrar(path, "board")
    assert canvas_file.leer_mostrar(path)["show"] == "board"


@pytest.fixture(params=["fake", "real"])
def loose(request, tmp_path):
    """The loose files over `tmp_path / "art"`: a page, and a link out of the folder (to a file next to it)."""
    folder = tmp_path / "art"
    folder.mkdir()
    if request.param == "fake":
        return FakeLooseFiles({"note.html", "link-out.html", "link-in.html"}, outside={"link-out.html"},
                              into={"link-in.html": "pkg"}), folder
    (folder / "note.html").write_text("<p>hi</p>")
    (tmp_path / "secret.txt").write_text("no")
    (folder / "link-out.html").symlink_to(tmp_path / "secret.txt")
    (folder / "pkg").mkdir()
    (folder / "pkg" / "index.html").write_text("<p>pkg</p>")
    (folder / "link-in.html").symlink_to(folder / "pkg" / "index.html")
    return loose_files, folder


def test_contract_loose_files_serve_only_what_stays_in_the_folder(loose):
    files, folder = loose
    assert files.resolver(folder, "note.html") == folder / "note.html" and files.resolver(folder, "gone.html") is None
    assert files.stays_inside(folder, files.resolver(folder, "note.html"))
    assert files.resolver(folder, "link-out.html") == folder / "link-out.html"  # it resolves; the folder test refuses it
    assert not files.stays_inside(folder, files.resolver(folder, "link-out.html"))
    assert not files.stays_inside(folder, folder)
    assert files.top_folder(folder, files.resolver(folder, "note.html")) is None
    assert files.top_folder(folder, files.resolver(folder, "link-in.html")) == "pkg"  # a link into a folder artifact
    assert files.top_folder(folder, files.resolver(folder, "link-out.html")) is None
