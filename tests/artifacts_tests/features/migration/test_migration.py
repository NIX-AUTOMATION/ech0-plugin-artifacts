"""The migration of the old artifacts into the store (S-021-b).

`_fake_install` copies the inventory read on Hector's Mac on 2026-09-26:
the old apps folder, CodeWorld, the reminders app, the Remote Computer's
folder, loose files, the custom tools that address apps by name, apps.json,
a git repo outside the app data folder (Artifact Studio) and a folder inside
a repo with no commits (spec-hielo). Every test runs with no `git` on PATH,
`subprocess.Popen` refused and a hostile HOME git config.

Non-ASCII names are written as escapes.
"""

import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
from dulwich import porcelain
from dulwich.index import validate_path_element_hfs, validate_path_element_ntfs
from dulwich.object_store import iter_tree_contents
from dulwich.repo import Repo

from ech0_plugin.platform import paths as core_paths
from backend.adapters.runner import runs as apps
from backend.adapters.git import store as artifact_store
from backend.adapters.files import loose_files as artifacts
from backend.adapters import migration as artifact_migration
from backend.adapters import migration_v1  # v1 lives there (phase 7d)

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

HOSTILE = (
    "[init]\n\tdefaultBranch = trunk\n[commit]\n\tgpgsign = true\n[format]\n\tsignoff = true\n"
    "[core]\n\tautocrlf = true\n\thooksPath = /nonexistent\n[user]\n\tname = Someone\n\temail = me@x\n"
)
ANCHOR = "path.join(HERE, '..', 'artifacts', 'codeworld.html')"
CODEWORLD_SERVER = (
    "import path from 'node:path';\nconst HERE = import.meta.dirname;\n"
    f"const PAGE = {ANCHOR};\nserve(PAGE);\n"
)
TOOLS = {
    "visor_ds_control": "fetch('http://127.0.0.1:8767/app/visor-ds/__voice')",
    "estudio": "fetch('http://127.0.0.1:8767/app/estudio/__cmd')",
    "spec_hielo": "fetch('http://127.0.0.1:8767/app/spec-hielo/__cmd')",
    "agents_control": 'http.request({ host: "127.0.0.1", port: 8767, path: "/app/agents/__voice" })',
    "codeworld": "const BASE = 'http://127.0.0.1:8767/app/codeworld/api';",
    "working_board": "const DIR = path.join(HOME, 'Library/Application Support/ECH0/artifacts');\n"
                     "const DB = path.join(DIR, 'working-board.json');",
}
# The real codeworld tool's sentence: the agent shows the loose page by name.
CODEWORLD_SAYS = ("Si responde que no hay visor abierto, muestra codeworld.html con artifacts_show "
                  "y reintenta.")
SLUGS = ["agents", "codeworld", "estudio", "parchis", "presentacion", "reminders-app", "spec-hielo",
         "vision", "visor-ds"]


@pytest.fixture(autouse=True)
def no_git(tmp_path, monkeypatch):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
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


def _repo_commit(folder: Path, paths, message=b"First"):
    repo = Repo(str(folder))
    repo.hooks.clear()
    repo.get_worktree().stage(paths)
    return repo.get_worktree().commit(message=message, author=b"Hector <h@x>", committer=b"Hector <h@x>",
                                      no_verify=True, sign=False, config=repo.get_config())


def _worlds(project: Path, ensure_ascii=False) -> str:
    """The real `codeworld-app/data/worlds.json` shape: a world whose
    project watches CodeWorld's own folder."""
    world = {"id": "a0c38943", "name": "codeworld-app", "createdAt": "2026-09-18T18:00:00.000Z",
             "projects": [{"id": "b1", "name": "codeworld-app", "path": str(project)}], "links": []}
    return json.dumps({"version": 1, "worlds": [world]}, indent=2, ensure_ascii=ensure_ascii) + "\n"


def _fake_install(base: Path, monkeypatch=None):
    raiz, home = base / "raiz", base / "home"
    for name in ("agents", "visor-design-system", "parchis", "presentacion"):
        _write(raiz / "artefactos" / name / "index.html", f"<h1>{name}</h1>\n")
        _write(raiz / "artefactos" / name / "server.mjs", f"// {name} server\n")
    _write(raiz / "artefactos" / "visor-design-system" / "logo.svg", "<svg/>")
    _write(raiz / "artefactos" / "vision" / "vision.html", "<h1>vision</h1>\n")
    _write(raiz / "codeworld-app" / "server.mjs", CODEWORLD_SERVER)
    _write(raiz / "codeworld-app" / "data" / "worlds.json", _worlds(raiz / "codeworld-app"))
    _write(raiz / "codeworld-app" / "data" / "mapping" / "a1" / "prompt.md",
           f"Map the project at {raiz / 'codeworld-app'}.\n")
    _write(raiz / "codeworld-app" / "lib" / "http.mjs", "export {};\n")
    _write(raiz / "codeworld-app" / "tool" / "codeworld.js", "// tool\n")
    _write(raiz / "reminders-app" / "app.py", "print('reminders')\n")
    _write(raiz / "reminders-app" / "reminders.json", "[]\n")
    _write(raiz / "apps" / "screen-share" / "x", "screen\n")
    _write(raiz / "artifacts" / "codeworld.html", "<h1>CodeWorld</h1>\n")
    os.symlink(base / "gone" / "whatsapp-watcher.html", raiz / "artifacts" / "whatsapp-watcher.html")
    _write(raiz / "artifacts" / "working-board.json", '{"items": []}\n')
    _write(raiz / "artifacts" / "published.html", "<h1>published</h1>\n")
    _write(raiz / "publicados.json", '{"old-page": "published.html"}\n')
    for name, code in TOOLS.items():
        tool = {"name": name, "language": "js", "code": code}
        if name == "codeworld":
            tool = {"name": name, "description": CODEWORLD_SAYS, "language": "js", "code": code}
        _write(raiz / "custom-tools" / f"{name}.json", json.dumps(tool, indent=2))
    registry = {
        "agents": {"command": "node server.mjs", "cwd": str(raiz / "artefactos" / "agents"), "keep": False,
                   "port": 56281, "public": True, "strip_prefix": True},
        "artifact-studio": {"command": "python3 -m http.server $PORT --bind 127.0.0.1",
                            "cwd": str(home / "Programming" / "artifact-studio" / "studio"), "keep": False,
                            "port": 60766, "public": False, "strip_prefix": True},
        "codeworld": {"command": "node server.mjs", "cwd": str(raiz / "codeworld-app"), "keep": True,
                      "port": 51233, "public": True, "strip_prefix": False},
        "nix-design-system": {"command": "node server.mjs",
                              "cwd": str(raiz / "artefactos" / "visor-design-system"), "keep": True,
                              "port": 59980, "public": True, "strip_prefix": True},
    }
    _write(raiz / "apps.json", json.dumps(registry, indent=2) + "\n")

    studio = home / "Programming" / "artifact-studio"
    _write(studio / "README.md", "# Studio\n")
    _write(studio / ".gitignore", "node_modules/\n")
    _write(studio / "studio" / "index.html", "<h1>studio</h1>\n")
    Repo.init(str(studio), default_branch=b"main").close()
    _repo_commit(studio, ["README.md", ".gitignore", "studio/index.html"])
    _write(studio / "README.md", "# Studio, edited and never committed\n")
    hook = _write(studio / ".git" / "hooks" / "post-commit", f"#!/bin/sh\ntouch {base / 'hook-ran'}\n")
    hook.chmod(0o755)
    with open(studio / ".git" / "config", "a") as f:
        f.write("[commit]\n\tgpgsign = true\n")

    nix = home / "Programming" / "NIX"
    nix.mkdir(parents=True)
    Repo.init(str(nix), default_branch=b"main").close()
    _write(nix / "spec-hielo" / "index.html", "<h1>spec</h1>\n")
    _write(nix / "spec-hielo" / "server.mjs", "// spec server\n")
    _write(home / ".gitconfig", HOSTILE)
    if monkeypatch is not None:
        monkeypatch.setenv("HOME", str(home))
    return raiz, home


@pytest.fixture
def install(tmp_path, monkeypatch):
    return _fake_install(tmp_path, monkeypatch)


def snap(root: Path) -> dict:
    """Every entry under `root`: (kind, bytes or link target, mtime_ns)."""
    out = {}
    for top, dirs, files in os.walk(root):
        for name in dirs + files:
            path = Path(top, name)
            info = os.lstat(path)
            rel = path.relative_to(root).as_posix()
            if stat.S_ISLNK(info.st_mode):
                out[rel] = ("link", os.readlink(path), info.st_mtime_ns)
            elif stat.S_ISDIR(info.st_mode):
                out[rel] = ("dir", None, info.st_mtime_ns)
            elif not stat.S_ISREG(info.st_mode):
                out[rel] = ("special", stat.S_IFMT(info.st_mode), info.st_mtime_ns)
            else:
                out[rel] = ("file", path.read_bytes(), info.st_mtime_ns)
    return out


def files_of(root: Path) -> dict:
    return {k: v[1] for k, v in snap(root).items() if v[0] == "file"}


def messages(folder: Path) -> list[bytes]:
    return [e.commit.message for e in Repo(str(folder)).get_walker()]


def tree_files(folder: Path, sha=None) -> dict:
    repo = Repo(str(folder))
    commit = repo[sha or repo.head()]
    out = {}
    for entry in iter_tree_contents(repo.object_store, commit.tree):
        out[entry.path.decode()] = repo[entry.sha].data
    return out


def record(raiz: Path) -> dict:
    return json.loads((raiz / "artifacts-migration" / "record.json").read_bytes())


def by_source(raiz: Path, rel: str) -> dict:
    [item] = [i for i in record(raiz)["items"] if i["source"] == str(raiz.parent / rel)]
    return item


def migrate(raiz, home):
    return migration_v1.migrate_v1(raiz, home)


# ── the whole inventory ─────────────────────────────────────────────────────


