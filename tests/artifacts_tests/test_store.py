"""The artifact store: one folder per artifact, versioned with in-app git.

Every test runs with no `git` binary on PATH and with `subprocess.Popen`
made to raise: the store has to do all of its git through dulwich, in
Python. HOME points at an empty folder, so the user's own git config is
never read unless a test writes one on purpose.
"""

import json
import os
import re
import shutil
import subprocess
import unicodedata
from html.parser import HTMLParser
from pathlib import Path

import pytest
from dulwich.repo import Repo

from backend.adapters.git import store as artifact_store
from backend.adapters.files import template as artifact_template


@pytest.fixture(autouse=True)
def no_git(tmp_path, monkeypatch):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    assert shutil.which("git") is None

    def refuse(*args, **kwargs):
        raise AssertionError(f"the store started a process: {args!r}")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    return home


@pytest.fixture
def root(tmp_path):
    return tmp_path / "artifacts"


def commits(folder):
    return [e.commit for e in Repo(str(folder)).get_walker()]


def made(root, slug="demo", title="Demo"):
    artifact_store.create(root, slug, title)
    return root / slug


# ── create ──────────────────────────────────────────────────────────────────


def test_create_yields_template_manifest_repo_and_one_commit(root):
    result = artifact_store.create(root, "demo", "My demo")
    folder = root / "demo"
    assert result["name"] == "demo"
    # 2.12.0: the template's Graphite switch is on, following ECH0's latest.
    assert json.loads((folder / "artifact.json").read_text()) == {
        "name": "demo", "title": "My demo", "graphite": {"use": True, "version": "latest"}}
    for path, content in artifact_template.render("My demo").items():
        assert (folder / path).read_bytes() == content.encode()
    assert (folder / ".git").is_dir()
    log = commits(folder)
    assert len(log) == 1
    assert log[0].message == b"Create demo from the ECH0 template"
    assert log[0].author == b"ECH0 <ech0@localhost>"
    assert log[0].committer == b"ECH0 <ech0@localhost>"
    assert result["sha"] == log[0].id.decode()
    # Everything created is committed: the index holds the template and the manifest.
    assert sorted(p.decode() for p in Repo(str(folder)).open_index()) == sorted(
        [*artifact_template.render("My demo"), "artifact.json"]
    )


@pytest.mark.parametrize(
    "slug, ok",
    [
        ("a", True),
        ("a" * 63, True),
        ("a1-b2", True),
        ("a" * 64, False),
        ("-a", False),
        ("a-", False),
        ("a--b", False),
        ("A", False),
        ("a.b", False),
        ("a_b", False),
        ("", False),
        ("a/b", False),
    ],
)
def test_slug_is_a_dns_label_without_double_dash(root, slug, ok):
    assert bool(artifact_store.SLUG.match(slug)) is ok
    if ok:
        artifact_store.create(root, slug, "T")
        assert (root / slug / "artifact.json").is_file()
    else:
        with pytest.raises(ValueError):
            artifact_store.create(root, slug, "T")
        assert not root.exists() or list(root.iterdir()) == []


@pytest.mark.parametrize("title", ["", "x" * 81, "a\nb", "a\x00b", 7, None])
def test_create_refuses_a_bad_title(root, title):
    with pytest.raises(ValueError):
        artifact_store.create(root, "demo", title)
    assert not (root / "demo").exists()


def test_create_takes_an_80_char_title(root):
    artifact_store.create(root, "demo", "x" * 80)
    assert json.loads((root / "demo" / "artifact.json").read_text())["title"] == "x" * 80


def test_create_refuses_an_existing_path(root):
    made(root)
    before = commits(root / "demo")
    with pytest.raises(ValueError):
        artifact_store.create(root, "demo", "Again")
    assert commits(root / "demo") == before
    (root / "loose").write_text("x")
    with pytest.raises(ValueError):
        artifact_store.create(root, "loose", "T")
    assert (root / "loose").read_text() == "x"


def test_create_refuses_a_symlink_in_place(root, tmp_path):
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "demo").symlink_to(outside)
    with pytest.raises(ValueError):
        artifact_store.create(root, "demo", "T")
    assert list(outside.iterdir()) == []


def test_create_failure_removes_only_its_own_folder(root, monkeypatch):
    root.mkdir()
    (root / "other.html").write_text("keep")

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(artifact_store.Repo, "init", boom)
    with pytest.raises(OSError):
        artifact_store.create(root, "demo", "T")
    assert not (root / "demo").exists()
    assert (root / "other.html").read_text() == "keep"


# ── write ───────────────────────────────────────────────────────────────────


def test_write_makes_exactly_one_commit_per_accepted_call(root):
    folder = made(root)
    sha = artifact_store.write(
        root, "demo",
        [{"path": "index.html", "content": "<h1>v2</h1>"}, {"path": "js/app.js", "content": "1"}],
        "Rewrite the page",
    )
    log = commits(folder)
    assert len(log) == 2
    assert sha == log[0].id.decode()
    assert log[0].message == b"Rewrite the page"
    assert (folder / "index.html").read_text() == "<h1>v2</h1>"
    assert (folder / "js" / "app.js").read_text() == "1"
    artifact_store.write(root, "demo", [{"path": "js/app.js", "delete": True}], "Drop the script")
    assert len(commits(folder)) == 3
    assert not (folder / "js" / "app.js").exists()
    assert b"js/app.js" not in list(Repo(str(folder)).open_index())


def test_write_that_changes_nothing_makes_no_commit(root):
    folder = made(root)
    same = (folder / "index.html").read_text()
    assert artifact_store.write(root, "demo", [{"path": "index.html", "content": same}], "Same") is None
    assert artifact_store.write(root, "demo", [{"path": "gone.txt", "delete": True}], "Nothing") is None
    assert len(commits(folder)) == 1


def test_write_stages_only_the_paths_it_touches(root):
    folder = made(root)
    (folder / "stray.txt").write_text("stray")
    original = (folder / "index.html").read_bytes()
    (folder / "index.html").write_text("edited by plain write")
    artifact_store.write(root, "demo", [{"path": "notes.txt", "content": "n"}], "Add notes")
    head = Repo(str(folder))
    index = list(head.open_index())
    assert b"stray.txt" not in index
    tree = head[head[head.head()].tree]
    blob = head[tree[b"index.html"][1]]
    assert blob.data == original


def test_write_bytes_are_committed_as_given(root, no_git):
    # A global core.autocrlf must not rewrite what the agent wrote.
    (no_git / ".gitconfig").write_text("[core]\n\tautocrlf = true\n")
    folder = made(root)
    artifact_store.write(root, "demo", [{"path": "a.txt", "content": "a\r\nb\r\n"}], "CRLF")
    repo = Repo(str(folder))
    tree = repo[repo[repo.head()].tree]
    assert repo[tree[b"a.txt"][1]].data == b"a\r\nb\r\n"


def test_history_lists_newest_first(root):
    made(root)
    artifact_store.write(root, "demo", [{"path": "a.txt", "content": "1"}], "First change")
    artifact_store.write(root, "demo", [{"path": "a.txt", "content": "2"}], "Second change")
    log = artifact_store.history(root, "demo")
    assert [c["message"] for c in log] == ["Second change", "First change", "Create demo from the ECH0 template"]
    assert all(len(c["sha"]) == 40 and isinstance(c["time"], int) for c in log)
    assert [c["message"] for c in artifact_store.history(root, "demo", limit=1)] == ["Second change"]


@pytest.mark.parametrize("limit", [0, 101, -1, True, "5", 1.5])
def test_history_refuses_a_bad_limit(root, limit):
    made(root)
    with pytest.raises(ValueError):
        artifact_store.history(root, "demo", limit=limit)


def test_history_takes_the_limit_bounds(root):
    made(root)
    assert len(artifact_store.history(root, "demo", limit=100)) == 1
    assert len(artifact_store.history(root, "demo", limit=1)) == 1


