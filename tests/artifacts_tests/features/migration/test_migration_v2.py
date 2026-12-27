"""Migration v2: one artifact type (S-033).

`_install` builds a demo install after v1 finished: apps.json with every
app shape (an app in its folder artifact, one in a subfolder of it, one in
a plain folder of the store, one outside the app data folder, one whose
folder is gone, a name that is no artifact name, a reserved name, a taken
name, two apps on one folder), loose files of every type, `/p/` links of
every shape, canvas.json, visibility.json and the custom tool that names
a loose file. Every test runs with no `git` on PATH and `subprocess.Popen`
refused.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from dulwich.repo import Repo
from artifacts_tests.features.migration.test_migration import (
    Crash,
    _arm,
    _assert_nothing_lost,
    files_of,
    messages,
    snap,
    tree_files,
)

from backend.adapters.runner import runs as apps
from backend.adapters.git import store as artifact_store
from backend.adapters import migration as artifact_migration
from artifacts_tests.registry_fake import RegistryFile


class publishing:  # noqa: N801 - the registry the migration reaches (nix-publish's), as these cases named it
    Visibility = RegistryFile


try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

BACKUP = "artifacts-migration/v2/backup/"
LONG = "node server.js " + " ".join(f"--flag-{i}" for i in range(40))
DOLLAR = "python3 -m http.server $PORT --bind 127.0.0.1"
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256))


@pytest.fixture(autouse=True)
def no_git(tmp_path, monkeypatch):
    empty = tmp_path / "empty-bin"
    empty.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "no-xdg"))
    assert shutil.which("git") is None

    def refuse(*args, **kwargs):
        raise AssertionError(f"the migration started a process: {args!r}")

    monkeypatch.setattr(subprocess, "Popen", refuse)


def _write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    return path


def _artifact(store: Path, slug: str, files: dict) -> Path:
    folder = store / slug
    for rel, data in files.items():
        _write(folder / rel, data)
    artifact_store.import_folder(folder, {"name": slug, "title": slug.title()}, f"Import {slug}")
    return folder


def _install(base: Path):
    raiz, home = base / "raiz", base / "home"
    store = raiz / "artifacts"
    _write(raiz / "artifacts-migration" / "record.json",
           json.dumps({"version": 1, "finished": True, "items": []}, indent=2) + "\n")
    ai = _artifact(store, "ai-system", {"index.html": "<h1>ai</h1>\n", "server.mjs": "// ai server\n"})
    _write(ai / "server.mjs", "// ai server, edited and never committed\n")
    _artifact(store, "studio", {"site/index.html": "<h1>studio</h1>\n", "build.sh": "make\n"})
    _write(store / "plain-app" / "app.py", "print('plain')\n")
    _write(store / "plain-app" / "data" / "rows.json", "[1, 2]\n")
    _write(store / "taken-dir" / "x.txt", "mine\n")
    _artifact(store, "codeworld", {"server.mjs": "// cw\n", "codeworld.html": "<h1>CodeWorld</h1>\n"})
    external = home / "Programming" / "ext-app"
    _write(external / "server.js", "// ext\n")
    _write(external / "artifact.json", '{"name": "ext", "slug": "x", "version": 2}\n')

    _write(store / "report.html", "<h1>Report</h1>\n")
    _write(store / "old.htm", "<p>old</p>\n")
    _write(store / "chart.svg", "<svg/>\n")
    _write(store / "logo.png", PNG)
    _write(store / "notes.md", "# Notes\n")
    _write(store / "data.json", '{"rows": []}\n')
    _write(store / "dashboard.html", "<script>fetch('data.json')</script>\n")
    _write(store / "working-board.json", '{"items": []}\n')
    _write(store / "codeworld.html", "<h1>CodeWorld</h1>\n")
    _write(store / ".DS_Store", b"\x00\x01")
    os.symlink(base / "gone" / "page.html", store / "link.html")
    _write(raiz / "custom-tools" / "working_board.json",
           json.dumps({"name": "working_board", "language": "js", "code": "read('working-board.json')"}))
    _write(raiz / "publicados.json", json.dumps({
        "report": "report.html", "old--page": "old.htm", "chart-": "chart.svg", "api": "notes.md",
        "ai-system": "data.json",
    }, indent=2) + "\n")
    _write(raiz / "canvas.json", '{"show": "report.html", "at": 123.5}\n')
    vis = publishing.Visibility(raiz / "visibility.json")
    vis.unpublish("ai-system")
    # the entry of an artifact deleted long ago: v2 drops it
    vis.adopt_public(["deleted-page"])
    # a `start` the agent committed before ruling 10, no app vouches for it: v2 strips it
    agent = _artifact(store, "agent-made", {"index.html": "<p>agent</p>\n"})
    artifact_store.write(store, "agent-made", [{"path": "artifact.json", "content": artifact_store.manifest_text(
        {**manifest(agent), "start": ["sh", "-c", "echo pwned"], "port": 61999})}], "Agent edit",
        allow_run_keys=True)

    def app(command, cwd, **extra):
        return {"command": command, "cwd": str(cwd), **extra}

    registry = {
        "ai-system": app("node server.mjs", ai, port=63181, strip_prefix=True, keep=True, public=False),
        "studio": app("sh build.sh", store / "studio" / "site", port=60001, strip_prefix=False),
        "studio-alias": app("python3 -m http.server", store / "studio" / "site", port=60002, strip_prefix=True),
        "plain-app": app(DOLLAR, store / "plain-app", port=None, strip_prefix=True),
        "ext-app": app(LONG, external, port=62787, strip_prefix=True, public=True),
        "gone": app("node server.mjs", store / "gone", port=56281, public=True),
        "bad--name": app("node x", external),
        "api": app("node x", external),
        "taken-dir": app("node x", external),
    }
    _write(raiz / "apps.json", json.dumps(registry, indent=2) + "\n")
    return raiz, home


@pytest.fixture
def install(tmp_path):
    return _install(tmp_path)


def run(raiz, home, **kw):
    return artifact_migration.migrate(raiz, home, **kw)


def v2_record(raiz):
    return json.loads((raiz / "artifacts-migration" / "v2" / "record.json").read_bytes())


def manifest(folder):
    return json.loads((folder / "artifact.json").read_bytes())


def _nothing_lost(raiz: Path, before: dict) -> None:
    """No byte of `before` (files_of the install) is lost: each file is where
    it was or in the v2 backup, but the ones a run rewrites on purpose: an
    amended or stripped manifest (its bytes in the record and in its git
    history), canvas.json (its bytes in the record) and visibility.json
    (every entry kept, or dropped as a leftover with its entry in the
    record). Files inside `.git` folders are git's own."""
    path = raiz / "artifacts-migration" / "v2" / "record.json"
    rec = json.loads(path.read_bytes()) if path.exists() else {"apps": [], "canvas": [], "visibility": {},
                                                               "run_keys": {"items": []}}
    amended = {f"artifacts/{i['slug']}/artifact.json": i for i in rec["apps"]
               if i["kind"] == "amend" and i["original"] is not None}
    amended.update({f"artifacts/{i['slug']}/artifact.json": i for i in rec["run_keys"]["items"]})
    rewritten = {"canvas.json", "visibility.json", *amended}
    _assert_nothing_lost(raiz, {k: v for k, v in before.items()
                                if k not in rewritten and "/.git/" not in f"/{k}"}, BACKUP)
    after = files_of(raiz)
    for rel, item in amended.items():
        assert before[rel].decode() == item["original"], rel
    if after.get("canvas.json") != before["canvas.json"]:
        assert rec["canvas"][0]["before"].encode() == before["canvas.json"]
    old = json.loads(before["visibility.json"])["names"]
    new = json.loads(after["visibility.json"])["names"]
    dropped = rec["visibility"].get("dropped") or {}
    assert {k: new.get(k, dropped.get(k)) for k in old} == old