def test_every_artifact_becomes_a_folder_artifact(install, tmp_path):
    raiz, home = install
    before = files_of(raiz)
    result = migrate(raiz, home)
    store = raiz / "artifacts"
    assert result["status"] == "finished" and result["finished"] is True
    assert sorted(p.name for p in store.iterdir() if p.is_dir() and not p.is_symlink()) == SLUGS
    for slug in SLUGS:
        assert artifact_store.is_folder(store, slug), slug
        assert (store / slug / ".git" / "HEAD").read_bytes() == b"ref: refs/heads/main\n", slug
    names = {"agents": "agents", "codeworld": "codeworld", "estudio": "artifact-studio",
             "parchis": "parchis", "presentacion": "presentacion", "reminders-app": "reminders-app",
             "spec-hielo": "spec-hielo", "vision": "vision", "visor-ds": "nix-design-system"}
    for slug, name in names.items():
        log = messages(store / slug)
        first = log[-1] if slug != "estudio" else log[-2]
        assert first == f"Import {name}".encode(), slug
    # The import commit holds the original files, byte for byte, and the manifest.
    for slug, rel in [("agents", "artefactos/agents"), ("parchis", "artefactos/parchis"),
                      ("presentacion", "artefactos/presentacion"), ("vision", "artefactos/vision"),
                      ("visor-ds", "artefactos/visor-design-system"), ("reminders-app", "reminders-app")]:
        original = {k[len(rel) + 1:]: v for k, v in before.items() if k.startswith(rel + "/")}
        committed = tree_files(store / slug)
        assert committed.pop("artifact.json")
        assert committed == original, slug
    spec = tree_files(store / "spec-hielo")
    assert sorted(spec) == ["artifact.json", "index.html", "server.mjs"]
    assert not (store / "spec-hielo" / ".git" / "refs" / "heads" / "trunk").exists()
    runtimes = {r["name"]: (r["runtime"], r["viewable"]) for r in artifact_store.list_folders(store)}
    assert runtimes == {
        "agents": ("node", False), "codeworld": ("node", False), "estudio": ("static", True),
        "parchis": ("node", False), "presentacion": ("node", False), "reminders-app": ("python", False),
        "spec-hielo": ("node", False), "vision": ("static", True), "visor-ds": ("node", False),
    }
    manifests = {s: json.loads((store / s / "artifact.json").read_bytes()) for s in SLUGS}
    assert manifests["vision"] == {"name": "vision", "title": "vision", "runtime": "static", "entry": "vision.html"}
    assert manifests["estudio"] == {"name": "estudio", "title": "artifact-studio", "runtime": "static",
                                    "entry": "studio/index.html"}
    assert manifests["agents"] == {"name": "agents", "title": "agents"}
    rows = {i["slug"]: i for i in result["items"] if i["result"] == "imported"}
    assert sorted(rows) == SLUGS
    assert all(i["result"] in ("imported", "skipped") for i in result["items"])
    assert not (tmp_path / "hook-ran").exists()


def test_codeworld_takes_its_page_and_reads_it_from_its_folder(install):
    raiz, home = install
    migrate(raiz, home)
    folder = raiz / "artifacts" / "codeworld"
    assert messages(folder) == [b"Point paths at the artifact folder", b"Read the page from the artifact folder",
                                b"Import codeworld"]
    assert (folder / "codeworld.html").read_bytes() == b"<h1>CodeWorld</h1>\n"
    server = (folder / "server.mjs").read_text()
    assert server == CODEWORLD_SERVER.replace(ANCHOR, "path.join(HERE, 'codeworld.html')")
    # The codeworld tool tells the agent to show codeworld.html: it stays loose too.
    assert (raiz / "artifacts" / "codeworld.html").read_bytes() == b"<h1>CodeWorld</h1>\n"
    assert not os.path.lexists(raiz / "artifacts-migration" / "backup" / "artifacts" / "codeworld.html")
    item = by_source(raiz, "raiz/codeworld-app")
    assert item["fixup"] == {"page": "codeworld.html", "result": "copied", "backup": None,
                             "reason": "the custom tool 'codeworld' names it: the page was copied and the "
                                       "loose file stays"}
    assert len(item["commits"]) == 3
    # Its own data follows it; the other mentions are only listed.
    assert (folder / "data" / "worlds.json").read_bytes() == _worlds(folder).encode()
    old = str(raiz / "codeworld-app")
    assert item["mentions"] == [{"file": "data/mapping/a1/prompt.md", "path": old}]


def test_a_git_source_keeps_its_history(install, tmp_path):
    raiz, home = install
    studio = home / "Programming" / "artifact-studio"
    original = Repo(str(studio)).head()
    migrate(raiz, home)
    folder = raiz / "artifacts" / "estudio"
    repo = Repo(str(folder))
    head = repo[repo.head()]
    assert head.message == b"Import artifact-studio" and head.parents == [original]
    assert head.gpgsig is None and head.author == b"ECH0 <ech0@localhost>"
    assert messages(folder) == [b"Import artifact-studio", b"First"]
    # Only the manifest is new; the user's uncommitted edit stays uncommitted.
    committed = tree_files(folder)
    assert sorted(committed) == [".gitignore", "README.md", "artifact.json", "studio/index.html"]
    assert committed["README.md"] == b"# Studio\n"
    assert (folder / "README.md").read_bytes() == b"# Studio, edited and never committed\n"
    assert not (tmp_path / "hook-ran").exists()


def test_originals_outside_the_app_data_are_untouched(install):
    raiz, home = install
    before = snap(home)
    migrate(raiz, home)
    assert snap(home) == before


def test_no_original_byte_is_lost(install):
    raiz, home = install
    before = files_of(raiz)
    migrate(raiz, home)
    _assert_nothing_lost(raiz, before)
    backup = raiz / "artifacts-migration" / "backup"
    assert sorted(p.name for p in (backup / "artefactos").iterdir()) == [
        "agents", "parchis", "presentacion", "vision", "visor-design-system"]
    assert (backup / "codeworld-app" / "server.mjs").read_bytes() == CODEWORLD_SERVER.encode()
    assert (backup / "reminders-app" / "app.py").is_file()
    assert (backup / "apps.json").read_bytes() == before["apps.json"]
    assert not os.path.lexists(raiz / "artefactos")
    assert not os.path.lexists(raiz / "codeworld-app")


def _assert_nothing_lost(raiz: Path, before: dict, backup: str = "artifacts-migration/backup/") -> None:
    after = files_of(raiz)
    for rel, data in before.items():
        assert after.get(rel) == data or after.get(backup + rel) == data, rel


def test_apps_json_follows_the_artifacts(install):
    raiz, home = install
    original = json.loads((raiz / "apps.json").read_bytes())
    migrate(raiz, home)
    store = raiz / "artifacts"
    registry = json.loads((raiz / "apps.json").read_bytes())
    assert sorted(registry) == ["agents", "codeworld", "estudio", "spec-hielo", "visor-ds"]
    assert registry["agents"] == {**original["agents"], "cwd": str(store / "agents")}
    assert registry["codeworld"] == {**original["codeworld"], "cwd": str(store / "codeworld")}
    assert registry["estudio"] == {**original["artifact-studio"], "cwd": str(store / "estudio" / "studio")}
    assert registry["visor-ds"] == {**original["nix-design-system"], "cwd": str(store / "visor-ds")}
    assert registry["spec-hielo"] == {"command": "node server.mjs", "cwd": str(store / "spec-hielo"),
                                      "port": None, "strip_prefix": False, "keep": False, "public": False}
    assert stat.S_IMODE((raiz / "apps.json").stat().st_mode) == 0o600
    # Every app a custom tool calls is registered and runs in a folder artifact.
    called = set()
    for tool in (raiz / "custom-tools").iterdir():
        called |= set(re.findall(r"/app/([a-z0-9-]+)/", json.loads(tool.read_bytes())["code"]))
    assert called == {"agents", "codeworld", "estudio", "spec-hielo", "visor-ds"}
    for name in called:
        cwd = Path(registry[name]["cwd"])
        slug = cwd.relative_to(store).parts[0]
        assert artifact_store.is_folder(store, slug) and cwd.is_dir(), name
    # The panel's app manager reads manifests only: v2 records how each starts.
    assert apps.AppManager(raiz)._read() == {}


def test_tool_state_and_what_is_not_an_artifact_stay(install):
    raiz, home = install
    before = snap(raiz)
    migrate(raiz, home)
    after = snap(raiz)
    for rel in ("apps/screen-share", "apps/screen-share/x", "artifacts/working-board.json",
                "artifacts/whatsapp-watcher.html", "artifacts/published.html", "publicados.json",
                "custom-tools/working_board.json"):
        assert after[rel] == before[rel], rel
    store = raiz / "artifacts"
    assert artifact_migration._links(raiz) == {"old-page": "published.html"}
    assert (store / "published.html").is_file()
    reasons = {Path(i["source"]).name: i["reason"] for i in record(raiz)["items"] if i["result"] == "skipped"}
    assert reasons == {"whatsapp-watcher.html": "the page is a symlink",
                       "published.html": "the page is published at /p/: it stays loose for now"}


def test_a_second_run_changes_nothing(install):
    raiz, home = install
    migrate(raiz, home)
    before = (snap(raiz), snap(home))
    result = migrate(raiz, home)
    assert result["status"] == "done"
    assert (snap(raiz), snap(home)) == before