@pytest.mark.parametrize("where", ["home", "repo"])
def test_gpgsign_config_still_commits(root, no_git, where):
    # Mutant `sign=False` -> `sign=None`: dulwich then reads commit.gpgsign
    # and fails with "No GPG vendor available".
    hostile = "[commit]\n\tgpgsign = true\n[user]\n\tname = Someone\n\temail = me@example.com\n"
    if where == "home":
        (no_git / ".gitconfig").write_text(hostile)
    folder = made(root)
    if where == "repo":
        with open(folder / ".git" / "config", "a") as f:
            f.write(hostile)
    artifact_store.write(root, "demo", [{"path": "a.txt", "content": "1"}], "Signed?")
    log = commits(folder)
    assert len(log) == 2 and log[0].gpgsig is None
    assert log[0].author == b"ECH0 <ech0@localhost>"


def test_create_ignores_the_home_default_branch(root, no_git):
    # Mutant: `Repo.init` without `default_branch` takes init.defaultBranch
    # from HOME and the first commit lands on `trunk`.
    (no_git / ".gitconfig").write_text("[init]\n\tdefaultBranch = trunk\n")
    folder = made(root)
    assert (folder / ".git" / "HEAD").read_bytes() == b"ref: refs/heads/main\n"
    assert (folder / ".git" / "refs" / "heads" / "main").is_file()


def _hostile_home(home):
    (home / ".gitconfig").write_text(
        "[init]\n\tdefaultBranch = trunk\n[commit]\n\tgpgsign = true\n[format]\n\tsignoff = true\n"
        "[core]\n\tautocrlf = true\n\thooksPath = /nonexistent\n"
    )


def test_import_folder_without_git_commits_every_file(tmp_path, no_git):
    _hostile_home(no_git)
    folder = tmp_path / "src"
    (folder / "sub").mkdir(parents=True)
    (folder / "index.html").write_bytes(b"<p>a\r\nb</p>")
    (folder / ".env.example").write_bytes(b"X=1\n")
    (folder / "sub" / "deep.js").write_bytes(b"x\n")
    (folder / ".gitignore").write_bytes(b"sub/\n")
    manifest = {"name": "src", "title": "Src"}
    sha = artifact_store.import_folder(folder, manifest, "Import Src")
    repo = Repo(str(folder))
    assert (folder / ".git" / "HEAD").read_bytes() == b"ref: refs/heads/main\n"
    assert repo.head().decode() == sha
    log = commits(folder)
    assert [c.message for c in log] == [b"Import Src"] and log[0].gpgsig is None
    assert log[0].author == b"ECH0 <ech0@localhost>"
    assert sorted(p.decode() for p in repo.open_index()) == [
        ".env.example", ".gitignore", "artifact.json", "index.html", "sub/deep.js"]
    assert json.loads((folder / "artifact.json").read_text()) == manifest
    blob = repo[repo[repo.head()].tree].lookup_path(repo.object_store.__getitem__, b"index.html")[1]
    assert repo[blob].data == b"<p>a\r\nb</p>"


def test_import_folder_keeps_a_valid_manifest(tmp_path):
    folder = tmp_path / "src"
    folder.mkdir()
    (folder / "artifact.json").write_bytes(b'{"name": "src", "title": "Mine"}')
    artifact_store.import_folder(folder, {"name": "src", "title": "Other"}, "Import Src")
    assert (folder / "artifact.json").read_bytes() == b'{"name": "src", "title": "Mine"}'


def _git_source(tmp_path):
    folder = tmp_path / "src"
    folder.mkdir()
    (folder / "a.txt").write_bytes(b"one\n")
    repo = Repo.init(str(folder), default_branch=b"main")
    repo.hooks.clear()
    repo.get_worktree().stage(["a.txt"])
    first = repo.get_worktree().commit(message=b"First", author=b"Me <me@x>", committer=b"Me <me@x>",
                                       no_verify=True, sign=False, config=repo.get_config())
    with open(folder / ".git" / "config", "a") as f:
        f.write("[commit]\n\tgpgsign = true\n")
    hook = folder / ".git" / "hooks" / "post-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\ntouch ran\n")
    hook.chmod(0o755)
    return folder, first


def test_import_folder_with_git_stages_only_the_manifest(tmp_path, no_git):
    # Mutants: stage every file (the uncommitted edit lands in the import),
    # `Repo()` in place of `_open` (the hook spawns: Popen refuses it),
    # sign=None (gpgsign in the repo config fails the commit).
    _hostile_home(no_git)
    folder, first = _git_source(tmp_path)
    (folder / "a.txt").write_bytes(b"edited\n")
    (folder / "new.txt").write_bytes(b"untracked\n")
    sha = artifact_store.import_folder(folder, {"name": "src", "title": "Src"}, "Import Src")
    log = commits(folder)
    assert [c.message for c in log] == [b"Import Src", b"First"]
    assert log[0].id.decode() == sha and log[0].parents == [first] and log[0].gpgsig is None
    repo = Repo(str(folder))
    tree = repo[log[0].tree]
    assert sorted(p.decode() for p, _m, _s in tree.iteritems()) == ["a.txt", "artifact.json"]
    assert repo[tree[b"a.txt"][1]].data == b"one\n"
    assert (folder / "a.txt").read_bytes() == b"edited\n"
    assert not (folder / ".git" / "ran").exists() and not (folder / "ran").exists()


def test_no_git_hook_ever_runs(root):
    # Mutant: dropping `repo.hooks.clear()` spawns .git/hooks/post-commit
    # (the autouse fixture's Popen refuses it).
    folder = made(root)
    hook = folder / ".git" / "hooks" / "post-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\ntouch ran\n")
    hook.chmod(0o755)
    artifact_store.write(root, "demo", [{"path": "a.txt", "content": "1"}], "Hooked?")
    assert len(commits(folder)) == 2
    assert not (folder / ".git" / "ran").exists()


def test_global_signoff_does_not_touch_the_message(root, no_git):
    # Mutant: commit without the repo-local config reads format.signoff from HOME.
    (no_git / ".gitconfig").write_text("[format]\n\tsignoff = true\n")
    made(root)
    artifact_store.write(root, "demo", [{"path": "a.txt", "content": "1"}], "Plain")
    assert artifact_store.history(root, "demo")[0]["message"] == "Plain"


@pytest.mark.parametrize(
    "path",
    [
        "/etc/passwd",
        "../outside.txt",
        "a/../../outside.txt",
        "a//b.txt",
        "",
        "a\x00b",
        "a\\b.txt",
        ".git/hooks/post-commit",
        ".GIT/HEAD",
        ".env",
        "a/.hidden",
        "./a.txt",
        "a/b/c/d/e/f/g/h/i.txt",
        "x" * 201,
        7,
        None,
    ],
)
def test_write_refuses_a_bad_path(root, path):
    folder = made(root)
    before = sorted(p.relative_to(folder) for p in folder.rglob("*") if ".git" not in p.parts)
    with pytest.raises(ValueError):
        artifact_store.write(root, "demo", [{"path": path, "content": "x"}], "Bad")
    assert len(commits(folder)) == 1
    assert sorted(p.relative_to(folder) for p in folder.rglob("*") if ".git" not in p.parts) == before
    assert not (root / "outside.txt").exists()


def test_write_takes_the_path_bounds(root):
    folder = made(root)
    deep = "a/b/c/d/e/f/g/h.txt"  # 8 levels
    long = "y" * 200
    artifact_store.write(root, "demo", [{"path": deep, "content": "d"}, {"path": long, "content": "l"}], "Bounds")
    assert (folder / deep).read_text() == "d" and (folder / long).read_text() == "l"