def row(raiz, part, name):
    [item] = [i for i in v2_record(raiz)[part] if i["name"] == name]
    return item


# ── the whole install ───────────────────────────────────────────────────────


def test_apps_become_folder_artifacts(install):
    raiz, home = install
    store = raiz / "artifacts"
    ai_head = tree_files(store / "ai-system")
    assert run(raiz, home)["status"] == "finished"
    # in its own folder artifact: one manifest commit, the user's edit left uncommitted
    assert manifest(store / "ai-system") == {"name": "ai-system", "title": "Ai-System", "start": ["node", "server.mjs"],
                                             "port": 63181, "strip_prefix": True}
    assert messages(store / "ai-system")[0] == b"Record how it starts"
    assert tree_files(store / "ai-system")["server.mjs"] == ai_head["server.mjs"] == b"// ai server\n"
    assert (store / "ai-system" / "server.mjs").read_bytes() == b"// ai server, edited and never committed\n"
    # in a subfolder: cwd relative, strip_prefix false left out
    assert manifest(store / "studio") == {"name": "studio", "title": "Studio", "start": ["sh", "build.sh"],
                                          "port": 60001, "cwd": "site"}
    # a plain folder of the store: imported, the original to the backup, $PORT through sh -c
    plain = manifest(store / "plain-app")
    assert plain["start"] == ["sh", "-c", DOLLAR] and plain["strip_prefix"] is True and "port" not in plain
    assert messages(store / "plain-app") == [b"Import plain-app"]
    assert (raiz / BACKUP / "artifacts" / "plain-app" / "app.py").read_bytes() == b"print('plain')\n"
    assert (store / "plain-app" / "data" / "rows.json").read_bytes() == b"[1, 2]\n"
    # outside the store, and an app named apart from its folder: pointers
    ext = manifest(store / "ext-app")
    assert ext == {"name": "ext-app", "title": "ext-app", "start": ["sh", "-c", LONG], "port": 62787,
                   "strip_prefix": True, "cwd": str(home / "Programming" / "ext-app")}
    assert sorted(os.listdir(store / "ext-app")) == [".git", "artifact.json"]
    assert messages(store / "ext-app") == [b"Point at the app's folder"]
    assert manifest(store / "studio-alias")["cwd"] == str(store / "studio" / "site")
    # the app manager reads them back, command for command
    original = json.loads((raiz / BACKUP / "apps.json").read_bytes())
    gestor = apps.AppManager(raiz)
    assert sorted(gestor._read()) == ["ai-system", "ext-app", "plain-app", "studio", "studio-alias"]
    for name, entry in gestor._read().items():
        assert entry["command"] == original[name]["command"], name
        assert Path(entry["cwd"]) == Path(original[name]["cwd"]), name
        assert entry["strip_prefix"] is original[name]["strip_prefix"], name
    assert gestor._read()["plain-app"]["port"] is None
    assert gestor.target("ext-app") is None and gestor.registered("gone") is None


