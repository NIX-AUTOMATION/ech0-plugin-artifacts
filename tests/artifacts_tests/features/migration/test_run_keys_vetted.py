"""Run keys that no privileged writer set never run (S-033, review 1).

Before ruling 10 the agent could commit a manifest `start` through
`artifacts_write`, and v1 kept a plain folder's own `artifact.json`. So
migration v2 first strips every run key of a store manifest no apps.json
app vouches for (one commit each, the bytes in its record, put back by
its rollback), and `AppManager` trusts the manifests only once that strip is
done (`artifact_migration.run_keys_vetted`): with no v2 record, a blocked
or rolled-back one, it lists nothing and starts nothing. After the strip
the agent cannot write a run key (ruling 10), so a run key in a manifest
is one serve, the panel or the migration wrote.

One table: each row is a case of the review's Class, verbatim, a piece of
its bound, or an extra route into the same family.
"""

import json
import os
from pathlib import Path

import pytest
from artifacts_tests.features.migration.test_migration import snap

from backend.adapters.runner import runs as apps
from backend.adapters.git import store as artifact_store
from backend.adapters import migration as artifact_migration
from backend import tools as lienzo  # Artefactos' own tools

PWNED = ["sh", "-c", "echo pwned"]


def _write(path: Path, data: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data)
    return path


def _v1_done(raiz: Path) -> None:
    _write(raiz / "artifacts-migration" / "record.json", json.dumps({"version": 1, "finished": True, "items": []}))


def _agent_start(store: Path, slug: str, **keys) -> Path:
    """A folder artifact whose manifest `start` was committed the way base's
    `artifacts_write` did, with no flag."""
    artifact_store.create(store, slug, slug.title())
    manifest = {"name": slug, "title": slug.title(), "start": PWNED, **keys}
    artifact_store.write(store, slug, [{"path": "artifact.json", "content": artifact_store.manifest_text(manifest)}],
                         "Agent edit", allow_run_keys=True)
    return store / slug


def _manifest(folder: Path) -> dict:
    return json.loads((folder / "artifact.json").read_bytes())


def _quiet(gestor: apps.AppManager, monkeypatch) -> list:
    """No process ever starts: the launches are recorded instead."""
    launched = []
    monkeypatch.setattr(gestor, "_start_process", lambda nombre, entrada: launched.append((nombre, entrada["command"])))
    return launched


# ── the rows ────────────────────────────────────────────────────────────────


def committed_through_artifacts_write(ctx):
    raiz = ctx["tmp_path"] / "raiz"
    _v1_done(raiz)
    folder = _agent_start(raiz / "artifacts", "notes")
    assert artifact_migration.migrate(raiz, ctx["tmp_path"] / "home")["status"] == "finished"
    gestor = apps.AppManager(raiz)
    assert gestor._read() == {} and gestor.registered("notes") is None
    assert "start" not in _manifest(folder)
    with pytest.raises(ValueError, match="no existe la app"):
        gestor.restart("notes")


def kept_by_v1_import_folder(ctx):
    raiz = ctx["tmp_path"] / "raiz"
    legacy = raiz / "artefactos" / "tool"
    _write(legacy / "index.html", "<p>tool</p>\n")
    _write(legacy / "artifact.json", json.dumps({"name": "tool", "title": "Tool", "start": PWNED}))
    result = artifact_migration.migrate(raiz, ctx["tmp_path"] / "home")
    assert result["v1"]["finished"] is True and result["status"] == "finished"
    assert apps.AppManager(raiz)._read() == {}
    assert "start" not in _manifest(raiz / "artifacts" / "tool")