def test_a_run_while_another_holds_the_lock_writes_nothing(install):
    if fcntl is None:  # pragma: no cover
        pytest.skip("no file lock on Windows")
    raiz, home = install
    (raiz / "artifacts-migration.lock").touch()
    before = snap(raiz)
    fd = os.open(raiz / "artifacts-migration.lock", os.O_WRONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        assert migrate(raiz, home) == {"status": "busy"}
    finally:
        os.close(fd)
    assert snap(raiz) == before
    assert migrate(raiz, home)["status"] == "finished"


def test_the_log_gets_one_line_with_the_counts(install):
    raiz, home = install
    lines = []
    migration_v1.migrate_v1(raiz, home, log=lines.append)
    assert lines == ["artifacts migration: 9 imported, 2 skipped, 0 failed"]
    migration_v1.migrate_v1(raiz, home, log=lines.append)
    assert len(lines) == 1


# ── crashes: every step resumes ─────────────────────────────────────────────


class Crash(BaseException):
    """Stands for the process dying: never caught as an Exception."""


def _normal(raiz: Path) -> dict:
    """What a run leaves, without what differs between two installs (the
    base path, commit times and shas)."""
    base = str(raiz.parent)
    tree = {}
    for rel, (kind, data, _mtime) in snap(raiz).items():
        if "/.git/" in f"/{rel}/" and not rel.endswith("/.git") or rel == "artifacts-migration.lock":
            continue
        if rel in ("apps.json", "artifacts-migration/record.json"):
            continue
        if isinstance(data, str):
            data = data.replace(base, "BASE")
        elif isinstance(data, bytes):
            data = data.replace(base.encode(), b"BASE")
        tree[rel] = (kind, data)
    store = raiz / "artifacts"
    commits = {s: messages(store / s) for s in os.listdir(store) if artifact_store.is_folder(store, s)}
    registry = (raiz / "apps.json").read_text().replace(base, "BASE")
    results = sorted((i["source"].replace(base, "BASE"), i["result"], i["slug"], i.get("reason"),
                      json.dumps(i["apps"]).replace(base, "BASE"))
                     for i in record(raiz)["items"])
    return {"tree": tree, "commits": commits, "apps": registry, "record": results,
            "finished": record(raiz)["finished"]}


def _arm(monkeypatch, target, name, when, nth=1):
    real = getattr(target, name)
    hits = []

    def wrapper(*args, **kwargs):
        if when(*args, **kwargs):
            hits.append(1)
            if len(hits) == nth:
                raise Crash(name)
        return real(*args, **kwargs)

    monkeypatch.setattr(target, name, wrapper)
    return real


def _backup_move(nth):
    def arm(m, raiz):
        return _arm(m, os, "rename", lambda s, d: "artifacts-migration/backup" in str(d), nth=nth)
    return arm


CRASH_STEPS = [
    ("staging copy", lambda m, r: _arm(m, shutil, "copytree", lambda s, d, **k: "staging" in str(d))),
    ("import commit", lambda m, r: _arm(m, artifact_store, "import_folder", lambda *a: True)),
    ("record placing", lambda m, r: _arm(m, migration_v1, "_save_record",
                                         lambda p, rec: any(i["state"] == "placing" for i in rec["items"]))),
    ("rename into the store", lambda m, r: _arm(m, os, "rename",
                                                lambda s, d: Path(d).parent == r / "artifacts")),
    ("record placed", lambda m, r: _arm(m, migration_v1, "_save_record",
                                        lambda p, rec: any(i["state"] == "placed" for i in rec["items"]))),
    ("apps.json backup", lambda m, r: _arm(m, shutil, "copy2",
                                           lambda s, d, **k: str(d).endswith("backup/apps.json"))),
    ("apps.json rewrite", lambda m, r: _arm(m, core_paths, "save_registry", lambda *a: True)),
    ("repoint commit", lambda m, r: _arm(m, artifact_store, "write",
                                         lambda *a, **k: a[-1] == "Point paths at the artifact folder")),
    *[(f"original moved #{n}", _backup_move(n)) for n in range(1, 8)],
    ("rmdir artefactos", lambda m, r: _arm(m, os, "rmdir", lambda p, *a, **k: Path(p).name == "artefactos")),
    ("record finished", lambda m, r: _arm(m, migration_v1, "_save_record",
                                          lambda p, rec: rec["finished"] is True)),
]


@pytest.mark.parametrize("arm", [r[1] for r in CRASH_STEPS], ids=[r[0] for r in CRASH_STEPS])
def test_crash_after_each_step_resumes(tmp_path, monkeypatch, arm):
    clean_raiz, clean_home = _fake_install(tmp_path / "clean", monkeypatch)
    migrate(clean_raiz, clean_home)
    raiz, home = _fake_install(tmp_path / "crashed", monkeypatch)
    before = files_of(raiz)
    with monkeypatch.context() as m:
        arm(m, raiz)
        with pytest.raises(Crash):
            migrate(raiz, home)
    _assert_nothing_lost(raiz, before)
    assert migrate(raiz, home)["status"] == "finished"
    _assert_nothing_lost(raiz, before)
    got, want = _normal(raiz), _normal(clean_raiz)
    assert set(got["tree"]) ^ set(want["tree"]) == set()
    assert [k for k in got["tree"] if got["tree"][k] != want["tree"][k]] == []
    assert got == want
    assert migrate(raiz, home)["status"] == "done"


# ── guards: one row each ────────────────────────────────────────────────────


def _item_of(raiz, path):
    [item] = [i for i in record(raiz)["items"] if i["source"] == str(path)]
    return item


def _skipped_untouched(raiz, home, folder, reason_part, setup=None):
    before = snap(folder) if not folder.is_symlink() else None
    registry = (raiz / "apps.json").read_bytes()
    result = migrate(raiz, home)
    item = _item_of(raiz, folder)
    assert item["result"] == "skipped" and reason_part in item["reason"], item
    if before is not None:
        assert snap(folder) == before
    return result, registry


def _foo(raiz, name="foo"):
    folder = raiz / "artefactos" / name
    _write(folder / "index.html", "<p>foo</p>")
    return folder


def _link_inside_file(raiz, home, tmp_path):
    folder = _foo(raiz)
    os.symlink("index.html", folder / "alias.html")
    _skipped_untouched(raiz, home, folder, "symlink (alias.html)")


def _link_outside_file(raiz, home, tmp_path):
    folder = _foo(raiz)
    _write(tmp_path / "secret.txt", "s")
    os.symlink(tmp_path / "secret.txt", folder / "secret.txt")
    _skipped_untouched(raiz, home, folder, "symlink (secret.txt)")


def _link_inside_dir(raiz, home, tmp_path):
    folder = _foo(raiz)
    (folder / "sub").mkdir()
    os.symlink("sub", folder / "alias")
    _skipped_untouched(raiz, home, folder, "symlink (alias)")


def _link_outside_dir(raiz, home, tmp_path):
    folder = _foo(raiz)
    os.symlink(tmp_path, folder / "out")
    _skipped_untouched(raiz, home, folder, "symlink (out)")


def _link_deep(raiz, home, tmp_path):
    folder = _foo(raiz)
    os.symlink(tmp_path, _write(folder / "a" / "b" / "c.txt", "c").parent / "out")
    _skipped_untouched(raiz, home, folder, "symlink (a/b/out)")


def _special_file(raiz, home, tmp_path):
    folder = _foo(raiz)
    os.mkfifo(folder / "pipe")
    _skipped_untouched(raiz, home, folder, "special file (pipe)")


def _nested_git_file(raiz, home, tmp_path):
    folder = _foo(raiz)
    _write(folder / "sub" / ".git", "gitdir: /elsewhere\n")
    _skipped_untouched(raiz, home, folder, "a name git refuses (sub/.git)")


def _source_is_a_link(raiz, home, tmp_path):
    real = _write(tmp_path / "real" / "index.html", "<p>").parent
    os.symlink(real, raiz / "artefactos" / "linked")
    _skipped_untouched(raiz, home, raiz / "artefactos" / "linked", "the folder is a symlink")
    assert (raiz / "artefactos" / "linked").is_symlink()
    assert os.readlink(raiz / "artefactos" / "linked") == str(real)


def _app_cwd_is_a_link(raiz, home, tmp_path):
    real = _write(tmp_path / "real" / "index.html", "<p>").parent
    os.symlink(real, tmp_path / "linked")
    _register(raiz, "linked", tmp_path / "linked")
    _skipped_untouched(raiz, home, tmp_path / "linked", "the folder is a symlink")
    assert json.loads((raiz / "apps.json").read_bytes())["linked"]["cwd"] == str(tmp_path / "linked")


def _git_file_at_top(raiz, home, tmp_path):
    work = home / "Programming" / "wt"
    _write(work / ".git", "gitdir: /elsewhere\n")
    _write(work / "site" / "index.html", "<p>")
    _register(raiz, "wt", work / "site")
    _skipped_untouched(raiz, home, work / "site", "its .git is not a folder")
    assert json.loads((raiz / "apps.json").read_bytes())["wt"]["cwd"] == str(work / "site")


def _register(raiz, name, cwd, **extra):
    registry = json.loads((raiz / "apps.json").read_bytes())
    registry[name] = {"command": "true", "cwd": str(cwd), "port": 50000, "keep": False, "public": False,
                      "strip_prefix": True, **extra}
    (raiz / "apps.json").write_text(json.dumps(registry, indent=2) + "\n")


def _wide(where):
    def check(raiz, home, tmp_path):
        cwd = {"home": home, "raiz": raiz, "ancestor": tmp_path, "screen-share": raiz / "apps" / "screen-share",
               "missing": tmp_path / "nowhere"}[where]
        _register(raiz, "wide", cwd)
        migrate(raiz, home)
        item = _item_of(raiz, cwd)
        reason = {"home": "too wide", "raiz": "too wide", "ancestor": "too wide",
                  "screen-share": "belongs to the Remote Computer", "missing": "does not exist"}[where]
        assert item["result"] == "skipped" and reason in item["reason"]
        assert json.loads((raiz / "apps.json").read_bytes())["wide"]["cwd"] == str(cwd)
        assert not os.path.lexists(raiz / "artifacts" / "wide")
        if where == "screen-share":
            assert (raiz / "apps" / "screen-share" / "x").read_bytes() == b"screen\n"
    return check


def _ancestor_of_raiz_only(raiz, home, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    new_raiz = data / "raiz"
    shutil.move(str(raiz), str(new_raiz))
    _register(new_raiz, "wide", data)
    migrate(new_raiz, home)
    item = _item_of(new_raiz, data)
    assert item["result"] == "skipped" and "too wide" in item["reason"]
    assert json.loads((new_raiz / "apps.json").read_bytes())["wide"]["cwd"] == str(data)
    assert (new_raiz / "artifacts-migration" / "record.json").is_file()


def _in_store_already(raiz, home, tmp_path):
    artifact_store.create(raiz / "artifacts", "made", "Made")
    _register(raiz, "made", raiz / "artifacts" / "made")
    migrate(raiz, home)
    assert all(i["source"] != str(raiz / "artifacts" / "made") for i in record(raiz)["items"])
    assert json.loads((raiz / "apps.json").read_bytes())["made"]["cwd"] == str(raiz / "artifacts" / "made")
    assert messages(raiz / "artifacts" / "made") == [b"Create made from the ECH0 template"]


def _cap(kind, extra):
    def check(raiz, home, tmp_path):
        import pytest as _pytest

        mp = _pytest.MonkeyPatch()
        folder = raiz / "artefactos" / "big"
        for n in range(3):
            _write(folder / f"f{n}.txt", "x" * 10)
        try:
            if kind == "files":
                mp.setattr(artifact_store, "IMPORT_FILES_MAX", 3 - extra)
            else:
                mp.setattr(artifact_store, "IMPORT_BYTES_MAX", 30 - extra)
            migrate(raiz, home)
        finally:
            mp.undo()
        item = _item_of(raiz, folder)
        if extra == 0:
            assert item["result"] == "imported" and artifact_store.is_folder(raiz / "artifacts", "big")
        else:
            assert item["result"] == "skipped" and f"over {3 - extra if kind == 'files' else 30 - extra}" in item["reason"]
            assert sorted(os.listdir(folder)) == ["f0.txt", "f1.txt", "f2.txt"]
    return check


def _loose_folds_against_a_folder(raiz, home, tmp_path):
    _write(raiz / "artifacts" / "Agents.html", "<p>A</p>")
    migrate(raiz, home)
    assert _item_of(raiz, raiz / "artifacts" / "Agents.html")["slug"] == "agents-2"
    assert (raiz / "artifacts" / "agents-2" / "index.html").read_bytes() == b"<p>A</p>"


def _loose_folds_against_a_plain_folder(raiz, home, tmp_path):
    _write(raiz / "artifacts" / "Notes" / "mine.txt", "keep")
    _write(raiz / "artifacts" / "notes.html", "<p>n</p>")
    migrate(raiz, home)
    assert _item_of(raiz, raiz / "artifacts" / "notes.html")["slug"] == "notes-2"
    assert sorted(os.listdir(raiz / "artifacts" / "Notes")) == ["mine.txt"]


def _nfd_name(raiz, home, tmp_path):
    folder = _foo(raiz, "presentacio\u0301n")
    nfc = _foo(raiz, "visi\u00f3n")
    migrate(raiz, home)
    assert _item_of(raiz, folder)["slug"] == "presentacion-2"
    assert _item_of(raiz, nfc)["slug"] == "vision-2"
    assert _item_of(raiz, raiz.parent / "raiz" / "artefactos" / "presentacion")["slug"] == "presentacion"
    assert json.loads((raiz / "artifacts" / "presentacion-2" / "artifact.json").read_bytes())["title"] == \
        "presentacio\u0301n"


def _app_slug_taken_by_a_plain_folder(spelling):
    def check(raiz, home, tmp_path):
        _write(raiz / "artifacts" / spelling / "mine.txt", "keep")
        _, registry = _skipped_untouched(raiz, home, raiz / "artefactos" / "agents", "the slug 'agents' is taken")
        assert json.loads((raiz / "apps.json").read_bytes())["agents"] == json.loads(registry)["agents"]
        assert sorted(os.listdir(raiz / "artifacts" / spelling)) == ["mine.txt"]
        assert (raiz / "artefactos" / "agents" / "index.html").is_file()
    return check


def _renamed_key_taken(raiz, home, tmp_path):
    _register(raiz, "visor-ds", raiz / "artefactos" / "parchis")
    migrate(raiz, home)
    item = _item_of(raiz, raiz / "artefactos" / "visor-design-system")
    assert item["result"] == "skipped" and "the name 'visor-ds' is taken" in item["reason"]
    registry = json.loads((raiz / "apps.json").read_bytes())
    assert registry["nix-design-system"]["cwd"] == str(raiz / "artefactos" / "visor-design-system")
    assert registry["visor-ds"]["cwd"] == str(raiz / "artifacts" / "visor-ds")
    assert (raiz / "artefactos" / "visor-design-system" / "logo.svg").is_file()


def _app_name_not_a_slug(raiz, home, tmp_path):
    folder = _foo(raiz)
    _register(raiz, "a--b", folder)
    migrate(raiz, home)
    item = _item_of(raiz, folder)
    assert item["result"] == "skipped" and "not an artifact name" in item["reason"]
    assert json.loads((raiz / "apps.json").read_bytes())["a--b"]["cwd"] == str(folder)
    assert (folder / "index.html").is_file()


def _app_name_reserved(raiz, home, tmp_path):
    folder = _foo(raiz)
    _register(raiz, "www", folder)
    migrate(raiz, home)
    item = _item_of(raiz, folder)
    assert item["result"] == "skipped" and item["reason"] == "app 'www': the name 'www' is reserved"
    assert json.loads((raiz / "apps.json").read_bytes())["www"]["cwd"] == str(folder)
    assert (folder / "index.html").is_file() and not (raiz / "artifacts" / "www").exists()


def _extra_name_taken(raiz, home, tmp_path):
    _register(raiz, "spec-hielo", tmp_path / "nowhere")
    migrate(raiz, home)
    spec = home / "Programming" / "NIX" / "spec-hielo"
    item = _item_of(raiz, spec)
    assert item["result"] == "skipped" and "the name 'spec-hielo' is taken" in item["reason"]
    assert json.loads((raiz / "apps.json").read_bytes())["spec-hielo"]["cwd"] == str(tmp_path / "nowhere")


def _foreign_manifest(raiz, home, tmp_path):
    folder = _foo(raiz)
    _write(folder / "artifact.json", '{"name": "other", "title": "Other"}')
    _skipped_untouched(raiz, home, folder, "its artifact.json is not a manifest for 'foo'")


def _own_manifest_adopted(raiz, home, tmp_path):
    folder = _foo(raiz)
    _write(folder / "artifact.json", '{"name": "foo", "title": "Mine", "runtime": "static"}')
    migrate(raiz, home)
    assert (raiz / "artifacts" / "foo" / "artifact.json").read_bytes() == \
        b'{"name": "foo", "title": "Mine", "runtime": "static"}'


def _anchor(count):
    def check(raiz, home, tmp_path):
        server = CODEWORLD_SERVER.replace(ANCHOR, "PAGE_PATH") if count == 0 else CODEWORLD_SERVER + f"x({ANCHOR});\n"
        _write(raiz / "codeworld-app" / "server.mjs", server)
        migrate(raiz, home)
        folder = raiz / "artifacts" / "codeworld"
        assert messages(folder) == [b"Point paths at the artifact folder", b"Import codeworld"]
        assert (folder / "server.mjs").read_bytes() == server.encode()
        assert (folder / "codeworld.html").read_bytes() == b"<h1>CodeWorld</h1>\n"
        assert (raiz / "artifacts" / "codeworld.html").read_bytes() == b"<h1>CodeWorld</h1>\n"
        fixup = _item_of(raiz, raiz / "codeworld-app")["fixup"]
        assert fixup["result"] == "copied" and f"occurs {count} times" in fixup["reason"]
        assert all(i["source"] != str(raiz / "artifacts" / "codeworld.html") for i in record(raiz)["items"])
    return check


def _page_link_not_taken(raiz, home, tmp_path):
    page = raiz / "artifacts" / "codeworld.html"
    page.unlink()
    _write(tmp_path / "cw.html", "<p>elsewhere</p>")
    os.symlink(tmp_path / "cw.html", page)
    migrate(raiz, home)
    folder = raiz / "artifacts" / "codeworld"
    assert not os.path.lexists(folder / "codeworld.html")
    assert messages(folder) == [b"Point paths at the artifact folder", b"Import codeworld"]
    assert page.is_symlink() and "fixup" not in _item_of(raiz, raiz / "codeworld-app")


def _unreadable_source(raiz, home, tmp_path):
    folder = raiz / "artefactos" / "parchis"
    sub = _write(folder / "locked" / "x.txt", "x").parent
    sub.chmod(0)
    try:
        result = migrate(raiz, home)
        item = _item_of(raiz, folder)
        assert item["result"] == "failed" and "PermissionError" in item["reason"]
        assert result["status"] == "incomplete" and record(raiz)["finished"] is False
        assert not os.path.lexists(raiz / "artifacts-migration" / "staging" / "parchis")
        assert not os.path.lexists(raiz / "artifacts" / "parchis")
        others = [i for i in result["items"] if i["result"] == "imported"]
        assert sorted(i["slug"] for i in others) == [s for s in SLUGS if s != "parchis"]
    finally:
        sub.chmod(0o755)
    assert (folder / "index.html").read_bytes() == b"<h1>parchis</h1>\n"
    assert migrate(raiz, home)["status"] == "finished"
    assert artifact_store.is_folder(raiz / "artifacts", "parchis")
    assert not os.path.lexists(raiz / "artefactos")


def _backup_move_fails(raiz, home, tmp_path):
    import pytest as _pytest

    mp = _pytest.MonkeyPatch()
    real = os.rename

    def rename(src, dst):
        if Path(src) == raiz / "artefactos" / "vision":
            raise PermissionError("busy")
        return real(src, dst)

    mp.setattr(os, "rename", rename)
    try:
        result = migrate(raiz, home)
    finally:
        mp.undo()
    assert result["status"] == "incomplete"
    item = _item_of(raiz, raiz / "artefactos" / "vision")
    assert item["result"] == "imported" and "could not be moved to the backup" in item["reason"]
    assert (raiz / "artefactos" / "vision" / "vision.html").is_file()
    assert migrate(raiz, home)["status"] == "finished"
    assert not os.path.lexists(raiz / "artefactos")


def _two_apps_one_folder(raiz, home, tmp_path):
    _register(raiz, "twin", raiz / "artefactos" / "agents")
    migrate(raiz, home)
    registry = json.loads((raiz / "apps.json").read_bytes())
    assert registry["twin"]["cwd"] == registry["agents"]["cwd"] == str(raiz / "artifacts" / "agents")
    assert not os.path.lexists(raiz / "artifacts" / "twin")
    assert [a["name"] for a in _item_of(raiz, raiz / "artefactos" / "agents")["apps"]] == ["agents", "twin"]


def _loose_any_case(raiz, home, tmp_path):
    _write(raiz / "artifacts" / "OLD.HTM", "<p>old</p>")
    _write(raiz / "artifacts" / "page.htm", "<p>page</p>")
    migrate(raiz, home)
    assert (raiz / "artifacts" / "old" / "index.html").read_bytes() == b"<p>old</p>"
    assert (raiz / "artifacts" / "page" / "index.html").read_bytes() == b"<p>page</p>"
    assert messages(raiz / "artifacts" / "old") == [b"Import OLD.HTM"]
    backup = raiz / "artifacts-migration" / "backup" / "artifacts"
    assert (backup / "OLD.HTM").read_bytes() == b"<p>old</p>"


def _folder_named_like_a_page(raiz, home, tmp_path):
    _write(raiz / "artifacts" / "dir.html" / "x", "x")
    migrate(raiz, home)
    assert (raiz / "artifacts" / "dir.html" / "x").read_bytes() == b"x"
    assert all(i["source"] != str(raiz / "artifacts" / "dir.html") for i in record(raiz)["items"])


def _home_repo_not_imported(raiz, home, tmp_path):
    Repo.init(str(home), default_branch=b"main").close()
    _write(home / "dot.txt", "dotfiles\n")
    _repo_commit(home, ["dot.txt"])
    site = _write(home / "Programming" / "site" / "index.html", "<p>").parent
    _register(raiz, "site", site)
    migrate(raiz, home)
    assert tree_files(raiz / "artifacts" / "site").keys() == {"artifact.json", "index.html"}
    assert messages(raiz / "artifacts" / "site") == [b"Import site"]


def _repo_above_raiz_not_imported(raiz, home, tmp_path):
    # The app data folder inside a repo (e.g. ~/Library under git).
    lib = home / "Library"
    new_raiz = lib / "AgentBase"
    shutil.move(str(raiz), str(new_raiz))
    Repo.init(str(lib), default_branch=b"main").close()
    _write(lib / "prefs.txt", "p\n")
    _repo_commit(lib, ["prefs.txt"])
    folder = _foo(new_raiz)
    (new_raiz / "apps.json").write_text("{}\n")
    migrate(new_raiz, home)
    assert _item_of(new_raiz, folder)["kind"] == "folder"
    assert tree_files(new_raiz / "artifacts" / "foo").keys() == {"artifact.json", "index.html"}


def _bare_git_at_the_top(raiz, home, tmp_path):
    folder = _foo(raiz)
    Repo.init(str(folder), default_branch=b"main").close()
    migrate(raiz, home)
    assert messages(raiz / "artifacts" / "foo") == [b"Import foo"]
    assert tree_files(raiz / "artifacts" / "foo").keys() == {"artifact.json", "index.html"}
    backup = raiz / "artifacts-migration" / "backup" / "artefactos" / "foo"
    assert (backup / ".git" / "HEAD").is_file()


def _stray_file_keeps_the_old_folder(raiz, home, tmp_path):
    _write(raiz / "artefactos" / ".DS_Store", "x")
    assert migrate(raiz, home)["status"] == "finished"
    assert sorted(os.listdir(raiz / "artefactos")) == [".DS_Store"]


def _resume_keeps_the_slug(raiz, home, tmp_path):
    # A crash right after the rename: the artifact is in the store, the
    # record still says `placing`. The rerun must adopt it, not skip it.
    import pytest as _pytest

    mp = _pytest.MonkeyPatch()
    _arm(mp, migration_v1, "_save_record",
         lambda p, rec: any(i["state"] == "placed" for i in rec["items"]))
    try:
        with _pytest.raises(Crash):
            migrate(raiz, home)
    finally:
        mp.undo()
    placing = [i for i in record(raiz)["items"] if i["state"] == "placing"]
    assert [i["slug"] for i in placing] == ["agents"]
    assert artifact_store.is_folder(raiz / "artifacts", "agents")
    assert migrate(raiz, home)["status"] == "finished"
    item = _item_of(raiz, raiz / "artefactos" / "agents")
    assert item["result"] == "imported" and item["slug"] == "agents"
    assert json.loads((raiz / "apps.json").read_bytes())["agents"]["cwd"] == str(raiz / "artifacts" / "agents")


def _unchanged_registry_untouched(raiz, home, tmp_path):
    shutil.rmtree(home / "Programming" / "NIX" / "spec-hielo")
    artifact_store.create(raiz / "artifacts", "made", "Made")
    (raiz / "apps.json").write_text(json.dumps({"made": {"command": "x", "cwd": str(raiz / "artifacts" / "made")}}))
    before = snap(raiz)["apps.json"]
    migrate(raiz, home)
    assert snap(raiz)["apps.json"] == before
    assert not os.path.lexists(raiz / "artifacts-migration" / "backup" / "apps.json")


def _unreadable_app_keeps_the_registry_backup(raiz, home, tmp_path):
    original = (raiz / "apps.json").read_bytes()
    sub = _write(raiz / "artefactos" / "agents" / "locked" / "x.txt", "x").parent
    sub.chmod(0)
    try:
        assert migrate(raiz, home)["status"] == "incomplete"
    finally:
        sub.chmod(0o755)
    assert json.loads((raiz / "apps.json").read_bytes())["agents"]["cwd"] == str(raiz / "artefactos" / "agents")
    assert migrate(raiz, home)["status"] == "finished"
    assert json.loads((raiz / "apps.json").read_bytes())["agents"]["cwd"] == str(raiz / "artifacts" / "agents")
    assert (raiz / "artifacts-migration" / "backup" / "apps.json").read_bytes() == original


def _loose_page_crash_resumes(raiz, home, tmp_path):
    import pytest as _pytest

    _write(raiz / "artifacts" / "note.html", "<p>note</p>")
    mp = _pytest.MonkeyPatch()
    _arm(mp, os, "rename", lambda s, d: Path(s).name == "note.html")
    try:
        with _pytest.raises(Crash):
            migrate(raiz, home)
    finally:
        mp.undo()
    assert migrate(raiz, home)["status"] == "finished"
    assert not os.path.lexists(raiz / "artifacts" / "note-2")
    assert (raiz / "artifacts" / "note" / "index.html").read_bytes() == b"<p>note</p>"
    assert (raiz / "artifacts-migration" / "backup" / "artifacts" / "note.html").read_bytes() == b"<p>note</p>"


def _missing_extras(raiz, home, tmp_path):
    shutil.rmtree(raiz / "reminders-app")
    shutil.rmtree(home / "Programming" / "NIX" / "spec-hielo")
    assert migrate(raiz, home)["status"] == "finished"
    sources = {i["source"] for i in record(raiz)["items"]}
    assert str(raiz / "reminders-app") not in sources
    assert str(home / "Programming" / "NIX" / "spec-hielo") not in sources
    assert "spec-hielo" not in json.loads((raiz / "apps.json").read_bytes())


def _entries_without_a_folder(raiz, home, tmp_path):
    registry = json.loads((raiz / "apps.json").read_bytes())
    registry.update({"nocwd": {"command": "x"}, "blank": {"command": "x", "cwd": ""}, "odd": "text"})
    (raiz / "apps.json").write_text(json.dumps(registry))
    assert migrate(raiz, home)["status"] == "finished"
    after = json.loads((raiz / "apps.json").read_bytes())
    assert (after["nocwd"], after["blank"], after["odd"]) == ({"command": "x"}, {"command": "x", "cwd": ""}, "text")
    assert len(record(raiz)["items"]) == 11


def _titles_are_clean(raiz, home, tmp_path):
    long = _foo(raiz, "x" * 90)
    ctrl = _foo(raiz, "a\x01b")
    migrate(raiz, home)
    assert json.loads((raiz / "artifacts" / ("x" * 63) / "artifact.json").read_bytes())["title"] == "x" * 80
    assert _item_of(raiz, ctrl)["slug"] == "a-b"
    assert json.loads((raiz / "artifacts" / "a-b" / "artifact.json").read_bytes())["title"] == "ab"
    assert _item_of(raiz, long)["result"] == "imported"
    only_ctrl = _foo(raiz, "\x02")
    shutil.rmtree(raiz / "artifacts-migration")
    migrate(raiz, home)
    assert _item_of(raiz, only_ctrl)["slug"] == "page"
    assert json.loads((raiz / "artifacts" / "page" / "artifact.json").read_bytes())["title"] == "Imported"


def _no_raiz_yet(raiz, home, tmp_path):
    fresh = tmp_path / "fresh" / "raiz"
    result = migrate(fresh, tmp_path / "fresh" / "home")
    assert result["status"] == "finished" and result["items"] == []
    assert (fresh / "artifacts").is_dir()
    assert stat.S_IMODE((fresh / "artifacts-migration" / "record.json").stat().st_mode) == 0o600


def _failure_after_the_copy_cleans_staging(raiz, home, tmp_path):
    import pytest as _pytest

    mp = _pytest.MonkeyPatch()
    real = artifact_store.import_folder

    def broken(folder, manifest, message):
        if Path(folder).name == "vision":
            raise OSError("disk trouble")
        return real(folder, manifest, message)

    mp.setattr(artifact_store, "import_folder", broken)
    try:
        assert migrate(raiz, home)["status"] == "incomplete"
    finally:
        mp.undo()
    item = _item_of(raiz, raiz / "artefactos" / "vision")
    assert item["result"] == "failed" and item["reason"] == "OSError: disk trouble"
    assert os.listdir(raiz / "artifacts-migration" / "staging") == []
    assert (raiz / "artefactos" / "vision" / "vision.html").is_file()


def _placing_never_adopts_a_foreign_artifact(raiz, home, tmp_path):
    # Crash between the `placing` record and the rename; then something else
    # makes an `agents` artifact. The rerun must not take it for the import.
    import pytest as _pytest

    mp = _pytest.MonkeyPatch()
    _arm(mp, os, "rename", lambda s, d: Path(d) == raiz / "artifacts" / "agents")
    try:
        with _pytest.raises(Crash):
            migrate(raiz, home)
    finally:
        mp.undo()
    artifact_store.create(raiz / "artifacts", "agents", "Someone else")
    assert migrate(raiz, home)["status"] == "incomplete"
    item = _item_of(raiz, raiz / "artefactos" / "agents")
    assert item["result"] == "failed"
    assert messages(raiz / "artifacts" / "agents") == [b"Create agents from the ECH0 template"]
    assert (raiz / "artefactos" / "agents" / "server.mjs").is_file()
    registry = json.loads((raiz / "apps.json").read_bytes())
    assert registry["agents"]["cwd"] == str(raiz / "artefactos" / "agents")


GUARD_ROWS = [
    ("failure after the copy cleans staging", _failure_after_the_copy_cleans_staging),
    ("placing never adopts a foreign artifact", _placing_never_adopts_a_foreign_artifact),
    ("unchanged registry untouched", _unchanged_registry_untouched),
    ("unreadable app keeps the registry backup", _unreadable_app_keeps_the_registry_backup),
    ("loose page crash resumes", _loose_page_crash_resumes),
    ("missing extras", _missing_extras),
    ("entries without a folder", _entries_without_a_folder),
    ("titles are clean", _titles_are_clean),
    ("no raiz yet", _no_raiz_yet),
    ("symlink file inside", _link_inside_file),
    ("symlink file outside", _link_outside_file),
    ("symlink dir inside", _link_inside_dir),
    ("symlink dir outside", _link_outside_dir),
    ("symlink deep", _link_deep),
    ("special file", _special_file),
    ("nested .git file", _nested_git_file),
    ("old-folder entry is a link", _source_is_a_link),
    ("app cwd is a link", _app_cwd_is_a_link),
    (".git file at the repo top", _git_file_at_top),
    ("cwd = home", _wide("home")),
    ("cwd = raiz", _wide("raiz")),
    ("cwd = ancestor of both", _wide("ancestor")),
    ("cwd = ancestor of raiz only", _ancestor_of_raiz_only),
    ("cwd = raiz/apps/screen-share", _wide("screen-share")),
    ("cwd missing", _wide("missing")),
    ("cwd already in the store", _in_store_already),
    ("files at the cap", _cap("files", 0)),
    ("files over the cap", _cap("files", 1)),
    ("bytes at the cap", _cap("bytes", 0)),
    ("bytes over the cap", _cap("bytes", 1)),
    ("Agents.html vs folder agents", _loose_folds_against_a_folder),
    ("notes.html vs plain folder Notes", _loose_folds_against_a_plain_folder),
    ("NFD presentacion vs NFC", _nfd_name),
    ("app slug taken by a plain folder", _app_slug_taken_by_a_plain_folder("agents")),
    ("app slug taken by a folded spelling", _app_slug_taken_by_a_plain_folder("Agents")),
    ("renamed key taken", _renamed_key_taken),
    ("app name is no slug", _app_name_not_a_slug),
    ("app name is reserved", _app_name_reserved),
    ("extra name taken", _extra_name_taken),
    ("foreign artifact.json", _foreign_manifest),
    ("own artifact.json adopted", _own_manifest_adopted),
    ("anchor missing", _anchor(0)),
    ("anchor twice", _anchor(2)),
    ("loose page is a link", _page_link_not_taken),
    ("unreadable source isolated", _unreadable_source),
    ("backup move fails", _backup_move_fails),
    ("two apps one folder", _two_apps_one_folder),
    ("loose .htm any case", _loose_any_case),
    ("folder named like a page", _folder_named_like_a_page),
    ("repo at home not imported", _home_repo_not_imported),
    ("repo above raiz not imported", _repo_above_raiz_not_imported),
    ("commit-less .git at the top", _bare_git_at_the_top),
    ("stray file keeps the old folder", _stray_file_keeps_the_old_folder),
    ("placing recovery keeps the slug", _resume_keeps_the_slug),
]


@pytest.mark.parametrize("check", [r[1] for r in GUARD_ROWS], ids=[r[0] for r in GUARD_ROWS])
def test_migration_guards(install, tmp_path, check):
    raiz, home = install
    check(raiz, home, tmp_path)


# ── slugs ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "name, taken, slug",
    [
        ("Mi P\u00e1gina", set(), "mi-pagina"),
        ("Mi Pa\u0301gina", set(), "mi-pagina"),
        ("a--b__c", set(), "a-b-c"),
        ("--x--", set(), "x"),
        ("", set(), "page"),
        ("\u00bf?", set(), "page"),
        ("a" * 70, set(), "a" * 63),
        ("a" * 62 + "-b", set(), "a" * 62),
        ("demo", {"demo"}, "demo-2"),
        ("demo", {"Demo"}, "demo-2"),
        ("demo", {"demo", "demo-2"}, "demo-3"),
        ("a" * 63, {"a" * 63}, "a" * 61 + "-2"),
        ("a" * 60 + "-bb", {"a" * 60 + "-bb"}, "a" * 60 + "-2"),
        ("www", set(), "www-2"),
        ("WWW", set(), "www-2"),
        ("docs", {"docs-2"}, "docs-3"),
        ("p", set(), "p-2"),
        ("wwww", set(), "wwww"),
    ],
)
def test_slug_for(name, taken, slug):
    got = artifact_migration.slug_for(name, taken)
    assert got == slug
    assert artifact_store.SLUG.match(got)


# #60.3 (S-024-d): with the account's slug, a new name fits its flat label
# `<owner>--<name>` (artifact_store.flat_cap), `-2` suffixes included.
SLUG_37 = "a" * 32 + "-9999"


@pytest.mark.parametrize(
    "name, taken, owner, slug",
    [
        ("a" * 70, set(), "ana", "a" * 58),
        ("a" * 58, set(), "ana", "a" * 58),
        ("a" * 56 + "-b", set(), "ana", "a" * 56 + "-b"),
        ("a" * 57 + "-b", set(), "ana", "a" * 57),
        ("a" * 58, {"a" * 58}, "ana", "a" * 56 + "-2"),
        ("a" * 70, {"a" * 58, "a" * 56 + "-2"}, "ana", "a" * 56 + "-3"),
        ("www", set(), "ana", "www-2"),
        ("b" * 30, set(), SLUG_37, "b" * 24),
        ("b" * 24, {"b" * 24}, SLUG_37, "b" * 22 + "-2"),
        ("a" * 70, set(), None, "a" * 63),
        ("a" * 63, {"a" * 63}, None, "a" * 61 + "-2"),
    ],
)
def test_slug_for_with_the_owner(name, taken, owner, slug):
    got = artifact_migration.slug_for(name, taken, owner=owner)
    assert got == slug
    assert artifact_store.slug_error(got, owner) is None
    assert len(got) <= (artifact_store.flat_cap(owner) if owner else 63)


def test_the_importer_caps_a_new_name_with_the_account(install):
    raiz, home = install
    long_stem = "long-" + "x" * 70
    (raiz / "artifacts" / f"{long_stem}.html").write_text("<p>long</p>")
    result = migration_v1.migrate_v1(raiz, home, owner="ana")
    [item] = [i for i in result["items"] if Path(i["source"]).name == f"{long_stem}.html"]
    assert item["result"] == "imported"
    assert item["slug"] == ("long-" + "x" * 70)[:58] and len(item["slug"]) == 58
    assert artifact_store.is_folder(raiz / "artifacts", item["slug"])


def test_the_importer_without_an_account_keeps_63(install):
    raiz, home = install
    long_stem = "long-" + "x" * 70
    (raiz / "artifacts" / f"{long_stem}.html").write_text("<p>long</p>")
    result = migration_v1.migrate_v1(raiz, home)
    [item] = [i for i in result["items"] if Path(i["source"]).name == f"{long_stem}.html"]
    assert item["result"] == "imported" and len(item["slug"]) == 63


def test_the_engine_passes_the_account_slug_and_nix_publish_to_the_importer(monkeypatch, tmp_path):
    from backend.engine import Engine

    registry = object()
    peers = type("Peers", (), {"owner_slug": lambda self: "ana", "apps_allowed": lambda self: False,
                               "publications": lambda self: registry, "forget_visible": lambda self, n=None: None})()
    seen = []
    monkeypatch.setattr(artifact_migration, "migrate",
                        lambda raiz, home, log=None, owner=None, visibility=None: seen.append((owner, visibility)))
    engine = Engine(tmp_path, peers, lambda kind, text: None)
    try:
        engine.migrate()
    finally:
        engine.close()
    assert seen == [("ana", registry)]


# ── the old folder name is gone from the code ───────────────────────────────

_OLD_NAME = re.compile(rb"(?<![A-Za-z_])artefactos(?=[/\\\"'`])|[/\\\"'`]artefactos(?![A-Za-z_])")
# The migration is the one code that names the old folder: it reads it (v1, and v2's record of where v1 came from).
_ALLOWED = {"backend/adapters/migration.py", "backend/adapters/migration_v1.py"}
_TOPS = ("backend",)


def _old_name_hits(root: Path) -> list[str]:
    hits = []
    for top in _TOPS:
        for path in sorted((root / top).rglob("*")):
            rel = path.relative_to(root).as_posix()
            if not path.is_file() or rel in _ALLOWED or "__pycache__" in rel:
                continue
            for number, line in enumerate(path.read_bytes().split(b"\n"), 1):
                if _OLD_NAME.search(line):
                    hits.append(f"{rel}:{number}")
    return hits


def test_no_code_path_names_artefactos():
    assert _old_name_hits(Path(__file__).resolve().parents[4]) == []


@pytest.mark.parametrize(
    "rel, line",
    [
        ("backend/apps.py", b'OLD = RAIZ / "artefactos"\n'),
        ("backend/ui/x.js", b"const p = 'artefactos/agents';\n"),
        ("backend/ui/x.mjs", b"const p = `${raiz}/artefactos`;\n"),
        ("backend/x.py", b"# see APPDATA/artefactos/ for apps\n"),
        ("backend/y.py", b"p = r'C:\\\\AgentBase\\\\artefactos'\n"),
    ],
)
def test_the_old_name_scan_sees_each_spelling(tmp_path, rel, line):
    for top in _TOPS:
        (tmp_path / top).mkdir(exist_ok=True)
    _write(tmp_path / rel, line)
    assert _old_name_hits(tmp_path) == [f"{rel}:1"]


@pytest.mark.parametrize("line", [b"let artefactos = [];\n", b"artefactos: Callable\n", b"artefactos=lambda: 1\n",
                                  b"a fondo: artefactos, apps\n", b"# no mezcle artefactos.\n"])
def test_the_old_name_scan_lets_prose_and_identifiers_pass(tmp_path, line):
    for top in _TOPS:
        (tmp_path / top).mkdir(exist_ok=True)
    _write(tmp_path / "backend" / "x.py", line)
    assert _old_name_hits(tmp_path) == []


# ── Table 1: a name git refuses, anywhere below a source's top ──────────────


def _git_clean(folder: Path) -> None:
    """git's own checks on the artifact: fsck, and every path of every
    commit through git's HFS and NTFS rules."""
    repo = Repo(str(folder))
    assert list(porcelain.fsck(repo)) == []
    for entry in repo.get_walker():
        for item in iter_tree_contents(repo.object_store, entry.commit.tree):
            for part in item.path.split(b"/"):
                assert validate_path_element_hfs(part) and validate_path_element_ntfs(part), item.path


# (row id, file written below the source, the path the reason names)
REFUSED_NAMES = [
    ("nested .git directory", "sub/.git/HEAD", "sub/.git"),
    ("nested .git directory, deep", "a/b/c/.git/config", "a/b/c/.git"),
    (".GIT file", "sub/.GIT", "sub/.GIT"),
    (".Git directory", "sub/.Git/x", "sub/.Git"),
    ("top-level .GIT, no commits", ".GIT/HEAD", ".GIT"),
    ("U+200C inside .git", "sub/.g\u200cit/config", "sub/.g\u200cit"),
    ("U+FEFF after .git", "sub/.git\ufeff", "sub/.git\ufeff"),
    ("8.3 short name git~1", "sub/git~1/config", "sub/git~1"),
    ("NTFS trailing dot", "sub/.git.", "sub/.git."),
    ("NTFS trailing space", "sub/.git ", "sub/.git "),
]
ACCEPTED_NAMES = [".gitignore", ".github/workflows/ci.yml", "a.git", "git/HEAD"]


def _refused_in_migration(bad, named):
    def check(raiz, home, tmp_path):
        folder = _foo(raiz)
        _write(folder / bad, "x\n")
        before = snap(folder)
        migrate(raiz, home)
        item = _item_of(raiz, folder)
        assert (item["result"], item["reason"]) == ("skipped", f"it holds a name git refuses ({named})")
        assert snap(folder) == before
        assert not os.path.lexists(raiz / "artifacts" / "foo")
    return check


def _refused_in_a_git_source(raiz, home, tmp_path):
    studio = home / "Programming" / "artifact-studio"
    _write(studio / "vendor" / ".git" / "HEAD", "ref: refs/heads/main\n")
    before = snap(studio)
    migrate(raiz, home)
    item = _item_of(raiz, studio)
    assert (item["result"], item["reason"]) == ("skipped", "it holds a name git refuses (vendor/.git)")
    assert snap(studio) == before
    assert not os.path.lexists(raiz / "artifacts" / "estudio")
    assert json.loads((raiz / "apps.json").read_bytes())["artifact-studio"]["cwd"] == str(studio / "studio")


def _refused_in_import_folder(bad, named):
    def check(raiz, home, tmp_path):
        folder = _write(tmp_path / "direct" / "index.html", "<p>").parent
        _write(folder / bad, "x\n")
        before = snap(folder)
        with pytest.raises(ValueError, match=re.escape(f"'{named}' holds a name git refuses")):
            artifact_store.import_folder(folder, {"name": "direct", "title": "Direct"}, "Import direct")
        assert snap(folder) == before
        assert not os.path.lexists(folder / "artifact.json")
    return check


def _refused_in_import_folder_of_a_repo(raiz, home, tmp_path):
    folder = _write(tmp_path / "direct" / "index.html", "<p>").parent
    Repo.init(str(folder), default_branch=b"main").close()
    _repo_commit(folder, ["index.html"])
    _write(folder / "sub" / ".git" / "HEAD", "x\n")
    before = snap(folder)
    with pytest.raises(ValueError, match=re.escape("'sub/.git' holds a name git refuses")):
        artifact_store.import_folder(folder, {"name": "direct", "title": "Direct"}, "Import direct")
    assert snap(folder) == before


def _accepted(name):
    def check(raiz, home, tmp_path):
        folder = _foo(raiz)
        _write(folder / name, "x\n")
        migrate(raiz, home)
        assert _item_of(raiz, folder)["result"] == "imported"
        assert tree_files(raiz / "artifacts" / "foo")[name] == b"x\n"
        _git_clean(raiz / "artifacts" / "foo")
    return check


def _accepted_empty_top_git(raiz, home, tmp_path):
    folder = _foo(raiz)
    Repo.init(str(folder), default_branch=b"main").close()
    migrate(raiz, home)
    assert _item_of(raiz, folder)["result"] == "imported"
    assert tree_files(raiz / "artifacts" / "foo").keys() == {"artifact.json", "index.html"}
    _git_clean(raiz / "artifacts" / "foo")


def _accepted_git_source(raiz, home, tmp_path):
    migrate(raiz, home)
    assert _item_of(raiz, home / "Programming" / "artifact-studio")["result"] == "imported"
    _git_clean(raiz / "artifacts" / "estudio")
    for slug in SLUGS:
        _git_clean(raiz / "artifacts" / slug)


GIT_NAME_ROWS = [
    *[(f"migration refuses {i}", _refused_in_migration(bad, named)) for i, bad, named in REFUSED_NAMES],
    ("migration refuses a nested .git in a git source", _refused_in_a_git_source),
    *[(f"import_folder refuses {i}", _refused_in_import_folder(bad, named)) for i, bad, named in REFUSED_NAMES],
    ("import_folder refuses a nested .git in a repo", _refused_in_import_folder_of_a_repo),
    *[(f"accepts {name}", _accepted(name)) for name in ACCEPTED_NAMES],
    ("accepts an empty top-level .git", _accepted_empty_top_git),
    ("accepts a git source", _accepted_git_source),
]


@pytest.mark.parametrize("check", [r[1] for r in GIT_NAME_ROWS], ids=[r[0] for r in GIT_NAME_ROWS])
def test_git_names_below_the_top_are_refused(install, tmp_path, check):
    raiz, home = install
    check(raiz, home, tmp_path)


# ── Table 2: branches of the run that only a crash or an odd folder reaches ─


def _two_pages_get_no_entry(raiz, home, tmp_path, monkeypatch):
    _write(raiz / "artefactos" / "two" / "a.html", "<p>a</p>")
    _write(raiz / "artefactos" / "two" / "b.html", "<p>b</p>")
    migrate(raiz, home)
    assert json.loads((raiz / "artifacts" / "two" / "artifact.json").read_bytes()) == {"name": "two", "title": "two"}


def _clean_run(tmp_path, monkeypatch):
    raiz, home = _fake_install(tmp_path / "clean", monkeypatch)
    migrate(raiz, home)
    return raiz


def _crash_before_the_registry_backup(raiz, home, tmp_path, monkeypatch):
    clean = _clean_run(tmp_path, monkeypatch)
    with monkeypatch.context() as m:
        _arm(m, shutil, "copy2", lambda s, d, **k: str(d).endswith("backup/apps.json"))
        with pytest.raises(Crash):
            migrate(raiz, home)
    assert migrate(raiz, home)["status"] == "finished"
    for item in record(raiz)["items"]:
        names = [a["name"] for a in item["apps"]]
        assert len(names) == len(set(names)), item
    assert _normal(raiz)["record"] == _normal(clean)["record"]


def _fixup_page_gone_on_resume(raiz, home, tmp_path, monkeypatch):
    with monkeypatch.context() as m:
        _arm(m, os, "rename", lambda s, d: Path(d) == raiz / "artifacts" / "codeworld")
        with pytest.raises(Crash):
            migrate(raiz, home)
    assert _item_of(raiz, raiz / "codeworld-app")["state"] == "placing"
    (raiz / "artifacts" / "codeworld.html").unlink()
    assert migrate(raiz, home)["status"] == "finished"
    item = _item_of(raiz, raiz / "codeworld-app")
    assert "fixup" not in item
    folder = raiz / "artifacts" / "codeworld"
    assert messages(folder) == [b"Point paths at the artifact folder", b"Import codeworld"]
    assert (folder / "server.mjs").read_bytes() == CODEWORLD_SERVER.encode()


def _crash_after_the_registry_rewrite(raiz, home, tmp_path, monkeypatch):
    clean = _clean_run(tmp_path, monkeypatch)
    real = core_paths.save_registry

    def save_then_die(*args):
        real(*args)
        raise Crash("after save_registry")

    with monkeypatch.context() as m:
        m.setattr(core_paths, "save_registry", save_then_die)
        with pytest.raises(Crash):
            migrate(raiz, home)
    assert migrate(raiz, home)["status"] == "finished"
    assert _normal(raiz)["apps"] == _normal(clean)["apps"]


BRANCH_ROWS = [
    ("two top-level pages, no index.html: no entry", _two_pages_get_no_entry),
    ("crash before the apps.json backup: one apps row per app", _crash_before_the_registry_backup),
    ("fixup page gone on resume: no stale fixup", _fixup_page_gone_on_resume),
    ("crash after the apps.json rewrite: apps.json as a clean run", _crash_after_the_registry_rewrite),
]


@pytest.mark.parametrize("check", [r[1] for r in BRANCH_ROWS], ids=[r[0] for r in BRANCH_ROWS])
def test_migration_branches_are_reached(install, tmp_path, monkeypatch, check):
    raiz, home = install
    check(raiz, home, tmp_path, monkeypatch)


# ── Table 3: the user's own data that names what moves ──────────────────────


def _codeworld_item(raiz):
    return _item_of(raiz, raiz / "codeworld-app")


def _repoint_equal_path(raiz, home, tmp_path):
    migrate(raiz, home)
    data = json.loads((raiz / "artifacts" / "codeworld" / "data" / "worlds.json").read_bytes())
    assert data["worlds"][0]["projects"][0]["path"] == str(raiz / "artifacts" / "codeworld")


def _repoint_below(raiz, home, tmp_path):
    old = str(raiz / "codeworld-app")
    _write(raiz / "codeworld-app" / "data" / "extra.json", json.dumps({"dir": old + "/data"}))
    migrate(raiz, home)
    extra = (raiz / "artifacts" / "codeworld" / "data" / "extra.json").read_bytes()
    assert extra == json.dumps({"dir": str(raiz / "artifacts" / "codeworld") + "/data"}).encode()


def _repoint_not_a_prefix(raiz, home, tmp_path):
    body = json.dumps({"dir": str(raiz / "codeworld-app") + "-x"}).encode()
    _write(raiz / "codeworld-app" / "data" / "extra.json", body)
    migrate(raiz, home)
    assert (raiz / "artifacts" / "codeworld" / "data" / "extra.json").read_bytes() == body


def _repoint_ascii_escaped(raiz, home, tmp_path):
    raiz, home = _fake_install(tmp_path / "app-data-\u00f3")
    worlds = raiz / "codeworld-app" / "data" / "worlds.json"
    worlds.write_text(_worlds(raiz / "codeworld-app", ensure_ascii=True))
    assert b"\\u00f3" in worlds.read_bytes()
    migrate(raiz, home)
    after = (raiz / "artifacts" / "codeworld" / "data" / "worlds.json").read_bytes()
    assert after == _worlds(raiz / "artifacts" / "codeworld", ensure_ascii=True).encode()


def _other_files_only_listed(raiz, home, tmp_path):
    old = str(raiz / "codeworld-app")
    _write(raiz / "codeworld-app" / "notes.md", f"see {old}/lib\n")
    _write(raiz / "codeworld-app" / "run.log", f"cwd={old}\n")
    migrate(raiz, home)
    folder = raiz / "artifacts" / "codeworld"
    assert (folder / "notes.md").read_bytes() == f"see {old}/lib\n".encode()
    assert (folder / "run.log").read_bytes() == f"cwd={old}\n".encode()
    assert _codeworld_item(raiz)["mentions"] == [
        {"file": "data/mapping/a1/prompt.md", "path": old},
        {"file": "notes.md", "path": old},
        {"file": "run.log", "path": old},
    ]


def _cross_reference_only_listed(raiz, home, tmp_path):
    other = str(raiz / "codeworld-app")
    body = json.dumps({"peer": other}).encode()
    _write(raiz / "artefactos" / "agents" / "config.json", body)
    migrate(raiz, home)
    assert (raiz / "artifacts" / "agents" / "config.json").read_bytes() == body
    assert messages(raiz / "artifacts" / "agents") == [b"Import agents"]
    assert _item_of(raiz, raiz / "artefactos" / "agents")["mentions"] == [{"file": "config.json", "path": other}]


def _outside_source_not_rewritten(raiz, home, tmp_path):
    spec = home / "Programming" / "NIX" / "spec-hielo"
    body = json.dumps({"root": str(spec)}).encode()
    _write(spec / "conf.json", body)
    migrate(raiz, home)
    assert (raiz / "artifacts" / "spec-hielo" / "conf.json").read_bytes() == body
    assert messages(raiz / "artifacts" / "spec-hielo") == [b"Import spec-hielo"]
    assert _item_of(raiz, spec)["mentions"] == []


def _tool_listed(raiz, home, tmp_path):
    old = str(raiz / "codeworld-app")
    tool = _write(raiz / "custom-tools" / "mapper.json", json.dumps({"name": "mapper", "code": f"cd '{old}'"}))
    migrate(raiz, home)
    assert tool.read_bytes() == json.dumps({"name": "mapper", "code": f"cd '{old}'"}).encode()
    assert {"file": str(tool), "path": old} in _codeworld_item(raiz)["mentions"]


def _set_codeworld_tool(raiz, **fields):
    tool = {"name": "codeworld", "language": "js", "code": TOOLS["codeworld"], **fields}
    (raiz / "custom-tools" / "codeworld.json").write_text(json.dumps(tool, indent=2))


def _page_stays(tool_setup):
    def check(raiz, home, tmp_path):
        tool_setup(raiz)
        migrate(raiz, home)
        page = raiz / "artifacts" / "codeworld.html"
        assert page.read_bytes() == b"<h1>CodeWorld</h1>\n"
        fixup = _codeworld_item(raiz)["fixup"]
        assert fixup["result"] == "copied" and fixup["reason"].startswith("the custom tool 'codeworld' names it")
        assert (raiz / "artifacts" / "codeworld" / "codeworld.html").read_bytes() == b"<h1>CodeWorld</h1>\n"
    return check


def _page_moves_when_only_a_longer_name_is_named(raiz, home, tmp_path):
    _set_codeworld_tool(raiz, description="muestra xcodeworld.html con artifacts_show")
    migrate(raiz, home)
    backup = raiz / "artifacts-migration" / "backup" / "artifacts" / "codeworld.html"
    assert not os.path.lexists(raiz / "artifacts" / "codeworld.html")
    assert backup.read_bytes() == b"<h1>CodeWorld</h1>\n"
    assert _codeworld_item(raiz)["fixup"] == {"page": "codeworld.html", "result": "moved", "reason": None,
                                              "backup": str(backup)}


def _accented_page_named_escaped(raiz, home, tmp_path):
    page = _write(raiz / "artifacts" / "m\u00e1s.html", "<p>m</p>")
    tool = {"name": "extra", "description": "show m\u00e1s.html"}
    raw = json.dumps(tool, ensure_ascii=True)
    assert "\\u00e1" in raw
    _write(raiz / "custom-tools" / "extra.json", raw)
    migrate(raiz, home)
    assert page.read_bytes() == b"<p>m</p>"
    assert _item_of(raiz, page)["reason"] == "the custom tool 'extra' names it"


def _unparsable_tool_names_the_page(raiz, home, tmp_path):
    page = _write(raiz / "artifacts" / "board.html", "<p>b</p>")
    _write(raiz / "custom-tools" / "broken.json", b"{not json: show board.html \xff")
    migrate(raiz, home)
    assert page.read_bytes() == b"<p>b</p>"
    assert _item_of(raiz, page)["reason"] == "the custom tool 'broken' names it"


def _sibling(text, stays):
    def check(raiz, home, tmp_path):
        _write(raiz / "artifacts" / "data.json", "{}")
        page = _write(raiz / "artifacts" / "dash.html", text)
        migrate(raiz, home)
        item = _item_of(raiz, page)
        if stays:
            assert (item["result"], item["reason"]) == ("skipped", "it reads data.json")
            assert page.read_bytes() == text.encode()
        else:
            assert item["result"] == "imported"
            assert (raiz / "artifacts" / "dash" / "index.html").read_bytes() == text.encode()
        assert (raiz / "artifacts" / "data.json").read_bytes() == b"{}"
    return check


def _end_to_end(raiz, home, tmp_path):
    migrate(raiz, home)
    store = raiz / "artifacts"
    held = []
    for top, dirs, names in os.walk(raiz):
        rel_top = Path(top).relative_to(raiz).as_posix()
        dirs[:] = [d for d in dirs if d != ".git" and not (rel_top == "." and d == "artifacts-migration")]
        for name in names:
            if name.lower().endswith(".json"):
                try:
                    data = json.loads(Path(top, name).read_bytes())
                except ValueError:
                    continue
                held += [s for s in artifact_migration._strings(data) if s.startswith(str(raiz) + "/")]
    assert held and str(store / "codeworld") in held
    assert [p for p in held if not os.path.exists(p)] == []
    named = set()
    for tool in (raiz / "custom-tools").iterdir():
        for s in artifact_migration._strings(json.loads(tool.read_bytes())):
            named |= set(re.findall(r"[A-Za-z0-9_-]+\.html?\b", s))
    assert named == {"codeworld.html"}
    assert all(artifacts.resolver(store, name) is not None for name in named)


COUPLING_ROWS = [
    ("repoint: the old folder itself", _repoint_equal_path),
    ("repoint: a path below it", _repoint_below),
    ("repoint: not a prefix match (-x)", _repoint_not_a_prefix),
    ("repoint: ensure_ascii file, non-ASCII app data path", _repoint_ascii_escaped),
    ("mentions: .md and .log listed, untouched", _other_files_only_listed),
    ("mentions: another artifact's old path listed, untouched", _cross_reference_only_listed),
    ("mentions: a custom tool naming the old path", _tool_listed),
    ("repoint: a source outside the app data is not rewritten", _outside_source_not_rewritten),
    ("page stays: named in a description", _page_stays(lambda r: None)),
    ("page stays: named inside code", _page_stays(
        lambda r: _set_codeworld_tool(r, code="const P = 'artifacts/codeworld.html';"))),
    ("page stays: named in another case", _page_stays(
        lambda r: _set_codeworld_tool(r, description="muestra CodeWorld.HTML"))),
    ("page stays: accented name, JSON-escaped", _accented_page_named_escaped),
    ("page stays: unparsable tool file", _unparsable_tool_names_the_page),
    ("page moves: only xcodeworld.html is named", _page_moves_when_only_a_longer_name_is_named),
    ("sibling: fetch('data.json') stays", _sibling("<script>fetch('data.json')</script>", True)),
    ("sibling: ./data.json stays", _sibling('<a href="./data.json">d</a>', True)),
    ("sibling: a name that is no sibling moves", _sibling("<script>fetch('other.json')</script>", False)),
    ("end to end: every path held exists, every named page resolves", _end_to_end),
]


@pytest.mark.parametrize("check", [r[1] for r in COUPLING_ROWS], ids=[r[0] for r in COUPLING_ROWS])
def test_real_data_couplings(install, tmp_path, check):
    raiz, home = install
    check(raiz, home, tmp_path)


# ── Table 4: an apps.json that cannot be read blocks the whole move ─────────


def _without_lock(tree: dict) -> dict:
    return {k: v for k, v in tree.items() if k != "artifacts-migration.lock"}


def _break_with(data):
    def breaks(path: Path):
        path.unlink()
        _write(path, data)
    return breaks


def _break_chmod(path: Path):
    path.chmod(0)


def _break_directory(path: Path):
    path.unlink()
    path.mkdir()


def _break_dangling(path: Path):
    path.unlink()
    os.symlink(path.parent / "gone.json", path)


def _restore(path: Path, original: bytes):
    if path.is_symlink() or path.is_file():
        path.chmod(0o600) if not path.is_symlink() else None
        path.unlink()
    elif path.is_dir():
        path.rmdir()
    path.write_bytes(original)


UNREADABLE_ROWS = [
    ("invalid JSON", _break_with(b"{not json"), False),
    ("a JSON list", _break_with(b"[]"), False),
    ("bytes that are not UTF-8", _break_with(b"\xff\xfe"), False),
    ("chmod 000", _break_chmod, False),
    ("a directory", _break_directory, False),
    ("a dangling symlink", _break_dangling, False),
    ("a rerun over a placing item", _break_with(b"{not json"), True),
]


@pytest.mark.parametrize("breaks, placing", [(r[1], r[2]) for r in UNREADABLE_ROWS],
                         ids=[r[0] for r in UNREADABLE_ROWS])
def test_unreadable_apps_json_blocks_the_move(install, monkeypatch, breaks, placing):
    raiz, home = install
    registry = raiz / "apps.json"
    original = registry.read_bytes()
    if placing:
        with monkeypatch.context() as m:
            _arm(m, os, "rename", lambda s, d: Path(d) == raiz / "artifacts" / "agents")
            with pytest.raises(Crash):
                migrate(raiz, home)
        assert _item_of(raiz, raiz / "artefactos" / "agents")["state"] == "placing"
    breaks(registry)
    chmodded = breaks is _break_chmod
    if chmodded:
        registry.chmod(0o600)
    before = (_without_lock(snap(raiz)), snap(home))
    if chmodded:
        registry.chmod(0)
    lines = []
    try:
        result = migration_v1.migrate_v1(raiz, home, log=lines.append)
    finally:
        if chmodded:
            registry.chmod(0o600)
    assert result["status"] == "blocked" and result["reason"].startswith("apps.json cannot be read (")
    assert (_without_lock(snap(raiz)), snap(home)) == before
    assert lines == [f"artifacts migration blocked: {result['reason']}; it runs again at the next start"]
    _restore(registry, original)
    assert migrate(raiz, home)["status"] == "finished"
    assert json.loads(registry.read_bytes())["agents"]["cwd"] == str(raiz / "artifacts" / "agents")