@pytest.mark.parametrize("kind", ["file", "dir"])
@pytest.mark.parametrize("where", ["inside", "outside"])
def test_write_refuses_a_symlinked_component(root, tmp_path, kind, where):
    folder = made(root)
    if where == "outside":
        target_dir = tmp_path / "outside"
        target_dir.mkdir()
    else:
        target_dir = folder / "real"
        target_dir.mkdir()
    target_file = target_dir / "t.txt"
    target_file.write_text("original")
    if kind == "file":
        (folder / "link.txt").symlink_to(target_file)
        path = "link.txt"
    else:
        (folder / "linkdir").symlink_to(target_dir)
        path = "linkdir/t.txt"
    with pytest.raises(ValueError):
        artifact_store.write(root, "demo", [{"path": path, "content": "pwned"}], "Through a link")
    assert target_file.read_text() == "original"
    assert len(commits(folder)) == 1
    with pytest.raises(ValueError):
        artifact_store.write(root, "demo", [{"path": path, "delete": True}], "Delete through a link")
    assert target_file.read_text() == "original"


def test_write_refuses_a_symlinked_artifact_folder(root, tmp_path):
    made(root)
    shutil.copytree(root / "demo", tmp_path / "copy")
    (root / "real").symlink_to(tmp_path / "copy")
    with pytest.raises(ValueError):
        artifact_store.write(root, "real", [{"path": "a.txt", "content": "x"}], "No")
    assert not (tmp_path / "copy" / "a.txt").exists()


def test_write_rechecks_the_realpath(root, tmp_path, monkeypatch):
    # Second layer: even if the symlink walk missed a link, the realpath
    # check refuses a target outside the folder.
    folder = made(root)
    outside = tmp_path / "outside"
    outside.mkdir()
    (folder / "linkdir").symlink_to(outside)
    monkeypatch.setattr(artifact_store.Path, "is_symlink", lambda self: False)
    with pytest.raises(ValueError, match="outside the artifact"):
        artifact_store.write(root, "demo", [{"path": "linkdir/t.txt", "content": "pwned"}], "Escape")
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize(
    "files",
    [
        [],
        [{"path": f"f{i}.txt", "content": "x"} for i in range(51)],
        [{"path": "a.txt", "content": "x"}, {"path": "a.txt", "content": "y"}],
        [{"path": "a.txt", "content": "x"}, {"path": "A.txt", "content": "y"}],
        [{"path": "A.txt", "content": "x"}, {"path": "a.txt", "content": "y"}],
        [{"path": "f0.txt", "content": "x"}, {"path": "cafe\u0301.txt", "content": "d"}, {"path": "caf\u00e9.txt", "content": "c"}],
        [{"path": "a.txt", "content": "x" * (1024 * 1024 + 1)}],
        [{"path": f"f{i}.txt", "content": "x" * (1024 * 1024)} for i in range(5)] + [{"path": "g.txt", "content": "x"}],
        [{"path": "a.txt"}],
        [{"path": "a.txt", "content": 7}],
        [{"path": "a.txt", "content": "x", "delete": True}],
        [{"path": "a.txt", "delete": False}],
        [{"path": "a.txt", "content": "x", "mode": "755"}],
        ["a.txt"],
        "a.txt",
        None,
    ],
    ids=[
        "empty", "51-files", "duplicate", "duplicate-case", "duplicate-case-upper-first", "duplicate-nfd-nfc", "file-over-1MiB", "total-over-5MiB",
        "no-content", "content-not-str", "content-and-delete", "delete-false", "unknown-key",
        "item-not-dict", "files-not-list", "files-none",
    ],
)
def test_write_refuses_bad_files_before_touching_disk(root, files):
    folder = made(root)
    with pytest.raises(ValueError):
        artifact_store.write(root, "demo", files, "Bad batch")
    assert len(commits(folder)) == 1
    assert not (folder / "a.txt").exists() and not (folder / "A.txt").exists()
    assert not (folder / "f0.txt").exists()


def test_write_takes_the_count_and_size_bounds(root):
    folder = made(root)
    fifty = [{"path": f"f{i}.txt", "content": str(i)} for i in range(50)]
    artifact_store.write(root, "demo", fifty, "Fifty files")
    one_mib = [{"path": "big.txt", "content": "x" * (1024 * 1024)}]
    artifact_store.write(root, "demo", one_mib, "One MiB")
    five_mib = [{"path": f"b{i}.txt", "content": "y" * (1024 * 1024)} for i in range(5)]
    artifact_store.write(root, "demo", five_mib, "Five MiB")
    assert len(commits(folder)) == 4


@pytest.mark.parametrize("message", ["", "m" * 201, None, 7])
def test_write_refuses_a_bad_message(root, message):
    folder = made(root)
    with pytest.raises(ValueError):
        artifact_store.write(root, "demo", [{"path": "a.txt", "content": "x"}], message)
    assert not (folder / "a.txt").exists()


def test_write_takes_a_200_char_message(root):
    made(root)
    artifact_store.write(root, "demo", [{"path": "a.txt", "content": "x"}], "m" * 200)
    assert artifact_store.history(root, "demo")[0]["message"] == "m" * 200


@pytest.mark.parametrize(
    "content",
    [
        json.dumps({"name": "other", "title": "T"}),
        json.dumps({"title": "T"}),
        json.dumps({"name": "demo", "title": "T", "mode": "static"}),
        json.dumps({"name": "demo", "title": ""}),
        "not json",
    ],
    ids=["rename", "no-name", "unknown-key", "empty-title", "not-json"],
)
def test_manifest_write_must_stay_valid_with_the_same_name(root, content):
    folder = made(root)
    before = (folder / "artifact.json").read_text()
    with pytest.raises(ValueError):
        artifact_store.write(root, "demo", [{"path": "artifact.json", "content": content}], "Bad manifest")
    assert (folder / "artifact.json").read_text() == before


def test_manifest_cannot_be_deleted(root):
    folder = made(root)
    with pytest.raises(ValueError):
        artifact_store.write(root, "demo", [{"path": "artifact.json", "delete": True}], "Drop it")
    assert (folder / "artifact.json").is_file()


def test_manifest_override_write_is_accepted(root):
    made(root)
    manifest = {"name": "demo", "title": "Renamed title", "runtime": "node", "start": ["node", "s.js"]}
    artifact_store.write(root, "demo", [{"path": "artifact.json", "content": json.dumps(manifest)}], "Run it with node",
                         allow_run_keys=True)
    assert artifact_store.list_folders(root)[0]["title"] == "Renamed title"
    assert artifact_store.list_folders(root)[0]["runtime"] == "node"


def test_write_restores_everything_when_the_commit_fails(root, monkeypatch):
    folder = made(root)
    original = (folder / "index.html").read_bytes()

    def boom(*args, **kwargs):
        raise OSError("commit failed")

    monkeypatch.setattr(artifact_store, "_commit", boom)
    with pytest.raises(ValueError, match="^the change could not be committed$"):
        artifact_store.write(
            root, "demo",
            [{"path": "index.html", "content": "changed"}, {"path": "new/dir/file.txt", "content": "new"}],
            "Will fail",
        )
    assert (folder / "index.html").read_bytes() == original
    assert not (folder / "new").exists()
    assert len(commits(folder)) == 1
    # The index is back to HEAD too: the next write commits only its own change.
    monkeypatch.undo()
    artifact_store.write(root, "demo", [{"path": "b.txt", "content": "b"}], "After")
    repo = Repo(str(folder))
    assert sorted(repo.open_index()) == sorted([*(p.encode() for p in artifact_template.render("Demo")), b"artifact.json", b"b.txt"])


def test_write_restores_a_deleted_file_when_the_commit_fails(root, monkeypatch):
    folder = made(root)
    original = (folder / "index.html").read_bytes()
    monkeypatch.setattr(artifact_store, "_commit", lambda *a, **k: (_ for _ in ()).throw(OSError("no")))
    with pytest.raises(ValueError, match="^the change could not be committed$"):
        artifact_store.write(root, "demo", [{"path": "index.html", "delete": True}], "Will fail")
    assert (folder / "index.html").read_bytes() == original