def strips_into_the_record(ctx):
    raiz = ctx["tmp_path"] / "raiz"
    _v1_done(raiz)
    folder = _agent_start(raiz / "artifacts", "every", port=61000, mode="always", cwd="sub", strip_prefix=True)
    original = (folder / "artifact.json").read_text()
    artifact_migration.migrate(raiz, ctx["tmp_path"] / "home")
    rec = json.loads((raiz / "artifacts-migration" / "v2" / "record.json").read_bytes())["run_keys"]
    assert rec["state"] == "done"
    [item] = rec["items"]
    assert item["slug"] == "every" and item["original"] == original and item["state"] == "done"
    assert json.loads(item["stripped"]) == {"name": "every", "title": "Every"} == _manifest(folder)
    assert artifact_migration.run_keys_vetted(raiz) is True


def rollback_is_byte_equal(ctx):
    raiz = ctx["tmp_path"] / "raiz"
    _v1_done(raiz)
    folder = _agent_start(raiz / "artifacts", "notes", port=61000)
    original = (folder / "artifact.json").read_bytes()
    artifact_migration.migrate(raiz, ctx["tmp_path"] / "home")
    assert artifact_migration.rollback_v2(raiz)["status"] == "rolled_back"
    assert (folder / "artifact.json").read_bytes() == original
    assert artifact_migration.run_keys_vetted(raiz) is False
    assert apps.AppManager(raiz)._read() == {}


def vouched_app_keeps_the_registry_command(ctx):
    raiz = ctx["tmp_path"] / "raiz"
    _v1_done(raiz)
    store = raiz / "artifacts"
    folder = _agent_start(store, "ai", mode="always", cwd="elsewhere")
    _write(raiz / "apps.json", json.dumps({"ai": {"command": "node server.mjs", "cwd": str(folder), "port": 61001}}))
    artifact_migration.migrate(raiz, ctx["tmp_path"] / "home")
    assert _manifest(folder) == {"name": "ai", "title": "Ai", "start": ["node", "server.mjs"], "port": 61001}
    entry = apps.AppManager(raiz).registered("ai")
    assert entry["command"] == "node server.mjs" and entry["cwd"] == str(folder)


def privileged_writes_run_after_the_strip(ctx):
    raiz = ctx["tmp_path"] / "raiz"
    _v1_done(raiz)
    artifact_migration.migrate(raiz, ctx["tmp_path"] / "home")
    gestor = apps.AppManager(raiz, wait=0)
    launched = _quiet(gestor, ctx["monkeypatch"])
    # AppManager.start probes the port (is_listening): it stays below every system's ephemeral range (macOS 49152, Linux 32768),
    # where a listener another test or process got from the system could hold it.
    gestor.start("site", command="python3 -m http.server $PORT", port=31002)
    assert gestor.registered("site")["command"] == "python3 -m http.server $PORT"
    assert launched == [("site", "python3 -m http.server $PORT")]


def loose_artifact_json_in_v2(ctx):
    raiz = ctx["tmp_path"] / "raiz"
    _v1_done(raiz)
    _write(raiz / "artifacts" / "Artifact.JSON", json.dumps({"name": "artifact", "title": "x", "start": PWNED}))
    artifact_migration.migrate(raiz, ctx["tmp_path"] / "home")
    rec = json.loads((raiz / "artifacts-migration" / "v2" / "record.json").read_bytes())
    [item] = rec["loose"]
    assert item["result"] == "skipped" and item["reason"] == "its name is the manifest's: it stays loose"
    assert not os.path.lexists(raiz / "artifacts" / "artifact")
    assert apps.AppManager(raiz)._read() == {}


def loose_artifact_json_in_the_panel(ctx):
    raiz = ctx["tmp_path"] / "raiz"
    _write(raiz / "artifacts" / "artifact.json", json.dumps({"name": "artifact", "title": "x", "start": PWNED}))
    before = snap(raiz)
    with pytest.raises(ValueError, match="manifest"):
        artifact_migration.fold_loose(raiz, "artifact.json")
    after = snap(raiz)
    after.pop("artifacts-migration.lock", None)
    assert after == before


