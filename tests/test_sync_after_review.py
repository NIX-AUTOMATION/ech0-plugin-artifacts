"""Artifacts' `nix.sync@1` after the independent review of Orbit E5 part A: each test pins a defect the review found
(its name says which, r1, r2...) and the behaviour that replaced it."""

from __future__ import annotations

import base64
import hashlib
import time

from sync_mover import Mover, both_ways
from test_sync_artifacts import Box, boxes  # noqa: F401  (fixture)

SET = "artifacts"


def provider_globals(box) -> dict:
    """The globals of the provider module this box really runs: other tests of this suite import the backend again
    under the same name, so `import backend.sync_provider` may give another copy than the one the box uses."""
    return type(box.adapter).scan.__globals__


def files_rules_of(box):
    """The staging rules module this box's engine and staging really use (see `provider_globals`)."""
    rules = type(box.engine).changes.__globals__["files_rules"]
    assert rules.__dict__ is type(box.staging).write.__globals__
    return rules


# ---- 4. another device's artifact never replaces a local one that was not shared ---------------------------------


def test_r1_a_local_only_here_artifact_with_the_same_name_is_not_overwritten(boxes):
    a, b, mover = boxes("a"), boxes("b"), Mover()
    b.make("plan", {"index.html": "<h1>Plan de B</h1>", "notas.md": "solo en B"}, everywhere=False)  # «Solo aquí»
    time.sleep(0.05)
    a.make("plan", {"index.html": "<h1>Plan de A</h1>"})  # another artifact, chosen «En todas» on A
    mover.pull(a.device, b.device, SET)
    assert (b.text("plan", "index.html"), b.text("plan", "notas.md")) == ("<h1>Plan de B</h1>", "solo en B")
    items = {i["id"]: i for i in b.device.owner("items", set=SET)["items"]}
    assert items["plan"]["scope"] == "here", items["plan"]
    # the person is told, in words, what happened and what to do
    assert items["plan"]["why"]["code"] == "same_name" and "rename" in items["plan"]["why"]["en"]
    assert mover.refused == [] and mover.later == []
    # no piece of A's plan was taken on B
    assert [p for p in (b.home / "data").rglob("*") if p.is_file() and "nix-sync-staging" in p.parts] == []


def test_r2_a_deletion_never_trashes_a_local_only_here_artifact_with_the_same_name(boxes):
    a, b, mover = boxes("a"), boxes("b"), Mover()
    b.make("plan", {"index.html": "el plan de B"}, everywhere=False)  # B's own, «Solo aquí» by default
    b.device.op("changes", set=SET)  # B's scan has seen it
    time.sleep(0.05)
    a.make("plan", {"index.html": "A"})
    from backend.adapters.git import folders

    folders.trash(a.root, "plan")  # A's own plan, never sent anywhere, goes to A's trash
    mover.pull(a.device, b.device, SET)
    assert b.text("plan", "index.html") == "el plan de B"


def test_a_shared_artifact_still_follows_and_a_received_one_is_all_here(boxes):
    a, b, mover = boxes("a"), boxes("b"), Mover()
    links = both_ways((a.device, b.device))
    a.make("doc", {"index.html": "uno"})
    mover.settle(links, SET)
    assert {i["id"]: i for i in b.device.owner("items", set=SET)["items"]}["doc"]["scope"] == "all"
    b.write("doc", {"index.html": "dos"})
    mover.settle(links, SET)
    assert a.text("doc", "index.html") == "dos"


def test_trashing_an_artifact_drops_its_choice_so_a_new_one_with_that_name_starts_here(boxes):
    a, b, mover = boxes("a"), boxes("b"), Mover()
    links = both_ways((a.device, b.device))
    a.make("doc", {"index.html": "compartido"})  # «En todas»
    mover.settle(links, SET)
    from backend.adapters.git import folders

    folders.trash(a.root, "doc")
    mover.settle(links, SET)
    assert not (b.root / "doc").exists()
    a.make("doc", {"index.html": "otro, privado"}, everywhere=False)
    b.make("doc", {"index.html": "otro de B"}, everywhere=False)
    for box in (a, b):  # trashed here, or a received deletion: the choice went with it
        item = {i["id"]: i for i in box.device.owner("items", set=SET)["items"]}["doc"]
        assert (item["scope"], item["chosen"]) == ("here", False)
    mover.settle(links, SET)
    assert a.text("doc", "index.html") == "otro, privado" and b.text("doc", "index.html") == "otro de B"