def test_write_to_a_missing_artifact_is_refused(root):
    made(root)
    for slug in ("nope", "Demo", "../demo", "demo.html"):
        with pytest.raises(ValueError):
            artifact_store.write(root, slug, [{"path": "a.txt", "content": "x"}], "No")
    (root / "bare").mkdir()
    with pytest.raises(ValueError):
        artifact_store.write(root, "bare", [{"path": "a.txt", "content": "x"}], "No manifest")
    assert not (root / "bare" / "a.txt").exists()


def _files(folder):
    """{relative path: bytes} of every file under `folder`, `.git` excluded."""
    return {
        str(p.relative_to(folder)): p.read_bytes()
        for p in folder.rglob("*")
        if ".git" not in p.relative_to(folder).parts and p.is_file()
    }


def _names(folder):
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if ".git" not in p.relative_to(folder).parts)


def _head_names(folder):
    repo = Repo(str(folder))
    out = []

    def walk(tree, prefix):
        for entry in tree.items():
            name = prefix + entry.path.decode()
            obj = repo[entry.sha]
            if obj.type_name == b"tree":
                walk(obj, name + "/")
            else:
                out.append(name)

    walk(repo[repo[repo.head()].tree], "")
    return sorted(out)


_BOGUS = json.dumps({"name": "other", "title": "x", "bogus": 1})
_NFC = "caf\u00e9.html"
_NFD = "cafe\u0301.html"


def _stray_notes(folder):
    (folder / "Notes.txt").write_text("stray, never tracked")


def _untracked_index(folder):
    (folder / "index.html").unlink()


# (id, setup, files, message regex). Ids quote the Class cases verbatim.
CASE_ALIAS_ROWS = [
    ("delete ARTIFACT.JSON (manifest removed, artifact vanishes, no commit)", None,
     [{"path": "ARTIFACT.JSON", "delete": True}], "the manifest cannot be deleted"),
    ("write Artifact.json (manifest validation bypassed, two manifests in the tree)", None,
     [{"path": "Artifact.json", "content": _BOGUS}], "unknown manifest keys"),
    ("write Index.html over index.html (stale index.html kept in HEAD)", None,
     [{"path": "Index.html", "content": "<h1>new</h1>"}], "'Index.html' differs only in case from 'index.html'"),
    ("delete INDEX.HTML (file gone, no commit, reported as nothing changed)", None,
     [{"path": "INDEX.HTML", "delete": True}], "'INDEX.HTML' differs only in case from 'index.html'"),
    ("write SUB/x.html when sub/ exists (two directory spellings in the tree)", None,
     [{"path": "SUB/x.html", "content": "<p>other</p>"}], "'SUB' differs only in case from 'sub'"),
    ("the MANIFEST equality checks at artifact_store.py:370 and :383 compare exact spelling - delete", None,
     [{"path": "Artifact.JSON", "delete": True}], "the manifest cannot be deleted"),
    ("the MANIFEST equality checks at artifact_store.py:370 and :383 compare exact spelling - write", None,
     [{"path": "ARTIFACT.json", "content": _BOGUS}], "unknown manifest keys"),
    ("disk only: untracked Notes.txt, then notes.txt", _stray_notes,
     [{"path": "notes.txt", "content": "n"}], "'notes.txt' differs only in case from 'Notes.txt'"),
    ("index only: index.html tracked but gone from disk, then INDEX.HTML", _untracked_index,
     [{"path": "INDEX.HTML", "content": "<p>x</p>"}], "'INDEX.HTML' differs only in case from 'index.html'"),
    ("normalization: cafe NFD over cafe NFC", None,
     [{"path": _NFD, "content": "nfd"}], "differs only in case from"),
]


@pytest.mark.parametrize(
    "setup, files, message", [r[1:] for r in CASE_ALIAS_ROWS], ids=[r[0] for r in CASE_ALIAS_ROWS]
)
def test_case_alias_paths_are_refused(root, setup, files, message):
    from backend.adapters.files import loose_files as artifacts

    folder = made(root)
    artifact_store.write(
        root, "demo", [{"path": "sub/x.html", "content": "<p>x</p>"}, {"path": _NFC, "content": "nfc"}], "Seed"
    )
    if setup:
        setup(folder)
    before = _files(folder)
    head = Repo(str(folder)).head()
    count = len(commits(folder))
    tree = _head_names(folder)
    with pytest.raises(ValueError, match=message):
        artifact_store.write(root, "demo", files, "Alias by case")
    assert _files(folder) == before
    assert Repo(str(folder)).head() == head
    assert len(commits(folder)) == count
    assert _head_names(folder) == tree
    assert artifact_store.is_folder(root, "demo") is True
    assert [r["name"] for r in artifact_store.list_folders(root)] == ["demo"]
    assert [r["name"] for r in artifacts.listar(root)] == ["demo"]


class _ReplaceFails:
    """os.replace that raises `error` (an OSError by default) on the second
    artifact tmp file it moves; every other call (dulwich's own lock files)
    goes through."""

    def __init__(self, real, error=None):
        self.real = real
        self.error = error
        self.seen = 0

    def __call__(self, src, dst, *args, **kwargs):
        if ".tmp" in os.path.basename(str(src)) and ".git" not in str(src):
            self.seen += 1
            if self.seen == 2:
                raise self.error or OSError(f"replace failed at {dst}")
        return self.real(src, dst, *args, **kwargs)


def test_write_refuses_a_folder_it_cannot_list(root, tmp_path):
    folder = made(root)
    artifact_store.write(root, "demo", [{"path": "sub/x.html", "content": "x"}], "Seed")
    (folder / "sub").chmod(0o000)
    try:
        with pytest.raises(ValueError, match="^'sub/y.html' cannot be checked on disk$") as caught:
            artifact_store.write(root, "demo", [{"path": "sub/y.html", "content": "y"}], "Blocked")
    finally:
        (folder / "sub").chmod(0o755)
    assert str(tmp_path) not in str(caught.value)
    assert sorted(p.name for p in (folder / "sub").iterdir()) == ["x.html"]
    assert len(commits(folder)) == 2


# (id, files, message regex, patch os.replace). Ids quote the Class cases verbatim.
BATCH_CONFLICT_ROWS = [
    ("file then a path under it ([a, a/b.txt] → NotADirectoryError with absolute path)",
     [{"path": "a", "content": "x"}, {"path": "a/b.txt", "content": "y"}],
     "'a' is both a file and a folder in this write", False),
    ("path under it then the file ([a/b.txt, a] → IsADirectoryError with absolute path and leaked .a.tmp<pid> in the artifact)",
     [{"path": "a/b.txt", "content": "y"}, {"path": "a", "content": "x"}],
     "'a' is both a file and a folder in this write", False),
    ("the tmp file of a failed os.replace is never cleaned by _restore",
     [{"path": "one.txt", "content": "1"}, {"path": "two.txt", "content": "2"}],
     "'two.txt' could not be written", True),
    ("case: [A, a/b.txt]",
     [{"path": "A", "content": "x"}, {"path": "a/b.txt", "content": "y"}],
     "'A' is both a file and a folder in this write", False),
    ("case: [sub/a.html, SUB/b.html]",
     [{"path": "sub/a.html", "content": "x"}, {"path": "SUB/b.html", "content": "y"}],
     "'SUB' differs only in case from 'sub'", False),
]


@pytest.mark.parametrize(
    "files, message, patch", [r[1:] for r in BATCH_CONFLICT_ROWS], ids=[r[0] for r in BATCH_CONFLICT_ROWS]
)
def test_batch_file_folder_conflicts_are_refused(root, monkeypatch, files, message, patch):
    folder = made(root)
    names = _names(folder)
    before = _files(folder)
    count = len(commits(folder))
    if patch:
        fake = _ReplaceFails(os.replace)
        monkeypatch.setattr(artifact_store.os, "replace", fake)
    with pytest.raises(ValueError, match=message) as caught:
        artifact_store.write(root, "demo", files, "Conflict")
    if patch:
        assert fake.seen == 2
    assert not isinstance(caught.value, OSError)
    assert str(root) not in str(caught.value)
    assert _names(folder) == names
    assert not [n for n in _names(folder) if ".tmp" in n]
    assert _files(folder) == before
    assert len(commits(folder)) == count