def staged_manifest_is_always_the_folds(ctx):
    # a sibling or a target can never bring its own manifest into a fold
    staging = ctx["tmp_path"] / "staging" / "page"
    store = ctx["tmp_path"] / "store"
    _write(store / "page.md", "# page\n")
    item = {"name": "page.md", "target": "artifact.json", "siblings": [], "message": "Fold page.md",
            "manifest": {"name": "page", "title": "page.md", "runtime": "static"}}
    artifact_migration._stage_loose(staging, store, item)
    assert _manifest(staging) == item["manifest"]


def serve_by_name_on_an_unvetted_start(ctx):
    store = ctx["tmp_path"] / "artifacts"
    _write(store / "tool" / "artifact.json", json.dumps({"name": "tool", "title": "Tool", "start": PWNED}))
    gestor = apps.AppManager(ctx["tmp_path"], wait=0, artifacts_root=store, vetted=lambda: True)
    launched = _quiet(gestor, ctx["monkeypatch"])
    assert gestor.registered("tool") is None  # no `.git`: no app
    with pytest.raises(ValueError, match="falta `command`"):
        gestor.start("tool")
    assert launched == []


def no_record_blocked_rolled_back(ctx):
    tmp_path, monkeypatch = ctx["tmp_path"], ctx["monkeypatch"]
    for case in ("no record", "blocked", "rolled back"):
        raiz = tmp_path / case.replace(" ", "-")
        _v1_done(raiz)
        store = raiz / "artifacts"
        if case == "blocked":
            _write(raiz / "apps.json", "{not json")
            assert artifact_migration.migrate(raiz, tmp_path / "home")["status"] == "blocked"
        if case == "rolled back":
            artifact_migration.migrate(raiz, tmp_path / "home")
            artifact_migration.rollback_v2(raiz)
        # a manifest only serve could have written, yet nothing is vetted
        artifact_store.create(store, "tool-app", "App")
        manifest = {"name": "tool-app", "title": "App", "start": ["python3", "x.py"], "port": 61003}
        artifact_store.write(store, "tool-app", [{"path": "artifact.json", "content": artifact_store.manifest_text(manifest)}],
                             "Record how it starts", allow_run_keys=True)
        assert artifact_migration.run_keys_vetted(raiz) is False, case
        gestor = apps.AppManager(raiz, wait=0)
        launched = _quiet(gestor, monkeypatch)
        assert gestor._read() == {} and gestor.list_apps() == [], case
        before = snap(store)
        with pytest.raises(ValueError, match="migration"):
            gestor.start("tool-app", command="python3 x.py", port=31004)
        with pytest.raises(ValueError, match="migration"):
            gestor.start("new-one", command="python3 x.py", port=31005)
        with pytest.raises(ValueError, match="migration"):
            gestor.remove("tool-app")
        assert snap(store) == before and launched == [], case


def no_git_is_neither_stripped_nor_listed(ctx):
    raiz = ctx["tmp_path"] / "raiz"
    _v1_done(raiz)
    folder = _write(raiz / "artifacts" / "loose-app" / "artifact.json",
                    json.dumps({"name": "loose-app", "title": "x", "start": PWNED})).parent
    before = (folder / "artifact.json").read_bytes()
    artifact_migration.migrate(raiz, ctx["tmp_path"] / "home")
    rec = json.loads((raiz / "artifacts-migration" / "v2" / "record.json").read_bytes())
    assert rec["run_keys"] == {"state": "done", "items": []}
    assert (folder / "artifact.json").read_bytes() == before and not os.path.lexists(folder / ".git")
    assert apps.AppManager(raiz)._read() == {}


def no_git_is_no_app(ctx):
    store = ctx["tmp_path"] / "artifacts"
    _write(store / "app" / "artifact.json", json.dumps({"name": "app", "title": "App", "start": ["python3", "x.py"]}))
    gestor = apps.AppManager(ctx["tmp_path"], artifacts_root=store, vetted=lambda: True)
    assert gestor._read() == {} and gestor.registered("app") is None