def test_choosing_all_clears_the_same_name_mark(boxes):
    a, b, mover = boxes("a"), boxes("b"), Mover()
    b.make("plan", {"index.html": "B"}, everywhere=False)
    a.make("plan", {"index.html": "A"})
    mover.pull(a.device, b.device, SET)
    b.device.owner("scope.set", set=SET, id="plan", scope="all")
    item = {i["id"]: i for i in b.device.owner("items", set=SET)["items"]}["plan"]
    assert item["scope"] == "all" and "why" not in item


def test_files_write_takes_no_piece_of_an_item_kept_here(boxes):
    b = boxes("b")
    b.make("plan", {"index.html": "B"}, everywhere=False)
    b.device.op("changes", set=SET)
    data = b"otro"
    answer = b.device.op("files.write", set=SET, id="plan", stamp=f"{int(time.time() * 1000):015d}.00000.{'a' * 16}",
                         path="index.html", size=len(data), sha256=hashlib.sha256(data).hexdigest(), offset=0,
                         data=base64.b64encode(data).decode())
    assert answer == {"path": "index.html", "received": 0, "complete": False, "error": "kept_here"}


# ---- 5. an apply of an artifact is all or nothing ----------------------------------------------------------------


def _fail_on(monkeypatch, name):
    import shutil as _shutil

    import backend.sync_provider as provider

    real = _shutil.copyfile

    def flaky(src, dst, *args, **kw):
        if str(dst).endswith(name):
            raise OSError(28, "No space left on device")
        return real(src, dst, *args, **kw)

    monkeypatch.setattr(provider.shutil, "copyfile", flaky)
    return lambda: monkeypatch.setattr(provider.shutil, "copyfile", real)


def test_r4_an_apply_that_fails_half_way_never_sends_the_mixture_back(boxes, monkeypatch):
    a, b, mover = boxes("a"), boxes("b"), Mover()
    links = both_ways((a.device, b.device))
    a.make("plan", {"a.html": "v1", "b.html": "v1"})
    mover.settle(links, SET)
    time.sleep(0.05)
    a.write("plan", {"a.html": "v2", "b.html": "v2"})
    heal = _fail_on(monkeypatch, "b.html.nix-sync-tmp")
    mover.pull(a.device, b.device, SET)  # answered later ("failed") on B, nothing of it written
    assert [r["reason"] for r in mover.later] == ["failed"]
    assert (b.text("plan", "a.html"), b.text("plan", "b.html")) == ("v1", "v1")
    assert not [p for p in (b.root / "plan").rglob("*nix-sync-*")]
    mover.pull(b.device, a.device, SET)  # B's scan records nothing: nothing goes back
    assert (a.text("plan", "a.html"), a.text("plan", "b.html")) == ("v2", "v2")
    heal()  # the disk has room again
    mover.settle(links, SET)
    assert (a.text("plan", "a.html"), a.text("plan", "b.html")) == ("v2", "v2")
    assert (b.text("plan", "a.html"), b.text("plan", "b.html")) == ("v2", "v2")


def test_a_failing_commit_puts_every_file_back(boxes, monkeypatch):
    a, b, mover = boxes("a"), boxes("b"), Mover()
    git_store = provider_globals(b)["git_store"]  # the very module the provider commits through

    links = both_ways((a.device, b.device))
    a.make("plan", {"a.html": "v1", "gone.html": "x"})
    mover.settle(links, SET)
    before = b.history("plan")
    a.write("plan", {"a.html": "v2", "gone.html": None, "new.html": "n"})
    real = git_store._commit

    def broken(repo, message):
        raise OSError(5, "I/O error")

    monkeypatch.setattr(git_store, "_commit", broken)
    mover.pull(a.device, b.device, SET)
    monkeypatch.setattr(git_store, "_commit", real)
    assert (b.text("plan", "a.html"), b.text("plan", "gone.html"), b.text("plan", "new.html")) == ("v1", "x", None)
    assert b.history("plan") == before
    # the index is back too: the store's next own write commits only what it writes
    b.write("plan", {"other.html": "o"})
    assert b.text("plan", "a.html") == "v1"
    mover.settle(links, SET)
    assert a.text("plan", "a.html") == b.text("plan", "a.html")
    assert a.text("plan", "other.html") == "o"