def _symlinked_manifest(root, tmp_path):
    folder = made(root)
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"name": "demo", "title": "Outside"}))
    (folder / "artifact.json").unlink()
    (folder / "artifact.json").symlink_to(outside)
    assert artifact_store.is_folder(root, "demo") is False
    assert artifact_store.list_folders(root) == []
    with pytest.raises(ValueError, match="there is no folder artifact called 'demo'"):
        artifact_store.write(root, "demo", [{"path": "a.txt", "content": "x"}], "No")
    assert not (folder / "a.txt").exists()


def _no_git_folder(root, tmp_path):
    folder = made(root)
    shutil.rmtree(folder / ".git")
    with pytest.raises(ValueError, match="'demo' has no history"):
        artifact_store.write(root, "demo", [{"path": "a.txt", "content": "x"}], "No")
    with pytest.raises(ValueError, match="'demo' has no history"):
        artifact_store.history(root, "demo")
    assert not (folder / "a.txt").exists()


# Ids quote the Class cases verbatim.
STORE_GUARD_ROWS = [
    ("_is_artifact manifest-symlink refusal (artifact_store.py:237)", _symlinked_manifest),
    ("_folder missing-.git refusal (artifact_store.py:249)", _no_git_folder),
]


@pytest.mark.parametrize("check", [r[1] for r in STORE_GUARD_ROWS], ids=[r[0] for r in STORE_GUARD_ROWS])
def test_store_guards(root, tmp_path, check):
    check(root, tmp_path)


class _Interrupt(BaseException):
    """Not an OSError: stands for a KeyboardInterrupt mid-write."""


def _symlinked_dir(root, tmp_path):
    """`linkdir` in the artifact links to `outside`, which holds `X.txt`: a
    case bait that only a listing through the link would see."""
    folder = made(root)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "X.txt").write_text("outside")
    (folder / "linkdir").symlink_to(outside, target_is_directory=True)
    return folder, outside


def _link_refused_before_listing(root, tmp_path, monkeypatch):
    folder, outside = _symlinked_dir(root, tmp_path)
    calls = []
    listed = []
    real_clash = artifact_store._case_clash
    real_listdir = artifact_store.os.listdir

    def clash(*args, **kwargs):
        calls.append(args)
        return real_clash(*args, **kwargs)

    def listdir(path="."):
        listed.append(os.path.realpath(path))
        return real_listdir(path)

    monkeypatch.setattr(artifact_store, "_case_clash", clash)
    monkeypatch.setattr(artifact_store.os, "listdir", listdir)
    count = len(commits(folder))
    with pytest.raises(ValueError, match="^'linkdir/x.txt' goes through a symlink$"):
        artifact_store.write(root, "demo", [{"path": "linkdir/x.txt", "content": "x"}], "Through a link")
    assert calls == []
    assert not [p for p in listed if p.startswith(os.path.realpath(outside))]
    assert _files(outside) == {"X.txt": b"outside"}
    assert len(commits(folder)) == count


def _interrupt_cleans_tmp(root, tmp_path, monkeypatch):
    folder = made(root)
    before = _files(folder)
    count = len(commits(folder))
    fake = _ReplaceFails(os.replace, error=_Interrupt())
    monkeypatch.setattr(artifact_store.os, "replace", fake)
    with pytest.raises(_Interrupt):
        artifact_store.write(
            root, "demo", [{"path": "one.txt", "content": "1"}, {"path": "two.txt", "content": "2"}], "Cut"
        )
    assert fake.seen == 2
    assert not [n for n in _names(folder) if ".tmp" in n]
    assert _files(folder) == before
    assert len(commits(folder)) == count


def _link_message_wins_over_case(root, tmp_path, monkeypatch):
    folder, outside = _symlinked_dir(root, tmp_path)
    count = len(commits(folder))
    with pytest.raises(ValueError) as caught:
        artifact_store.write(root, "demo", [{"path": "linkdir/x.txt", "content": "x"}], "Through a link")
    assert str(caught.value) == "'linkdir/x.txt' goes through a symlink"
    assert "differs only in case" not in str(caught.value)
    assert _files(outside) == {"X.txt": b"outside"}
    assert len(commits(folder)) == count


# Ids quote the Class cases verbatim.
CLASH_GUARD_ROWS = [
    ("_case_clash parent-symlink guard unreachable after _inside (artifact_store.py:270)",
     _link_refused_before_listing),
    ("tmp unlink limited to OSError survives (artifact_store.py:417)", _interrupt_cleans_tmp),
    ("_inside/_case_clash order swap survives (artifact_store.py:346–347)", _link_message_wins_over_case),
]


@pytest.mark.parametrize("check", [r[1] for r in CLASH_GUARD_ROWS], ids=[r[0] for r in CLASH_GUARD_ROWS])
def test_clash_guards(root, tmp_path, monkeypatch, check):
    check(root, tmp_path, monkeypatch)


_SESSION_TESTS = (  # relative to this folder: the session's tests, wherever they moved (the repository's own
    # test_bundle_deps.py and test_directorios.py are gone from it)
    "features/migration/test_migration.py",
    "test_store.py",
    "test_loose_files.py",
    "test_routes.py",
    "test_tools.py",
)
_INVISIBLE = {"Mn", "Me", "Cf", "Cc", "Zs", "Zl", "Zp", "Co", "Cs"}


def _invisible_hits(text):
    """(line, code point) of every character a reader cannot see; newline,
    tab and the ASCII space are the only ones allowed. `text` is decoded
    from the raw bytes, so a carriage return is not turned into a newline."""
    hits = []
    for number, line in enumerate(text.split("\n"), 1):
        for char in line:
            if char in "\t ":
                continue
            if unicodedata.category(char) in _INVISIBLE:
                hits.append((number, f"U+{ord(char):04X}"))
    return hits


# Ids quote the Class cases verbatim.
INVISIBLE_ROWS = [
    '_NFD at tests/artifacts_tests/test_store.py:615 (raw U+0301 combining acute; write it as "cafe\\u0301.html")',
]


@pytest.mark.parametrize("case", INVISIBLE_ROWS, ids=INVISIBLE_ROWS)
def test_session_tests_have_no_invisible_literals(case):
    here = Path(__file__).parent
    hits = [
        f"{name}:{line} {point}"
        for name in _SESSION_TESTS
        for line, point in _invisible_hits((here / name).read_bytes().decode("utf-8"))
    ]
    assert hits == []
    assert _NFD != _NFC
    assert unicodedata.normalize("NFC", _NFD) == _NFC


# ── runtime ─────────────────────────────────────────────────────────────────


def _tree(tmp_path, files):
    folder = tmp_path / "content"
    folder.mkdir()
    for name, text in files.items():
        (folder / name).write_text(text)
    return folder