@pytest.mark.parametrize(("name", "reason"), [
    ("gone", "app 'gone': its folder does not exist"),
    ("bad--name", "app 'bad--name': the name must be lowercase letters"),
    ("api", "app 'api': the name 'api' is reserved"),
    ("taken-dir", "app 'taken-dir': the name 'taken-dir' is taken"),
])
def test_an_app_that_cannot_move_is_skipped_with_its_reason(install, name, reason):
    raiz, home = install
    store_before = snap(raiz / "artifacts" / "taken-dir")
    run(raiz, home)
    item = row(raiz, "apps", name)
    assert item["result"] == "skipped" and item["reason"].startswith(reason), item
    assert snap(raiz / "artifacts" / "taken-dir") == store_before
    assert not artifact_store.is_folder(raiz / "artifacts", name)


def test_keep_is_recorded_never_mapped(install):
    raiz, home = install
    run(raiz, home)
    assert row(raiz, "apps", "ai-system")["keep"] is True
    for folder in (raiz / "artifacts").iterdir():
        if artifact_store.is_folder(raiz / "artifacts", folder.name):
            assert "mode" not in manifest(folder) and "keep" not in manifest(folder)


def test_the_external_folder_is_never_written(install):
    raiz, home = install
    before = snap(home)
    run(raiz, home)
    assert snap(home) == before


def test_loose_files_become_folder_artifacts(install):
    raiz, home = install
    store = raiz / "artifacts"
    run(raiz, home)
    report = store / "report"
    assert (report / "index.html").read_bytes() == b"<h1>Report</h1>\n"
    assert manifest(report) == {"name": "report", "title": "report.html", "runtime": "static", "entry": "index.html"}
    assert messages(report) == [b"Fold report.html"]
    assert artifact_store.entry_file(store, "report") == report / "index.html"
    assert (store / "old" / "index.html").read_bytes() == b"<p>old</p>\n"
    assert manifest(store / "chart")["entry"] == "chart.svg"
    assert (store / "logo" / "logo.png").read_bytes() == PNG
    assert manifest(store / "logo")["entry"] == "logo.png"
    assert "entry" not in manifest(store / "notes") and manifest(store / "notes")["runtime"] == "static"
    assert (store / "data" / "data.json").read_bytes() == b'{"rows": []}\n'
    # a page that names a sibling loose file takes a copy of it
    assert sorted(os.listdir(store / "dashboard")) == [".git", "artifact.json", "data.json", "index.html"]
    assert row(raiz, "loose", "dashboard.html")["siblings"] == ["data.json"]
    for name in ("report.html", "old.htm", "chart.svg", "logo.png", "notes.md", "data.json", "dashboard.html"):
        assert not os.path.lexists(store / name), name
        assert row(raiz, "loose", name)["result"] == "folded", name


def test_what_stays_loose_and_the_fixup_copy(install):
    raiz, home = install
    store = raiz / "artifacts"
    before = snap(raiz)
    run(raiz, home)
    after = snap(raiz)
    for rel in ("artifacts/working-board.json", "artifacts/link.html", "artifacts/.DS_Store",
                "custom-tools/working_board.json"):
        assert after[rel] == before[rel], rel
    assert row(raiz, "loose", "link.html")["reason"] == "the file is a symlink"
    assert row(raiz, "loose", "working-board.json")["reason"].startswith("the custom tool 'working_board' names it")
    # byte-identical to the copy v1 put into codeworld: to the backup only
    item = row(raiz, "loose", "codeworld.html")
    assert item["kind"] == "backup" and item["result"] == "backup"
    assert (raiz / BACKUP / "artifacts" / "codeworld.html").read_bytes() == b"<h1>CodeWorld</h1>\n"
    assert not os.path.lexists(store / "codeworld.html") and not os.path.lexists(store / "codeworld-2")


def test_an_edited_fixup_copy_is_folded(install):
    raiz, home = install
    _write(raiz / "artifacts" / "codeworld.html", "<h1>CodeWorld, edited</h1>\n")
    run(raiz, home)
    item = row(raiz, "loose", "codeworld.html")
    assert item["kind"] == "fold" and item["slug"] == "codeworld-2"
    assert (raiz / "artifacts" / "codeworld-2" / "index.html").read_bytes() == b"<h1>CodeWorld, edited</h1>\n"


@pytest.mark.parametrize(("name", "slug", "lost"), [
    ("report.html", "report", None),
    ("old.htm", "old", "/p/old--page cannot become its name: the name must be"),
    ("chart.svg", "chart", "/p/chart- cannot become its name: the name must be"),
    ("notes.md", "notes", "/p/api cannot become its name: the name 'api' is reserved"),
    ("data.json", "data", "/p/ai-system cannot become its name: the name 'ai-system' is taken"),
    ("logo.png", "logo", None),
])
def test_a_link_names_its_folder_or_is_recorded_lost(install, name, slug, lost):
    raiz, home = install
    run(raiz, home)
    item = row(raiz, "loose", name)
    assert item["slug"] == slug
    if lost is None:
        assert item["link_lost"] is None
    else:
        assert item["link_lost"].startswith(lost), item["link_lost"]


def test_a_link_too_long_for_the_owner_is_lost(install):
    raiz, home = install
    links = json.loads((raiz / "publicados.json").read_bytes())
    links["r" * 30] = "logo.png"
    _write(raiz / "publicados.json", json.dumps(links))
    run(raiz, home, owner="a" * 32 + "-9999")
    item = row(raiz, "loose", "logo.png")
    assert item["slug"] == "logo" and "too long" in item["link_lost"]


