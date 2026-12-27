"""The typed model reads the store's dicts and gives each one back key for key, in the same order and with the same
values: the dicts are the wire format (the panel's listing, hashed in the route-matrix golden, and the tool answers),
so the model can never drift from it. And every class the domain declares is used by code that is not a test."""

import ast
import html
from pathlib import Path

import pytest

from backend.adapters.files import template
from backend.adapters.files import loose_files
from backend.adapters.git import store
from backend.domain import events, model, rules

BACKEND = Path(model.__file__).resolve().parents[1]  # plugins/artifacts/backend


def _same(d: dict, back: dict) -> None:
    assert list(back) == list(d) and back == d and repr(back) == repr(d)


def test_every_row_the_store_and_the_loose_files_make_comes_back_as_it_was(tmp_path):
    root = tmp_path / "artifacts"
    root.mkdir()
    (root / "report.html").write_text("<p>r</p>")
    (root / "data.json").write_text("{}")
    store.create(root, "board", "Board")
    store.create(root, "viewer", "Viewer")
    store.write(root, "viewer", [{"path": "index.html", "delete": True}, {"path": "readme.md", "content": "# hi"}], "viewer")
    store.create_bare(root, "bare", {"name": "bare", "title": "Bare"}, "bare")
    (root / "board" / "artifact.json").write_text("{not json")  # a manifest the listing reports as broken
    rows = loose_files.listar(root)
    assert {r["kind"] for r in rows} == {"file", "folder"} and any(r["manifest_error"] for r in rows if r["kind"] == "folder")
    for row in rows:
        _same(row, model.Artifact.from_dict(row).to_dict())
    for entry in store.history(root, "viewer", 10):
        _same(entry, model.Version.from_dict(entry).to_dict())
    made = store.create(root, "second", "Second")
    assert model.NewArtifact.from_dict(made).sha == made["sha"] and model.NewArtifact.from_dict(made).name == "second"


@pytest.mark.parametrize("row", [
    {"name": "a.html", "kind": "file", "size": 0, "modified": 0, "viewable": True},
    {"name": "ñ — año.html", "kind": "file", "size": 2**70, "modified": 1.5e9, "viewable": False},
    {"name": "x", "kind": "file", "size": None, "modified": None, "viewable": "yes"},   # nothing is coerced
    {"name": "f", "title": "", "kind": "folder", "runtime": "static", "size": 3, "modified": 1, "viewable": True,
     "manifest_error": None},
    {"name": "f", "title": "T", "kind": "folder", "runtime": None, "size": 3, "modified": 1.0, "viewable": False,
     "manifest_error": "the manifest cannot be read"},
    {"name": "f", "title": "T", "kind": "folder", "runtime": "node", "size": 3, "modified": 1, "viewable": True,
     "manifest_error": None, "address": "http://f.localhost/", "public": False, "presenting": True},   # what the panel adds
    {"name": "g.html", "kind": "file", "size": 1, "modified": 2, "viewable": True, "address": None},
], ids=["zero", "unicode and huge", "raw values", "empty title", "broken manifest", "with the panel's keys", "a file with an extra"])
def test_an_artifact_row_with_any_value_comes_back_exactly(row):
    _same(row, model.Artifact.from_dict(row).to_dict())


def test_a_version_keeps_what_the_log_gave():
    for entry in ({"sha": "a" * 40, "message": "", "time": 0}, {"sha": "b", "message": "ñ\n— x", "time": 1.5},
                  {"sha": "c", "message": None, "time": None}):
        _same(entry, model.Version.from_dict(entry).to_dict())


@pytest.mark.parametrize("title", ["T", "{x}", "{0} %s", "<script>alert(1)</script>", "ñ — año", "", "{{x}}", 'q"\'& amp'])
def test_the_template_renders_what_it_always_rendered(title):
    page = template._INDEX
    for lang in ("es", "en"):
        words = template.WORDS[lang]
        escaped = {key: html.escape(value) for key, value in words.items()}
        assert model.Template(page).render(title, words) == {"index.html": page.format(title=html.escape(title), **escaped)}
        assert template.render(title, lang) == model.Template(page).render(title, words)
        assert set(template.render(title, lang)) == set(template.FILES)
    assert template.render(title) == template.render(title, "es") == template.render(title, "fr")


def test_the_two_rules_the_use_cases_ask():
    assert rules.loose_file_showable(".PDF", loose_files.VISIBLES) and rules.loose_file_showable(".html", loose_files.VISIBLES)
    assert not rules.loose_file_showable(".txt", loose_files.VISIBLES) and not rules.loose_file_showable("", loose_files.VISIBLES)
    calls = []
    assert rules.addressable("ok-name", lambda: calls.append(1) or True) is True
    assert rules.addressable("Bad_Name", lambda: calls.append(2) or True) is False and calls == [1]  # not asked for a bad name
    assert rules.addressable(3, lambda: True) is False and rules.addressable("www", lambda: True) is False


def test_the_errors_carry_why():
    err = model.NotShowable("suffix", "a.txt", ".txt")
    assert (err.reason, err.name, err.suffix) == ("suffix", "a.txt", ".txt")
    assert model.NotShowable("no_entry_page", "x").suffix == ""
    assert model.Located("folder", "x") == model.Located("folder", "x") and model.Preview("s", None).redirect == "s"
    assert str(model.NameHeld("n")) == "n" and events.ArtifactDeleted("n").name == "n"


def _classes() -> dict[str, Path]:
    found = {}
    for path in (BACKEND / "domain").glob("*.py"):
        if not path.name.startswith("test_"):
            for node in ast.parse(path.read_text(encoding="utf-8")).body:
                if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                    found[node.name] = path
    return found


def test_every_class_of_the_domain_is_used_by_code_that_is_not_a_test():
    classes = _classes()
    used: set[str] = set()
    # 2.0.0: the model and every use of it live in the plugin's own backend.
    assert classes, "no class read: the domain folder moved"
    for path in BACKEND.rglob("*.py"):
        if path.name.startswith("test_") or path.name == "conftest.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        # A class naming itself (`cls(...)`, `-> "Artifact"`) is not a use of it.
        own = {id(n): c.name for c in ast.walk(tree) if isinstance(c, ast.ClassDef) and classes.get(c.name) == path
               for n in ast.walk(c)}
        for node in ast.walk(tree):
            name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else None
            if name in classes and own.get(id(node)) != name:
                used.add(name)
    assert sorted(set(classes) - used) == []