def test_a_crash_half_way_is_undone_by_the_next_scan_and_never_recorded(boxes):
    import json as _json

    a, b, mover = boxes("a"), boxes("b"), Mover()
    links = both_ways((a.device, b.device))
    a.make("plan", {"a.html": "v1", "b.html": "v1"})
    mover.settle(links, SET)
    marked = len(b.device.engine.journal.page(SET, 0, 1000))
    # what a crash leaves: the marker, one old file aside, one new file in its place, one written beside
    folder = b.root / "plan"
    head = b.adapter._head("plan")
    work = b.home / "data" / "nix-sync-applying"
    work.mkdir(parents=True, exist_ok=True)
    (work / "plan.json").write_text(_json.dumps({"slug": "plan", "fresh": False, "head": head,
                                                  "paths": ["a.html", "b.html"], "wanted": ["a.html", "b.html"],
                                                  "existed": ["a.html", "b.html"]}))
    (folder / "a.html").replace(folder / "a.html.nix-sync-old")
    (folder / "a.html").write_text("v2")
    (folder / "b.html.nix-sync-tmp").write_text("v2")
    b.device.op("changes", set=SET)  # the next scan
    assert (b.text("plan", "a.html"), b.text("plan", "b.html")) == ("v1", "v1")
    assert not list(folder.glob("*nix-sync-*")) and not (work / "plan.json").exists()
    assert len(b.device.engine.journal.page(SET, 0, 1000)) == marked  # nothing recorded as a local change


def test_a_crash_after_the_commit_is_finished_by_the_next_scan(boxes):
    import json as _json

    a, b, mover = boxes("a"), boxes("b"), Mover()
    a.make("plan", {"a.html": "v1"})
    mover.settle(both_ways((a.device, b.device)), SET)
    folder = b.root / "plan"
    work = b.home / "data" / "nix-sync-applying"
    work.mkdir(parents=True, exist_ok=True)
    (work / "plan.json").write_text(_json.dumps({"slug": "plan", "fresh": False, "head": "0" * 40,
                                                  "paths": ["a.html"], "wanted": ["a.html"], "existed": ["a.html"]}))
    (folder / "a.html.nix-sync-old").write_text("v0")
    b.device.op("changes", set=SET)
    assert b.text("plan", "a.html") == "v1" and not list(folder.glob("*nix-sync-*"))


def test_names_another_computer_cannot_hold_are_refused_up_front(boxes):
    from backend.nix_sync.files import path_error

    for bad in ("CON", "nul.txt", "a/aux.html", "com1", "LPT9.md", "a:b.html", "dir/x:y", "q?.html", "t<.md",
                "dot.", "space ", "f.nix-sync-tmp"):
        assert path_error(bad) == "bad_path", bad
    for good in ("index.html", "console.html", "con-tacto.md", "a/b/c.txt", "nulo.md"):
        assert path_error(good) is None, good


def test_an_artifact_with_such_a_name_does_not_travel_and_says_why(boxes):
    a, b, mover = boxes("a"), boxes("b"), Mover()
    a.make("plan", {"index.html": "x"})
    from backend.adapters.git import store as git_store

    git_store.write(a.root, "plan", [{"path": "notes:1.md", "content": "y"}], "edit")
    mover.settle(both_ways((a.device, b.device)), SET)
    assert not (b.root / "plan").exists()
    item = {i["id"]: i for i in a.device.owner("items", set=SET)["items"]}["plan"]
    assert item["can_travel"] is False and item["why"]["code"] == "bad_name"


# ---- 6. only Orbit is the mover -----------------------------------------------------------------------------------