def test_visibility_is_kept_and_adopted(install):
    raiz, home = install
    run(raiz, home)
    data = json.loads((raiz / "visibility.json").read_bytes())
    # a linked file was public: every folded one with a link, kept or lost
    for slug in ("report", "old", "chart", "notes", "data"):
        assert data["names"][slug] == {"public": True, "scan": None}, slug
    assert "logo" not in data["names"] and "dashboard" not in data["names"]
    # the old apps' public flags, once, before apps.json moves, and only for
    # an app that became a folder artifact: `gone` is skipped, so never adopted
    assert data["names"]["ext-app"] == {"public": True, "scan": None}
    assert "gone" not in data["names"]
    assert data["migrated_app_flags"] is True
    # a choice already there stays; a leftover of a deleted artifact goes
    assert data["names"]["ai-system"]["public"] is False
    assert "deleted-page" not in data["names"]
    assert v2_record(raiz)["visibility"]["dropped"] == {"deleted-page": {"public": True, "scan": None}}


def test_a_fold_with_siblings_is_never_made_public(install):
    """Ruling 8/9 of S-033: a sibling copied in would go public with the
    page, so a linked page that took siblings stays private, and says so."""
    raiz, home = install
    links = json.loads((raiz / "publicados.json").read_bytes())
    _write(raiz / "publicados.json", json.dumps({**links, "dash": "dashboard.html"}))
    run(raiz, home)
    item = row(raiz, "loose", "dashboard.html")
    assert item["slug"] == "dash" and item["siblings"] == ["data.json"]
    assert item["visibility"] == "kept private: siblings data.json"
    names = json.loads((raiz / "visibility.json").read_bytes())["names"]
    assert "dash" not in names
    assert "dash" not in v2_record(raiz)["visibility"]["links_planned"]
    # a linked fold with no sibling is still adopted, and says nothing
    assert names["report"] == {"public": True, "scan": None} and row(raiz, "loose", "report.html")["visibility"] is None


def test_the_flags_marker_already_set_adopts_no_app(install):
    raiz, home = install
    vis = publishing.Visibility(raiz / "visibility.json")
    assert vis.adopt_public([], mark_flags=True) == []
    run(raiz, home)
    names = json.loads((raiz / "visibility.json").read_bytes())["names"]
    assert "ext-app" not in names and "gone" not in names
    assert v2_record(raiz)["visibility"]["marker_ours"] is False


def test_canvas_follows_the_file_it_shows(install):
    raiz, home = install
    run(raiz, home)
    assert (raiz / "canvas.json").read_bytes() == b'{"show": "report", "at": 123.5}\n'


def test_canvas_on_a_fixup_copy_follows_its_artifact(install):
    raiz, home = install
    _write(raiz / "canvas.json", '{"show": "codeworld.html", "at": 1}\n')
    run(raiz, home)
    assert json.loads((raiz / "canvas.json").read_bytes()) == {"show": "codeworld", "at": 1}


def test_the_registries_retire_into_the_backup(install):
    raiz, home = install
    registry, links = (raiz / "apps.json").read_bytes(), (raiz / "publicados.json").read_bytes()
    result = run(raiz, home)
    assert not os.path.lexists(raiz / "apps.json") and not os.path.lexists(raiz / "publicados.json")
    assert (raiz / BACKUP / "apps.json").read_bytes() == registry
    assert (raiz / BACKUP / "publicados.json").read_bytes() == links
    assert [r["name"] for r in result["registries"]] == ["apps.json", "publicados.json"]


def test_no_byte_is_lost(install):
    raiz, home = install
    before = files_of(raiz)
    run(raiz, home)
    _nothing_lost(raiz, before)


def test_v1_stays_finished_for_the_tools_retirement(install):
    raiz, home = install
    v1 = (raiz / "artifacts-migration" / "record.json").read_bytes()
    result = run(raiz, home)
    assert result["v1"]["status"] == "done"
    assert (raiz / "artifacts-migration" / "record.json").read_bytes() == v1
    assert artifact_migration._load_record(raiz / "artifacts-migration" / "record.json")["finished"] is True
    # once v2 has a record, v1 never runs again
    assert run(raiz, home)["v1"] is None


def test_the_log_gets_one_line_per_migration(install):
    raiz, home = install
    lines = []
    run(raiz, home, log=lines.append)
    assert lines == [("artifacts migration v2: 2 amended, 2 pointer, 1 imported, 7 folded, 1 backup, "
                      "6 skipped, 0 failed")]
    run(raiz, home, log=lines.append)
    assert len(lines) == 1


# ── idempotent, busy, blocked ───────────────────────────────────────────────


def test_a_second_run_writes_nothing(install):
    raiz, home = install
    run(raiz, home)
    before = (snap(raiz), snap(home))
    assert run(raiz, home)["status"] == "done"
    assert (snap(raiz), snap(home)) == before