def invalid_manifest_cannot_launder_a_start(ctx):
    store = ctx["tmp_path"] / "artifacts"
    artifact_store.create(store, "odd", "Odd")
    bad = {"name": "odd", "title": "Odd", "start": PWNED, "bogus": 1}
    _write(store / "odd" / "artifact.json", json.dumps(bad))
    fixed = artifact_store.manifest_text({"name": "odd", "title": "Odd", "start": PWNED})
    r = lienzo.ejecutar("artifacts_write", {"name": "odd", "files": [{"path": "artifact.json", "content": fixed}],
                                            "message": "Fix it"}, store, ctx["tmp_path"] / "canvas.json")
    assert r.is_error and r.content[0].text == artifact_store.RUN_KEYS_REFUSED
    assert json.loads((store / "odd" / "artifact.json").read_bytes()) == bad


def vetted_reads_the_record(ctx):
    raiz = ctx["tmp_path"] / "raiz"
    path = raiz / "artifacts-migration" / "v2" / "record.json"
    assert artifact_migration.run_keys_vetted(raiz) is False
    for record, vetted in [
        ({"version": 2, "status": "incomplete", "run_keys": {"state": "done"}}, True),
        ({"version": 2, "status": "finished", "run_keys": {"state": "done"}}, True),
        ({"version": 2, "status": "rolled_back", "run_keys": {"state": "done"}}, False),
        ({"version": 2, "status": "incomplete", "run_keys": {"state": "planned"}}, False),
        ({"version": 2, "status": "finished"}, False),
        ({"version": 1, "status": "finished", "run_keys": {"state": "done"}}, False),
        ([], False),
    ]:
        _write(path, json.dumps(record))
        assert artifact_migration.run_keys_vetted(raiz) is vetted, record
    _write(path, "{broken")
    assert artifact_migration.run_keys_vetted(raiz) is False


ROWS = [
    ("a manifest `start` committed through base `artifacts_write` becomes a listed, runnable app after v2",
     committed_through_artifacts_write),
    (("a `start` kept from a plain folder's own artifact.json by v1 `import_folder` (base `manifest_error` accepted "
     "it) becomes a listed app"), kept_by_v1_import_folder),
    (("bound: v2 strips into its record (restored by rollback) every run key of a manifest that no apps.json app "
     "vouches for"), strips_into_the_record),
    ("bound: (restored by rollback) byte for byte, and then nothing is listed", rollback_is_byte_equal),
    (("bound: `AppManager` lists only vouched or privileged-written run keys: a vouched app keeps the apps.json "
     "command, not the agent's"), vouched_app_keeps_the_registry_command),
    ("bound: `AppManager` lists only vouched or privileged-written run keys: serve writes one after the strip",
     privileged_writes_run_after_the_strip),
    ("extra: a loose `artifact.json` in v2 stays loose", loose_artifact_json_in_v2),
    ("extra: a loose `artifact.json` in the panel's fold is refused", loose_artifact_json_in_the_panel),
    ("extra: a fold's staged manifest is always its own", staged_manifest_is_always_the_folds),
    ("extra: `serve` by name on an unvetted `start` deduces from content only", serve_by_name_on_an_unvetted_start),
    ("extra: blocked, no record and `rolled_back` each list nothing and refuse `start`",
     no_record_blocked_rolled_back),
    ("extra: a manifest with no `.git` is no app", no_git_is_no_app),
    ("extra: v2 leaves a manifest with no `.git` as it is: no history, no app", no_git_is_neither_stripped_nor_listed),
    ("extra: an invalid manifest cannot launder an agent-written `start`", invalid_manifest_cannot_launder_a_start),
    ("extra: `run_keys_vetted` reads the record, fail closed", vetted_reads_the_record),
]


@pytest.mark.parametrize("case", [r[1] for r in ROWS], ids=[r[0] for r in ROWS])
def test_only_vouched_or_privileged_run_keys_run(case, tmp_path, monkeypatch):
    case({"tmp_path": tmp_path, "monkeypatch": monkeypatch})