def test_a_plugin_that_made_itself_principal_of_orbits_contract_is_not_the_mover(boxes):
    from sync_mover import assert_refused

    a = boxes("a")
    a.ctx.mover = "copycat"  # another plugin named itself principal of nix.orbit@1 (principal.set)
    for op, kw in (("changes", {}), ("apply", {"changes": []}), ("files.read", {"id": "x", "path": "a"})):
        assert_refused(lambda: a.device.op(op, caller="copycat", set=SET, **kw), "not_mover")
        assert_refused(lambda: a.device.op(op, caller="orbit", set=SET, **kw), "not_mover")  # not the principal now
    a.ctx.mover = "orbit"
    a.device.op("changes", caller="orbit", set=SET)


# ---- 7. a restored backup loses nothing in either direction (the journal of its own) -------------------------------


def _restore_journal(box, backup, replace):
    import os
    import shutil

    from backend.nix_sync import Engine, Journal, open_file

    box.con.close()
    for suffix in ("-wal", "-shm"):
        (box.home / "data" / f"nix-sync.db{suffix}").unlink(missing_ok=True)
    if replace:
        shutil.copyfile(backup / "nix-sync.db", box.home / "data" / "nix-sync.db.new")
        os.replace(box.home / "data" / "nix-sync.db.new", box.home / "data" / "nix-sync.db")
    else:
        shutil.copyfile(backup / "nix-sync.db", box.home / "data" / "nix-sync.db")
    shutil.copyfile(backup / "nix-sync-side.json", box.home / "data" / "nix-sync-side.json")
    box.con = open_file(box.home / "data" / "nix-sync.db")
    box.engine = Engine(box.ctx, box.adapter, Journal(box.con), staging=box.staging)
    box.device.engine = box.engine


def test_a_journal_restored_from_a_backup_loses_nothing(boxes, tmp_path):
    import shutil

    for replace in (False, True):
        a, b, mover = boxes(f"a{int(replace)}"), boxes(f"b{int(replace)}"), Mover()
        links = both_ways((a.device, b.device))
        a.make("uno", {"index.html": "1"})
        mover.settle(links, SET)
        a.con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        a.device.op("changes", set=SET)
        backup = tmp_path / f"backup{int(replace)}"
        shutil.copytree(a.home / "data", backup)
        a.make("dos", {"index.html": "2"})
        mover.settle(links, SET)
        epoch = a.engine.journal.epoch
        _restore_journal(a, backup, replace)
        a.make("tres", {"index.html": "3"})
        a.make("cuatro", {"index.html": "4"})
        mover.settle(links, SET)
        assert all(b.text(s, "index.html") == t for s, t in (("uno", "1"), ("dos", "2"), ("tres", "3"),
                                                              ("cuatro", "4")))
        if replace:  # another file: a new epoch and a new node
            assert a.engine.journal.epoch != epoch
        a.con.close()


# ---- should fix: staging bounded, pages bounded, hashes kept ---------------------------------------------------------


def test_r3_staging_is_bounded_whatever_a_peer_sends(boxes):
    b = boxes("b")
    data = base64.b64encode(b"x" * 1024).decode()
    sha = hashlib.sha256(b"x" * 1024).hexdigest()
    full = 0
    for stamp_i in range(50):
        stamp = f"{1765000000000 + stamp_i:015d}.00000.{'a' * 16}"
        for i in range(30):
            got = b.device.op("files.write", set=SET, id=f"x{stamp_i}", stamp=stamp, path=f"f{i}.bin", size=1024,
                              sha256=sha, offset=0, data=data)
            full += got.get("error") == "staging_full"
    staged = sum(p.stat().st_size for p in (b.home / "data" / "nix-sync-staging").rglob("*") if p.is_file())
    assert staged < 1024 * 1024, f"{staged} bytes kept for items that were never offered by any change"
    assert full > 0


def test_a_newer_version_of_an_item_drops_the_pieces_of_the_older_one(boxes):
    b = boxes("b")
    data = base64.b64encode(b"x" * 10).decode()
    sha = hashlib.sha256(b"x" * 10).hexdigest()
    for stamp_i in range(5):
        stamp = f"{1765000000000 + stamp_i:015d}.00000.{'a' * 16}"
        b.device.op("files.write", set=SET, id="plan", stamp=stamp, path="a.bin", size=10, sha256=sha, offset=0,
                    data=data)
    folders = [p for p in (b.home / "data" / "nix-sync-staging").iterdir() if p.is_dir()]
    assert len(folders) == 1