RUNTIME_ROWS = [
    ("static", {"index.html": "<p>"}, None,
     {"runtime": "static", "entry": "index.html", "start": None, "source": "content"}),
    ("unknown", {"notes.txt": "x"}, None,
     {"runtime": "unknown", "entry": None, "start": None, "source": "content"}),
    ("node-start", {"package.json": json.dumps({"scripts": {"start": "node s.js", "dev": "vite"}})}, None,
     {"runtime": "node", "entry": None, "start": ["npm", "start"], "source": "content"}),
    ("node-dev", {"package.json": json.dumps({"scripts": {"dev": "vite"}, "main": "m.js"})}, None,
     {"runtime": "node", "entry": None, "start": ["npm", "run", "dev"], "source": "content"}),
    ("node-main", {"package.json": json.dumps({"main": "m.js"})}, None,
     {"runtime": "node", "entry": None, "start": ["node", "m.js"], "source": "content"}),
    ("node-malformed", {"package.json": "{not json"}, None,
     {"runtime": "node", "entry": None, "start": None, "source": "content"}),
    ("python-app", {"app.py": "", "main.py": "", "server.py": ""}, None,
     {"runtime": "python", "entry": None, "start": ["python", "app.py"], "source": "content"}),
    ("python-main", {"main.py": "", "server.py": ""}, None,
     {"runtime": "python", "entry": None, "start": ["python", "main.py"], "source": "content"}),
    ("python-server", {"server.py": ""}, None,
     {"runtime": "python", "entry": None, "start": ["python", "server.py"], "source": "content"}),
    ("python-requirements", {"requirements.txt": "flask"}, None,
     {"runtime": "python", "entry": None, "start": None, "source": "content"}),
    ("python-pyproject", {"pyproject.toml": ""}, None,
     {"runtime": "python", "entry": None, "start": None, "source": "content"}),
    ("node-over-index", {"package.json": "{}", "index.html": "<p>"}, None,
     {"runtime": "node", "entry": None, "start": None, "source": "content"}),
    ("node-over-python", {"package.json": json.dumps({"main": "m.js"}), "app.py": ""}, None,
     {"runtime": "node", "entry": None, "start": ["node", "m.js"], "source": "content"}),
    ("python-over-index", {"app.py": "", "index.html": "<p>"}, None,
     {"runtime": "python", "entry": None, "start": ["python", "app.py"], "source": "content"}),
    ("manifest-runtime", {"index.html": "<p>"}, {"name": "x", "title": "T", "runtime": "python"},
     {"runtime": "python", "entry": "index.html", "start": None, "source": "manifest"}),
    ("manifest-entry", {"index.html": "<p>", "other.html": "<p>"}, {"name": "x", "title": "T", "entry": "other.html"},
     {"runtime": "static", "entry": "other.html", "start": None, "source": "manifest"}),
    ("manifest-start", {"app.py": ""}, {"name": "x", "title": "T", "start": ["python", "-m", "x"]},
     {"runtime": "python", "entry": None, "start": ["python", "-m", "x"], "source": "manifest"}),
    ("manifest-plain", {"index.html": "<p>"}, {"name": "x", "title": "T"},
     {"runtime": "static", "entry": "index.html", "start": None, "source": "content"}),
    ("node-server-mjs", {"server.mjs": ""}, None,
     {"runtime": "node", "entry": None, "start": ["node", "server.mjs"], "source": "content"}),
    ("node-server-mjs-over-index", {"server.mjs": "", "index.html": "<p>"}, None,
     {"runtime": "node", "entry": None, "start": ["node", "server.mjs"], "source": "content"}),
    ("node-server-js", {"server.js": ""}, None,
     {"runtime": "node", "entry": None, "start": ["node", "server.js"], "source": "content"}),
    ("node-server-mjs-over-js", {"server.mjs": "", "server.js": ""}, None,
     {"runtime": "node", "entry": None, "start": ["node", "server.mjs"], "source": "content"}),
    ("node-server-mjs-over-python", {"server.mjs": "", "app.py": ""}, None,
     {"runtime": "node", "entry": None, "start": ["node", "server.mjs"], "source": "content"}),
    ("package-over-server-mjs", {"package.json": json.dumps({"main": "m.js"}), "server.mjs": ""}, None,
     {"runtime": "node", "entry": None, "start": ["node", "m.js"], "source": "content"}),
]


@pytest.mark.parametrize("files, manifest, expected", [r[1:] for r in RUNTIME_ROWS], ids=[r[0] for r in RUNTIME_ROWS])
def test_deduce_runtime(tmp_path, files, manifest, expected):
    assert artifact_store.deduce_runtime(_tree(tmp_path, files), manifest) == expected


@pytest.mark.parametrize(
    "manifest",
    [
        {"name": "x", "title": "T", "runtime": "ruby"},
        {"name": "x", "title": "T", "entry": "../x.html"},
        {"name": "x", "title": "T", "start": []},
        {"name": "x", "title": "T", "start": ["x"] * 33},
        {"name": "x", "title": "T", "start": "npm start"},
        {"name": "x", "title": "T", "start": ["npm", 7]},
        {"name": "x", "title": "T", "mode": "static"},
        {"name": "x"},
        {"name": 7, "title": "T"},
        ["name", "title"],
    ],
)
def test_manifest_errors_are_reported_not_raised(manifest):
    assert isinstance(artifact_store.manifest_error(manifest, "x"), str)


def test_manifest_error_takes_the_start_bounds():
    assert artifact_store.manifest_error({"name": "x", "title": "T", "start": ["a"]}, "x") is None
    assert artifact_store.manifest_error({"name": "x", "title": "T", "start": ["a"] * 32}, "x") is None


# ── S-033: how an app starts lives in the manifest ──────────────────────────

CWD_ERROR = "cwd must be a relative path inside the artifact or a normalized absolute path"
PORT_ERROR = "port must be a whole number from 1024 to 65535"


@pytest.mark.parametrize(("extra", "error"), [
    ({"port": 1024}, None),
    ({"port": 65535}, None),
    ({"port": 1023}, PORT_ERROR),
    ({"port": 65536}, PORT_ERROR),
    ({"port": True}, PORT_ERROR),
    ({"port": "8080"}, PORT_ERROR),
    ({"port": 8080.0}, PORT_ERROR),
    ({"port": None}, PORT_ERROR),
    ({"mode": "always"}, None),
    ({"mode": "on_demand"}, None),
    ({"mode": "never"}, "mode must be one of always, on_demand"),
    ({"mode": None}, "mode must be one of always, on_demand"),
    ({"cwd": "site"}, None),
    ({"cwd": "site/public"}, None),
    ({"cwd": "/Users/ana/Programming/app"}, None),
    ({"cwd": "/" + "a" * 1023}, None),
    ({"cwd": "/" + "a" * 1024}, CWD_ERROR),
    ({"cwd": "/Users/ana/../app"}, CWD_ERROR),
    ({"cwd": "/Users/ana/app/"}, CWD_ERROR),
    ({"cwd": "/Users/ana/./app"}, CWD_ERROR),
    ({"cwd": "/Users/a\x01na"}, CWD_ERROR),
    ({"cwd": "../app"}, CWD_ERROR),
    ({"cwd": ".git"}, CWD_ERROR),
    ({"cwd": "a\\b"}, CWD_ERROR),
    ({"cwd": ""}, CWD_ERROR),
    ({"cwd": 7}, CWD_ERROR),
    ({"strip_prefix": True}, None),
    ({"strip_prefix": False}, None),
    ({"strip_prefix": 1}, "strip_prefix must be true or false"),
    ({"strip_prefix": "true"}, "strip_prefix must be true or false"),
    ({"keep": True}, "unknown manifest keys: keep"),
    ({"public": True}, "unknown manifest keys: public"),
    ({"command": "npm start"}, "unknown manifest keys: command"),
])
def test_manifest_app_keys(extra, error):
    assert artifact_store.manifest_error({"name": "x", "title": "T", **extra}, "x") == error


@pytest.mark.parametrize(("command", "start"), [
    ("node server.mjs", ["node", "server.mjs"]),
    ("python3 -m http.server $PORT --bind 127.0.0.1", ["sh", "-c", "python3 -m http.server $PORT --bind 127.0.0.1"]),
    ("a 'b c'", ["a", "b c"]),
    ("a  b", ["sh", "-c", "a  b"]),
    ('echo "x"', ["sh", "-c", 'echo "x"']),
    ("echo 'x", ["sh", "-c", "echo 'x"]),
    ("npm run dev | tee log", ["sh", "-c", "npm run dev | tee log"]),
    (" ".join(["w"] * 32), ["w"] * 32),
    (" ".join(["w"] * 33), ["sh", "-c", " ".join(["w"] * 33)]),
    ("sh -c x", ["sh", "-c", "x"]),
    ("sh -c 'a b'", ["sh", "-c", "a b"]),
    ("x", ["x"]),
])
def test_start_from_command_and_back(command, start):
    assert artifact_store.start_from_command(command) == start
    assert artifact_store.command_of(start) == command
    assert artifact_store.manifest_error({"name": "x", "title": "T", "start": start}, "x") is None