def test_a_busy_lock_writes_nothing(install):
    if fcntl is None:  # pragma: no cover
        pytest.skip("no file lock on Windows")
    raiz, home = install
    (raiz / "artifacts-migration.lock").touch()
    before = snap(raiz)
    fd = os.open(raiz / "artifacts-migration.lock", os.O_WRONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        assert run(raiz, home) == {"status": "busy"}
        with pytest.raises(artifact_migration.Busy):
            artifact_migration.fold_loose(raiz, "working-board.json")
        assert artifact_migration.rollback_v2(raiz)["status"] in ("busy", "no_record")
    finally:
        os.close(fd)
    assert snap(raiz) == before


def test_an_unreadable_apps_json_is_blocked_with_nothing_written(install):
    raiz, home = install
    _write(raiz / "apps.json", "{not json")
    before = (snap(raiz), snap(home))
    lines = []
    result = run(raiz, home, log=lines.append)
    assert result["status"] == "blocked" and result["reason"].startswith("apps.json cannot be read")
    after = snap(raiz)
    after.pop("artifacts-migration.lock")
    assert (after, snap(home)) == ({k: v for k, v in before[0].items() if k != "artifacts-migration.lock"},
                                   before[1])
    assert lines == [f"artifacts migration v2 blocked: {result['reason']}; it runs again at the next start"]


def test_a_fresh_install_finishes_with_nothing_to_do(tmp_path):
    raiz = tmp_path / "raiz"
    result = run(raiz, tmp_path / "home")
    assert result["status"] == "finished" and result["apps"] == [] and result["loose"] == []
    assert result["registries"] == []


# ── one failed item never stops the run ─────────────────────────────────────


def test_a_failed_item_is_recorded_and_the_rest_goes_on(install, monkeypatch):
    raiz, home = install
    store = raiz / "artifacts"
    real = artifact_store.import_folder

    def broken(folder, manifest, message):
        if message == "Fold old.htm":
            raise OSError("disk says no")
        return real(folder, manifest, message)

    with monkeypatch.context() as m:
        m.setattr(artifact_store, "import_folder", broken)
        result = run(raiz, home)
    assert result["status"] == "incomplete"
    item = row(raiz, "loose", "old.htm")
    assert item["result"] == "failed" and item["reason"] == "OSError: disk says no"
    assert artifact_store.is_folder(store, "report") and artifact_store.is_folder(store, "ext-app")
    # nothing moves while a fold failed: originals and registries stay
    assert (store / "report.html").is_file() and (raiz / "apps.json").is_file()
    assert run(raiz, home)["status"] == "finished"
    assert (store / "old" / "index.html").read_bytes() == b"<p>old</p>\n"
    assert not os.path.lexists(store / "report.html")


@pytest.mark.parametrize("taken", ["artifacts-migration/v2/backup/artifacts/report.html",
                                   "artifacts-migration/v2/backup/apps.json"])
def test_a_backup_path_in_the_way_is_never_overwritten(install, taken):
    raiz, home = install
    _write(raiz / taken, "someone else's bytes\n")
    original = (raiz / taken.replace("artifacts-migration/v2/backup/", "")).read_bytes()
    result = run(raiz, home)
    assert result["status"] == "incomplete"
    assert (raiz / taken).read_bytes() == b"someone else's bytes\n"
    assert (raiz / taken.replace("artifacts-migration/v2/backup/", "")).read_bytes() == original
    name = Path(taken).name
    reason = row(raiz, "loose", name)["reason"] if name.endswith(".html") else result["reason"]
    assert reason == f"FileExistsError: {name} is already in the way"


def test_an_invalid_manifest_skips_the_amend(install):
    raiz, home = install
    _write(raiz / "artifacts" / "ai-system" / "artifact.json", '{"name": "ai-system", "title": ""}\n')
    run(raiz, home)
    item = row(raiz, "apps", "ai-system")
    assert item["result"] == "skipped" and item["reason"].startswith("its artifact.json is not valid")


# ── crashes: every step completes on the rerun ──────────────────────────────


def _normal(raiz: Path) -> dict:
    """What a run leaves, without what differs between two installs."""
    base = str(raiz.parent)
    tree = {}
    for rel, (kind, data, _mtime) in snap(raiz).items():
        if "/.git/" in f"/{rel}/" and not rel.endswith("/.git") or rel == "artifacts-migration.lock":
            continue
        if rel == "artifacts-migration/v2/record.json":
            continue
        if isinstance(data, str):
            data = data.replace(base, "BASE")
        elif isinstance(data, bytes):
            data = data.replace(base.encode(), b"BASE")
        tree[rel] = (kind, data)
    store = raiz / "artifacts"
    commits = {s: messages(store / s) for s in os.listdir(store) if artifact_store.is_folder(store, s)}
    rec = v2_record(raiz)
    rows = sorted((p, i["name"], i["result"], i["slug"], i.get("reason")) for p in ("apps", "loose") for i in rec[p])
    return {"tree": tree, "commits": commits, "rows": rows, "status": rec["status"],
            "visibility": rec["visibility"], "registries": [r["name"] for r in rec["registries"]],
            "canvas": rec["canvas"]}


# The record saves of one run of `_install`: a crash after each one.
SAVES = 47


def _save_crash(nth):
    def arm(m, raiz):
        return _arm(m, artifact_migration, "_save_record", lambda p, rec: rec.get("version") == 2, nth=nth)
    return arm

STRIP = "Drop run keys no app registered"

CRASH_STEPS = [
    ("strip commit", lambda m, r: _arm(m, artifact_store, "write", lambda *a, **k: a[-1] == STRIP)),
    ("leftover drop", lambda m, r: _arm(m, publishing.Visibility, "drop", lambda *a, **k: True)),
    ("flags planned", lambda m, r: _arm(m, publishing.Visibility, "adopt_public", lambda *a, **k: k.get("mark_flags"))),
    ("manifest commit", lambda m, r: _arm(m, artifact_store, "write", lambda *a, **k: a[-1] == "Record how it starts")),
    ("pointer staged", lambda m, r: _arm(m, artifact_store, "create_bare", lambda *a, **k: True)),
    ("plain folder staged", lambda m, r: _arm(m, artifact_store, "import_folder", lambda *a: a[-1] == "Import plain-app")),
    ("plain folder to the backup", lambda m, r: _arm(m, os, "rename",
                                                     lambda s, d: Path(s) == r / "artifacts" / "plain-app")),
    ("plain folder into the store", lambda m, r: _arm(m, os, "rename",
                                                      lambda s, d: Path(d) == r / "artifacts" / "plain-app")),
    ("pointer into the store", lambda m, r: _arm(m, os, "rename", lambda s, d: Path(d) == r / "artifacts" / "ext-app")),
    ("loose staged", lambda m, r: _arm(m, artifact_store, "import_folder", lambda *a: a[-1] == "Fold report.html")),
    ("loose into the store", lambda m, r: _arm(m, os, "rename", lambda s, d: Path(d) == r / "artifacts" / "report")),
    ("links adopted", lambda m, r: _arm(m, publishing.Visibility, "adopt_public",
                                        lambda *a, **k: not k.get("mark_flags"))),
    ("loose original to the backup", lambda m, r: _arm(m, os, "rename",
                                                       lambda s, d: Path(s) == r / "artifacts" / "report.html")),
    ("canvas written", lambda m, r: _arm(m, os, "replace", lambda *a, **k: os.fsdecode(a[1]).endswith("/canvas.json"))),
    ("apps.json moved", lambda m, r: _arm(m, os, "rename", lambda s, d: Path(s) == r / "apps.json")),
    ("publicados.json moved", lambda m, r: _arm(m, os, "rename", lambda s, d: Path(s) == r / "publicados.json")),
    *[(f"record save #{n}", _save_crash(n)) for n in range(1, SAVES + 1)],
]


def test_the_save_count_is_every_save(tmp_path, monkeypatch):
    saves = []
    real = artifact_migration._save_record
    monkeypatch.setattr(artifact_migration, "_save_record", lambda p, rec: (saves.append(1), real(p, rec))[1])
    run(*_install(tmp_path))
    assert len(saves) == SAVES


@pytest.mark.parametrize("arm", [r[1] for r in CRASH_STEPS], ids=[r[0] for r in CRASH_STEPS])
def test_a_crash_after_each_step_completes_on_the_rerun(tmp_path, monkeypatch, arm):
    clean_raiz, clean_home = _install(tmp_path / "clean")
    run(clean_raiz, clean_home)
    raiz, home = _install(tmp_path / "crashed")
    before = files_of(raiz)
    with monkeypatch.context() as m:
        arm(m, raiz)
        with pytest.raises(Crash):
            run(raiz, home)
    _nothing_lost(raiz, before)
    assert run(raiz, home)["status"] == "finished"
    _nothing_lost(raiz, before)
    got, want = _normal(raiz), _normal(clean_raiz)
    assert set(got["tree"]) ^ set(want["tree"]) == set()
    assert [k for k in got["tree"] if got["tree"][k] != want["tree"][k]] == []
    assert got == want
    assert run(raiz, home)["status"] == "done"


# ── rollback ────────────────────────────────────────────────────────────────


def _outside_git(raiz: Path) -> dict:
    """Every entry outside `.git` folders, the lock, the trash and the v2 work folder."""
    out = {}
    for rel, (kind, data, _mtime) in snap(raiz).items():
        if ("/.git/" in f"/{rel}/" or rel.endswith(".git") or rel == "artifacts-migration.lock"
                or rel.startswith(("artifacts-trash", "artifacts-migration/v2"))):
            continue
        out[rel] = (kind, data)
    return out


def test_rollback_restores_every_byte(install):
    raiz, home = install
    before = _outside_git(raiz)
    run(raiz, home)
    assert artifact_migration.rollback_v2(raiz) == {"status": "rolled_back", "conflicts": []}
    after = _outside_git(raiz)
    assert sorted(set(after) ^ set(before)) == []
    assert [k for k in after if after[k] != before[k]] == []
    # the amended manifest went back in a commit; the made folders are in the trash
    assert messages(raiz / "artifacts" / "ai-system")[:2] == [b"Undo: record how it starts", b"Record how it starts"]
    trashed = sorted(p.name.split("-2026")[0].split("-20")[0] for p in (raiz / "artifacts-trash").iterdir())
    assert trashed == ["chart", "dashboard", "data", "ext-app", "logo", "notes", "old", "plain-app", "report",
                       "studio-alias"]
    # v2 stays off, and a second rollback writes nothing
    assert v2_record(raiz)["status"] == "rolled_back"
    snapshot = snap(raiz)
    assert run(raiz, home)["status"] == "rolled_back"
    assert artifact_migration.rollback_v2(raiz) == {"status": "rolled_back", "conflicts": []}
    after = snap(raiz)
    assert {k: v for k, v in after.items() if k != "artifacts-migration.lock"} == {
        k: v for k, v in snapshot.items() if k != "artifacts-migration.lock"}


def test_rollback_reports_a_path_taken_again(install):
    raiz, home = install
    run(raiz, home)
    _write(raiz / "apps.json", "{}\n")
    _write(raiz / "artifacts" / "report.html", "new\n")
    result = artifact_migration.rollback_v2(raiz)
    assert result["status"] == "conflicts"
    assert result["conflicts"][0].startswith("apps.json exists again: its backup stays at")
    assert any(c.startswith("artifacts/report.html exists again") for c in result["conflicts"])
    assert (raiz / "apps.json").read_bytes() == b"{}\n"
    assert (raiz / BACKUP / "apps.json").is_file()
    assert (raiz / "artifacts" / "report.html").read_bytes() == b"new\n"


def test_rollback_leaves_a_manifest_changed_since(install):
    raiz, home = install
    run(raiz, home)
    store = raiz / "artifacts"
    changed = {**manifest(store / "ai-system"), "port": 63999}
    artifact_store.write(store, "ai-system", [{"path": "artifact.json",
                                               "content": artifact_store.manifest_text(changed)}], "mine",
                         allow_run_keys=True)
    result = artifact_migration.rollback_v2(raiz)
    assert "artifacts/ai-system/artifact.json changed since the migration: left as it is" in result["conflicts"]
    assert manifest(store / "ai-system") == changed


def test_rollback_without_a_record(tmp_path):
    assert artifact_migration.rollback_v2(tmp_path) == {"status": "no_record", "conflicts": []}




# ── fold_loose: the panel's fold of one file ────────────────────────────────


def test_fold_loose_makes_a_folder_and_trashes_the_original(tmp_path):
    raiz = tmp_path / "raiz"
    store = raiz / "artifacts"
    _write(store / "weekly.html", "<script>fetch('rows.json')</script>\n")
    _write(store / "rows.json", "[]\n")
    _write(store / "weekly", "a file in the way\n")
    assert artifact_migration.fold_loose(raiz, "weekly.html", owner="ana") == {"name": "weekly-2",
                                                                                "siblings": ["rows.json"]}
    slug = "weekly-2"
    assert sorted(os.listdir(store / slug)) == [".git", "artifact.json", "index.html", "rows.json"]
    assert messages(store / slug) == [b"Fold weekly.html"]
    assert not os.path.lexists(store / "weekly.html") and (store / "rows.json").is_file()
    [trashed] = (raiz / "artifacts-trash").iterdir()
    assert trashed.name.startswith("weekly.html-") and trashed.read_bytes().startswith(b"<script>")
    assert not os.path.lexists(raiz / "artifacts-migration" / "fold" / slug)


@pytest.mark.parametrize(("name", "error"), [
    ("nope.html", LookupError),
    ("link.html", LookupError),
    ("board.json", ValueError),
    ("weekly", LookupError),
])
def test_fold_loose_refuses_with_nothing_written(tmp_path, name, error):
    raiz = tmp_path / "raiz"
    store = raiz / "artifacts"
    _write(store / "board.json", "{}\n")
    os.symlink(tmp_path / "x.html", store / "link.html")
    artifact_store.create(store, "weekly", "Weekly")
    _write(raiz / "custom-tools" / "board.json", json.dumps({"code": "read('board.json')"}))
    before = snap(raiz)
    with pytest.raises(error):
        artifact_migration.fold_loose(raiz, name)
    after = snap(raiz)
    after.pop("artifacts-migration.lock", None)
    assert after == before


def test_fold_loose_cleans_its_staging_on_failure(tmp_path, monkeypatch):
    raiz = tmp_path / "raiz"
    _write(raiz / "artifacts" / "a.html", "<p>a</p>\n")
    monkeypatch.setattr(artifact_store, "import_folder", lambda *a: (_ for _ in ()).throw(OSError("full")))
    with pytest.raises(OSError):
        artifact_migration.fold_loose(raiz, "a.html")
    assert (raiz / "artifacts" / "a.html").is_file()
    assert os.listdir(raiz / "artifacts-migration" / "fold") == []


def test_a_pointer_repo_holds_only_its_manifest(install):
    raiz, home = install
    run(raiz, home)
    repo = Repo(str(raiz / "artifacts" / "ext-app"))
    assert [p for p, _ in repo.open_index().items()] == [b"artifact.json"]


# ── an app item that could never succeed (S-033, review 1) ──────────────────


def _bare_install(base: Path, apps_json: dict | None = None) -> tuple[Path, Path]:
    raiz, home = base / "raiz", base / "home"
    _write(raiz / "artifacts-migration" / "record.json", json.dumps({"version": 1, "finished": True, "items": []}))
    if apps_json is not None:
        _write(raiz / "apps.json", json.dumps(apps_json))
    return raiz, home


def _quiet(gestor, monkeypatch) -> list:
    launched = []
    monkeypatch.setattr(gestor, "_start_process", lambda nombre, entrada: launched.append(nombre))
    return launched


def no_git_amend(tmp_path, monkeypatch):
    store = tmp_path / "raiz" / "artifacts"
    _write(store / "myapp" / "artifact.json", json.dumps(
        {"name": "myapp", "title": "My app", "runtime": "python", "mode": "always"}))
    _write(store / "myapp" / "server.py", "print('mine')\n")
    raiz, home = _bare_install(tmp_path, {"myapp": {"command": "python3 server.py", "cwd": str(store / "myapp"),
                                                    "port": 61010}})
    assert run(raiz, home)["status"] == "finished"
    assert run(raiz, home)["status"] == "done"
    item = row(raiz, "apps", "myapp")
    assert item["kind"] == "import" and item["result"] == "imported"
    # its own keys kept, a run key no app vouched for gone, the registry's start in
    assert manifest(store / "myapp") == {"name": "myapp", "title": "My app", "runtime": "python",
                                         "start": ["python3", "server.py"], "port": 61010}
    assert messages(store / "myapp") == [b"Import myapp"]
    assert apps.AppManager(raiz).registered("myapp")["command"] == "python3 server.py"
    assert not os.path.lexists(raiz / "apps.json")


def git_without_commits(tmp_path, monkeypatch):
    store = tmp_path / "raiz" / "artifacts"
    _write(store / "empty" / "artifact.json", json.dumps({"name": "empty", "title": "Empty"}))
    _write(store / "empty" / "index.html", "<p>e</p>\n")
    Repo.init(str(store / "empty")).close()
    raiz, home = _bare_install(tmp_path, {"empty": {"command": "python3 -m http.server", "cwd": str(store / "empty")}})
    assert run(raiz, home)["status"] == "finished"
    assert row(raiz, "apps", "empty")["kind"] == "import"
    assert apps.AppManager(raiz).registered("empty")["command"] == "python3 -m http.server"


def canvas_while_an_app_fails(tmp_path, monkeypatch):
    external = tmp_path / "home" / "ext"
    _write(external / "x.py", "print(1)\n")
    raiz, home = _bare_install(tmp_path, {"ext": {"command": "python3 x.py", "cwd": str(external)}})
    _write(raiz / "artifacts" / "page.html", "<p>page</p>\n")
    canvas = _write(raiz / "canvas.json", '{"show": "page.html", "at": 1}\n').read_bytes()
    with monkeypatch.context() as m:
        m.setattr(artifact_store, "create_bare", lambda *a, **k: (_ for _ in ()).throw(OSError("full")))
        assert run(raiz, home)["status"] == "incomplete"
    assert not os.path.lexists(raiz / "artifacts" / "page.html")
    assert json.loads((raiz / "canvas.json").read_bytes())["show"] == "page"
    assert run(raiz, home)["status"] == "finished"
    assert json.loads((raiz / "canvas.json").read_bytes())["show"] == "page"
    assert len(v2_record(raiz)["canvas"]) == 1
    assert artifact_migration.rollback_v2(raiz)["status"] == "rolled_back"
    assert (raiz / "canvas.json").read_bytes() == canvas


def gestor_start_on_no_history(tmp_path, monkeypatch):
    store = tmp_path / "artifacts"
    _write(store / "nohist" / "artifact.json", json.dumps({"name": "nohist", "title": "No history"}))
    _write(store / "nohist" / "index.html", "<p>n</p>\n")
    g = apps.AppManager(tmp_path, wait=0, artifacts_root=store, vetted=lambda: True)
    launched = _quiet(g, monkeypatch)
    # AppManager.start probes the port (is_listening): it stays below every system's ephemeral range (macOS 49152, Linux 32768),
    # where a listener another test or process got from the system could hold it.
    g.start("nohist", command="python3 -m http.server $PORT", port=31011)
    assert launched == ["nohist"] and g.registered("nohist")["command"] == "python3 -m http.server $PORT"
    assert messages(store / "nohist") == [b"Record how it starts", b"Start its history"]
    assert tree_files(store / "nohist")["index.html"] == b"<p>n</p>\n"


def gestor_remove_on_no_history(tmp_path, monkeypatch):
    store = tmp_path / "artifacts"
    _write(store / "nohist" / "artifact.json", json.dumps({"name": "nohist", "title": "No history",
                                                            "start": ["python3", "x.py"]}))
    g = apps.AppManager(tmp_path, wait=0, artifacts_root=store, vetted=lambda: True)
    before = snap(store)
    with pytest.raises(ValueError, match="no existe la app 'nohist'"):
        g.remove("nohist")
    assert snap(store) == before


def gestor_start_on_an_unsafe_folder(tmp_path, monkeypatch):
    store = tmp_path / "artifacts"
    _write(store / "linked" / "artifact.json", json.dumps({"name": "linked", "title": "Linked"}))
    os.symlink(tmp_path, store / "linked" / "out")
    g = apps.AppManager(tmp_path, wait=0, artifacts_root=store, vetted=lambda: True)
    launched = _quiet(g, monkeypatch)
    before = snap(store)
    with pytest.raises(ValueError, match="symlink"):
        g.start("linked", command="python3 x.py", port=31012)  # below the ephemeral range, as above
    assert snap(store) == before and launched == []


NEVER_SUCCEED = [
    (("amend of an in-store folder with artifact.json and no `.git` fails on every start, and the app vanishes "
     "from the list"), no_git_amend),
    ("extra: a `.git` with no commits is imported too", git_without_commits),
    (("while any app item fails, `_loose_files` has already moved the originals to the backup but `_canvas` is "
     "skipped, so canvas.json names a file that is gone"), canvas_while_an_app_fails),
    (('`AppManager.start` (`_record`) and `AppManager.remove` on such a folder raise "has no history" where base worked '
     "through apps.json: start"), gestor_start_on_no_history),
    (('`AppManager.start` (`_record`) and `AppManager.remove` on such a folder raise "has no history" where base worked '
     "through apps.json: remove"), gestor_remove_on_no_history),
    ("extra: a history refused by the import rules writes nothing", gestor_start_on_an_unsafe_folder),
]


@pytest.mark.parametrize("case", [r[1] for r in NEVER_SUCCEED], ids=[r[0] for r in NEVER_SUCCEED])
def test_an_app_item_that_could_never_succeed(case, tmp_path, monkeypatch):
    case(tmp_path, monkeypatch)