def test_one_item_never_stages_more_than_an_item_may_hold(boxes, monkeypatch):
    import pytest
    from ech0_plugin import errors

    b = boxes("b")
    monkeypatch.setattr(files_rules_of(b), "ITEM_MAX", 25)
    stamp = f"{1765000000000:015d}.00000.{'a' * 16}"
    sha = hashlib.sha256(b"y" * 20).hexdigest()
    b.device.op("files.write", set=SET, id="plan", stamp=stamp, path="a.bin", size=20, sha256=sha, offset=0, data="")
    with pytest.raises(errors.Invalid, match="too_large"):
        b.device.op("files.write", set=SET, id="plan", stamp=stamp, path="b.bin", size=20, sha256=sha, offset=0,
                    data="")


def test_with_a_small_staging_every_artifact_still_arrives(boxes, monkeypatch):
    a, b, mover = boxes("a"), boxes("b"), Mover()
    monkeypatch.setattr(files_rules_of(b), "STAGED_ITEMS_MAX", 2)
    for i in range(5):
        a.make(f"art{i}", {"index.html": f"<p>{i}</p>"})
    mover.settle(both_ways((a.device, b.device)), SET)
    assert all(b.text(f"art{i}", "index.html") == f"<p>{i}</p>" for i in range(5))


def test_a_changes_page_holds_no_more_files_than_staging_takes(boxes, monkeypatch):
    a = boxes("a")
    files_rules = files_rules_of(a)
    for i in range(20):
        a.make(f"art{i:02d}", {"index.html": "x" * 100})
    page = a.device.op("changes", set=SET, limit=100)
    assert len(page["changes"]) == files_rules.STAGED_ITEMS_MAX and page["more"] is True
    weight = sum(f["size"] for f in page["changes"][0]["data"]["files"])
    monkeypatch.setattr(files_rules, "PAGE_FILE_BYTES", 2 * weight + 1)
    page = a.device.op("changes", set=SET, limit=100)
    assert len(page["changes"]) == 2 and page["more"] is True  # two items' files fit, a third does not
    monkeypatch.setattr(files_rules, "PAGE_FILE_BYTES", 10)
    assert len(a.device.op("changes", set=SET, limit=100)["changes"]) == 1  # one item always goes, even alone too big


def test_an_item_this_device_already_has_needs_no_pieces(boxes):
    a, b, mover = boxes("a"), boxes("b"), Mover()
    a.make("plan", {"index.html": "<p>1</p>"})
    mover.settle(both_ways((a.device, b.device)), SET)
    change = [c for c in a.device.op("changes", set=SET)["changes"] if c["id"] == "plan"][0]
    f = change["data"]["files"][0]
    got = b.device.op("files.write", set=SET, id="plan", stamp=change["stamp"], path=f["path"], size=f["size"],
                      sha256=f["sha256"], offset=0, data="")
    assert got == {"path": f["path"], "received": f["size"], "complete": True}
    assert not any(p.is_file() for p in (b.home / "data" / "nix-sync-staging").rglob("*"))


def test_a_file_is_hashed_again_only_when_its_size_or_time_changed(boxes, monkeypatch):
    import os

    a = boxes("a")
    a.make("plan", {"index.html": "<p>1</p>", "b.md": "b"})
    calls = []
    provider = provider_globals(a)
    real = provider["sha256_file"]
    monkeypatch.setitem(provider, "sha256_file", lambda p: calls.append(p) or real(p))
    first = a.adapter.read(SET, "plan")
    n = len(calls)
    assert n == len(first["files"])
    assert a.adapter.read(SET, "plan") == first and len(calls) == n  # nothing changed: nothing hashed
    target = a.root / "plan" / "b.md"
    target.write_text("otro")
    st = target.stat()
    os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    again = a.adapter.read(SET, "plan")
    assert len(calls) == n + 1 and again != first