@pytest.mark.parametrize(("start", "command"), [
    (["sh", "-c", "echo hi"], "sh -c 'echo hi'"),
    (["node", "a b.js"], "node 'a b.js'"),
    (["sh", "-c"], "sh -c"),
])
def test_command_of_a_hand_written_start(start, command):
    assert artifact_store.command_of(start) == command


def test_create_bare_holds_only_the_manifest(root):
    sha = artifact_store.create_bare(root, "ext", {"name": "ext", "title": "Ext", "start": ["node", "x"],
                                                   "cwd": "/Users/ana/ext"}, "Point at it", allow_run_keys=True)
    folder = root / "ext"
    assert sorted(os.listdir(folder)) == [".git", "artifact.json"]
    assert (folder / "artifact.json").read_text() == (
        '{\n  "name": "ext",\n  "title": "Ext",\n  "start": [\n    "node",\n    "x"\n  ],\n'
        '  "cwd": "/Users/ana/ext"\n}\n')
    [commit] = commits(folder)
    assert commit.id.decode() == sha and commit.message == b"Point at it"
    assert [p for p, _ in Repo(str(folder)).open_index().items()] == [b"artifact.json"]


@pytest.mark.parametrize(("slug", "manifest", "owner", "error"), [
    ("a--b", {"name": "a--b", "title": "T"}, None, "the name must be lowercase letters"),
    ("api", {"name": "api", "title": "T"}, None, "the name 'api' is reserved"),
    ("b" * 25, {"name": "b" * 25, "title": "T"}, "a" * 32 + "-9999", "the name is too long"),
    ("ext", {"name": "other", "title": "T"}, None, "the manifest name must be the folder's name"),
    ("ext", {"name": "ext", "title": "T", "port": 80}, None, "port must be"),
])
def test_create_bare_refuses_before_writing(root, slug, manifest, owner, error):
    with pytest.raises(ValueError, match=error):
        artifact_store.create_bare(root, slug, manifest, "m", owner=owner)
    assert not root.exists() or os.listdir(root) == []


def test_create_bare_refuses_an_existing_path(root):
    (root / "ext").mkdir(parents=True)
    (root / "ext" / "mine.txt").write_text("mine")
    with pytest.raises(ValueError, match="already exists"):
        artifact_store.create_bare(root, "ext", {"name": "ext", "title": "T"}, "m")
    assert os.listdir(root / "ext") == ["mine.txt"]


def test_create_bare_removes_its_folder_on_failure(root, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(artifact_store, "_commit", broken)
    with pytest.raises(OSError):
        artifact_store.create_bare(root, "ext", {"name": "ext", "title": "T"}, "m")
    assert os.listdir(root) == []


# ── listing, entry and trash ────────────────────────────────────────────────


def test_list_folders_only_counts_slug_folders_with_a_manifest(root):
    made(root, "demo", "Demo title")
    (root / "no-manifest").mkdir()
    (root / "Upper").mkdir()
    (root / "Upper" / "artifact.json").write_text(json.dumps({"name": "Upper", "title": "T"}))
    (root / "loose.html").write_text("<p>")
    rows = artifact_store.list_folders(root)
    assert [r["name"] for r in rows] == ["demo"]
    row = rows[0]
    assert row["title"] == "Demo title" and row["kind"] == "folder"
    assert row["runtime"] == "static" and row["viewable"] is True and row["manifest_error"] is None
    assert row["size"] == sum(e.size for _p, e in Repo(str(root / "demo")).open_index().items())
    assert row["modified"] == Repo(str(root / "demo"))[Repo(str(root / "demo")).head()].commit_time


def test_list_folders_reports_a_broken_manifest(root):
    folder = made(root)
    (folder / "artifact.json").write_text("{broken")
    row = artifact_store.list_folders(root)[0]
    assert row["title"] == "demo" and isinstance(row["manifest_error"], str)


def test_list_folders_of_a_missing_root_is_empty(root):
    assert artifact_store.list_folders(root) == []


def test_entry_file(root, tmp_path):
    folder = made(root)
    assert artifact_store.entry_file(root, "demo") == folder / "index.html"
    assert artifact_store.entry_file(root, "nope") is None
    assert artifact_store.entry_file(root, "Demo") is None
    # A symlinked entry is never served, inside or outside the folder.
    (tmp_path / "secret.html").write_text("secret")
    (folder / "index.html").unlink()
    (folder / "index.html").symlink_to(tmp_path / "secret.html")
    assert artifact_store.entry_file(root, "demo") is None
    (folder / "index.html").unlink()
    (folder / "real.html").write_text("r")
    (folder / "index.html").symlink_to(folder / "real.html")
    assert artifact_store.entry_file(root, "demo") is None


def test_entry_file_needs_a_viewable_static_entry(root):
    folder = made(root)
    manifest = {"name": "demo", "title": "T", "entry": "data.json"}
    (folder / "data.json").write_text("{}")
    (folder / "artifact.json").write_text(json.dumps(manifest))
    assert artifact_store.entry_file(root, "demo") is None
    (folder / "artifact.json").write_text(json.dumps({"name": "demo", "title": "T", "runtime": "node"}))
    assert artifact_store.entry_file(root, "demo") is None


def test_trash_moves_the_folder_out(root):
    folder = made(root)
    dest = artifact_store.trash(root, "demo")
    assert not folder.exists()
    assert dest.parent == root.parent / "artifacts-trash"
    assert dest.name.startswith("demo-") and (dest / "artifact.json").is_file()
    with pytest.raises(ValueError):
        artifact_store.trash(root, "demo")


# ── template ────────────────────────────────────────────────────────────────


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.controls = []
        self.text = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style"):
            self._skip += 1
        if tag in ("button", "input", "textarea", "select") or (tag == "a" and "href" in attrs):
            self.controls.append((tag, attrs))

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.text.append(data)


def test_template_is_an_empty_page_with_no_vcp_marks():
    """Hector, 30-dec: a new artifact starts blank: no title, lead, buttons or placeholder on the page, and no
    data-vcp-* marks (actions go in artifact.json and WebMCP now); only an empty <main> for the AI to fill."""
    files = artifact_template.render("Title here")
    html = files["index.html"]
    page = _Page()
    page.feed(html)
    assert page.controls == []
    assert " ".join(page.text).split() == ["Title", "here"], "only <title> holds words"
    assert "<body>\n<main></main>\n</body>" in html
    assert "data-vcp" not in html and "placeholder" not in html and "<h1" not in html
    for content in files.values():
        assert "http://" not in content and "https://" not in content and "Agent Base" not in content


@pytest.mark.parametrize("lang", ["es", "en"])
def test_template_says_the_owner_s_language_and_nothing_else(lang):
    html = artifact_template.render("Mi página", lang)["index.html"]
    assert f'<html lang="{lang}">' in html
    for word in ("ECH0 hizo", "ECH0 made", "Nota", "Note", "Añadir", "Clear all"):
        assert word not in html, word


def test_template_is_clear_in_a_frame_and_takes_ech0_s_theme():
    """Beside the chat ECH0's gradient shows through and its day/night word is taken, like the viewer pages: the same
    look script (features/address/ui/look.js, its code), inline in <head>; opened alone it keeps Graphite's paper.
    With Graphite on the clear root comes with ECH0's Graphite (features/graphite/ui/base.css); off, it is inline."""
    from backend.domain.graphite import OFF_CHOICE
    from backend.features.address import handler as bridge
    from backend.features.graphite import handler as graphite_feature

    code = [line for line in bridge.VIEWER_LOOK_SCRIPT.splitlines() if not line.lstrip().startswith("//")]
    assert artifact_template.LOOK.splitlines() == code
    for html in (artifact_template.render("T")["index.html"], artifact_template.render("T", "es", OFF_CHOICE)["index.html"]):
        head = html.split("</head>", 1)[0]
        assert f"<script>{artifact_template.LOOK}</script>" in head and html.count("<script") == 1
    off = artifact_template.render("T", "es", OFF_CHOICE)["index.html"]
    assert "html {{ background: var(--paper); }}" not in off and "html { background: var(--paper); }" in off
    assert ":root[data-clear] { background: transparent; color-scheme: normal; }" in off
    assert "html { background: var(--paper); }" in graphite_feature.BASE
    assert ":root[data-clear] { background: transparent; color-scheme: normal; }" in graphite_feature.BASE


def test_template_with_graphite_on_links_ech0_s_graphite_and_nothing_else():
    """2.12.0, the default: Graphite comes from ECH0's stable address on this computer, its first stylesheet; the page
    holds no colour of its own and reaches nothing on the internet."""
    html = artifact_template.render("T")["index.html"]
    assert html.count("<link") == 1 and '<link rel="stylesheet" href="/.ech0/graphite/graphite.css">' in html
    assert "<style>" not in html and "--paper:" not in html and "@import" not in html and "src=" not in html
    assert "http://" not in html and "https://" not in html
    for never in ("fetch(", "XMLHttpRequest", "import(", "url("):
        assert never not in html, never
    assert len(html.encode()) < 3000


def test_template_with_graphite_off_wears_graphite_s_tokens_and_loads_nothing():
    """start-r4-03: ECH0's look from the vendored tokens (only the ones it uses), no colour of its own, nothing loaded."""
    from ech0_plugin.platform.plain_page import TOKENS
    from backend.domain.graphite import OFF_CHOICE

    html = artifact_template.render("T", "es", OFF_CHOICE)["index.html"]
    style = html.split("<style>", 1)[1].split("</style>", 1)[0]
    for name in artifact_template.USED_TOKENS:
        assert f"--{name}:" in style, name
        assert f"--{name}:" in TOKENS, name
        assert f"var(--{name})" in style, f"--{name} is kept but never used"
    used = set(re.findall(r"var\(--([\w-]+)\)", style))
    assert used <= set(artifact_template.USED_TOKENS), used - set(artifact_template.USED_TOKENS)
    assert "--seam:" not in style and "--backdrop-base:" not in style
    assert "#1d4ed8" not in html and "-apple-system" not in html and "border-radius: 8px" not in html
    declared = re.findall(r"(#[0-9a-fA-F]{3,8}|rgba?\([^)]*\))", style)
    assert set(declared) <= set(re.findall(r"(#[0-9a-fA-F]{3,8}|rgba?\([^)]*\))", TOKENS)), "a colour that is not Graphite's"
    assert "<link" not in html and "@import" not in html and "src=" not in html and "/.ech0/" not in html
    for never in ("fetch(", "XMLHttpRequest", "import(", "url("):
        assert never not in html, never
    assert len(html.encode()) < 6000


def test_template_escapes_the_title():
    html = artifact_template.render('<script>x</script> & "q"')["index.html"]
    assert "<script>x</script>" not in html and "&lt;script&gt;" in html


# ── S-021-c: reserved labels ────────────────────────────────────────────────


@pytest.mark.parametrize("name", sorted(artifact_store.RESERVED))
def test_create_refuses_every_reserved_label(tmp_path, name):
    with pytest.raises(ValueError, match=f"the name '{name}' is reserved"):
        artifact_store.create(tmp_path, name, "Title")
    assert not os.path.lexists(tmp_path / name)


@pytest.mark.parametrize("slug, error", [
    ("site", None),
    ("www-2", None),
    ("wwww", None),
    ("www", "the name 'www' is reserved"),
    ("s", "the name 's' is reserved"),
    ("Www", "the name must be lowercase letters, digits and single hyphens, "
            "1 to 63 characters, not starting or ending with a hyphen"),
    (None, "the name must be lowercase letters, digits and single hyphens, "
           "1 to 63 characters, not starting or ending with a hyphen"),
])
def test_slug_error(slug, error):
    assert artifact_store.slug_error(slug) == error


# ── S-024-c: the flat name `<owner>--<name>` fits one DNS label ─────────────

OWNER_37 = "a" * 32 + "-9999"  # the longest account slug: 32 plus a `_free` suffix


def _too_long(owner):
    return (f"the name is too long: at most {63 - len(owner) - 2} characters, so that "
            f"{owner}--<name> fits one 63-character web address label")


@pytest.mark.parametrize("owner, cap", [("ana", 58), (OWNER_37, 24), ("a" * 61, 0)])
def test_flat_cap(owner, cap):
    assert artifact_store.flat_cap(owner) == cap


@pytest.mark.parametrize("slug, owner, error", [
    ("b" * 58, "ana", None),
    ("b" * 59, "ana", _too_long("ana")),
    ("b" * 24, OWNER_37, None),
    ("b" * 25, OWNER_37, _too_long(OWNER_37)),
    ("b" * 63, None, None),
    ("www", "ana", "the name 'www' is reserved"),
    ("b--c", "ana", "the name must be lowercase letters, digits and single hyphens, "
                    "1 to 63 characters, not starting or ending with a hyphen"),
])
def test_slug_error_with_an_owner(slug, owner, error):
    assert artifact_store.slug_error(slug, owner) == error
    assert len(OWNER_37) == 37


def test_create_with_an_owner_refuses_a_name_over_its_cap(tmp_path):
    with pytest.raises(ValueError) as caught:
        artifact_store.create(tmp_path, "b" * 59, "Title", owner="ana")
    assert str(caught.value) == _too_long("ana")
    assert not os.path.lexists(tmp_path / ("b" * 59))
    made = artifact_store.create(tmp_path, "b" * 58, "Title", owner="ana")
    assert made["name"] == "b" * 58 and artifact_store.is_folder(tmp_path, "b" * 58)
    assert artifact_store.create(tmp_path, "c" * 63, "Title")["name"] == "c" * 63


# ── S-033 ruling (10): run keys only through the privileged path ────────────


@pytest.mark.parametrize("key, value", [("start", ["node", "x"]), ("port", 5000), ("mode", "always"),
                                        ("cwd", "/Users/ana/x"), ("strip_prefix", True)])
def test_the_default_write_refuses_every_run_key(root, key, value):
    folder = made(root)
    before = (folder / "artifact.json").read_bytes()
    manifest = {"name": "demo", "title": "Demo", key: value}
    with pytest.raises(ValueError, match="run keys"):
        artifact_store.write(root, "demo", [{"path": "artifact.json", "content": json.dumps(manifest)}], "m")
    assert (folder / "artifact.json").read_bytes() == before
    with pytest.raises(ValueError, match="run keys"):
        artifact_store.create_bare(root, "ptr", {"name": "ptr", "title": "P", key: value}, "m")
    assert not (root / "ptr").exists()
    assert artifact_store.create_bare(root, "ptr", {"name": "ptr", "title": "P", key: value}, "m",
                                      allow_run_keys=True)
    assert artifact_store.write(root, "demo", [{"path": "artifact.json", "content": json.dumps(manifest)}], "m",
                                allow_run_keys=True)


def test_a_broken_manifest_on_disk_counts_as_no_run_keys(root):
    folder = made(root)
    (folder / "artifact.json").write_text("{broken")
    good = {"name": "demo", "title": "Demo"}
    assert artifact_store.write(root, "demo", [{"path": "artifact.json", "content": json.dumps(good)}], "Fix")
    (folder / "artifact.json").write_text("{broken")
    with pytest.raises(ValueError, match="run keys"):
        artifact_store.write(root, "demo", [{"path": "artifact.json", "content": json.dumps(
            {**good, "start": ["x"]})}], "Sneak")
