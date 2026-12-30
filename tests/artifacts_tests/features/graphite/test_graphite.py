"""Graphite for artifacts (2.12.0): the switch in artifact.json, the stylesheet in its low cascade layer, the releases
ECH0 ships and keeps (latest follows, a pin stays), the address that serves them, and the frozen copy an export
carries."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from backend.adapters.files import graphite_releases
from backend.adapters.files import template as artifact_template
from backend.adapters.git import store as artifact_store
from backend.domain import graphite
from backend.domain.graphite import Choice, Release
from backend.domain.rules import manifest_error
from backend.features.export import handler as export
from backend.features.graphite import handler as served
from graphite_ship import ship


# ── a fake ECH0 that ships Graphite (tests/graphite_ship.py) ─────────────────────────────────────────────────────────
@pytest.fixture
def ech0(tmp_path, monkeypatch):
    """ECH0's copies (store-installed and bundled) and the plugin's archive, bound to the features."""
    copies = [tmp_path / "plugins" / "nix-ui" / "ui" / "vendor", tmp_path / "bundle" / "nix-ui" / "ui" / "vendor"]
    releases = graphite_releases.VendorReleases(sources=lambda: [c for c in copies if c.is_dir()],
                                                archive=tmp_path / "data" / "graphite", fallback=lambda: None)
    monkeypatch.setattr(served, "releases", releases)
    monkeypatch.setattr(served, "artifact_store", artifact_store)
    monkeypatch.setattr(export, "artifact_store", artifact_store)
    return copies, releases


# ── the switch ──────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("value, error", [
    ({"use": True, "version": "latest"}, None),
    ({"use": True}, None),
    ({"use": True, "version": "0.14.16"}, None),
    ({"use": False}, None),
    ({"use": "yes"}, "graphite.use must be true or false"),
    ({"use": True, "version": "v1"}, 'graphite.version must be "latest" or a version like "0.14.16"'),
    ({"use": True, "version": "0.14"}, 'graphite.version must be "latest" or a version like "0.14.16"'),
    ({"use": True, "colour": "red"}, "unknown graphite keys: colour"),
    (True, 'graphite must be an object like {"use": true, "version": "latest"}'),
])
def test_the_switch_is_checked_like_every_manifest_key(value, error):
    assert graphite.choice_error(value) == error
    manifest = {"name": "demo", "title": "Demo", "graphite": value}
    assert manifest_error(manifest, "demo") == error


def test_no_switch_or_a_broken_one_is_off_and_one_word_names_a_choice():
    assert graphite.choice_of({"name": "demo"}) == graphite.OFF_CHOICE
    assert graphite.choice_of({"graphite": {"use": "yes"}}) == graphite.OFF_CHOICE
    assert graphite.choice_of({"graphite": {"use": True}}) == Choice(True, "latest")
    assert graphite.choice_of({"graphite": {"use": True, "version": "0.14.15"}}).pinned
    assert graphite.choice_from_word(None) == graphite.choice_from_word("latest") == Choice(True, "latest")
    assert graphite.choice_from_word("off") == graphite.OFF_CHOICE
    assert graphite.choice_from_word("0.14.15") == Choice(True, "0.14.15")
    with pytest.raises(ValueError):
        graphite.choice_from_word("newest")


def test_a_new_artifact_has_graphite_on_following_the_latest(tmp_path):
    """The default (2.12.0): the template already wore Graphite, so a new artifact uses ECH0's and follows it."""
    artifact_store.create(tmp_path, "demo", "Demo")
    manifest = json.loads((tmp_path / "demo" / "artifact.json").read_text())
    assert manifest["graphite"] == {"use": True, "version": "latest"}
    html = (tmp_path / "demo" / "index.html").read_text()
    head = html.split("</head>", 1)[0]
    assert '<link rel="stylesheet" href="/.ech0/graphite/graphite.css">' in head
    assert "<style>" not in html and "--paper:" not in html, "the tokens come from ECH0, not inline"
    # The link is the page's first stylesheet: `graphite` is the first, lowest layer of any the page adds.
    assert head.index("/.ech0/graphite/graphite.css") < head.index("<script>")
    assert "<body>\n<main></main>\n</body>" in html


def test_a_pinned_artifact_names_its_version_only_in_its_manifest(tmp_path):
    artifact_store.create(tmp_path, "demo", "Demo", graphite=Choice(True, "0.14.15"))
    manifest = json.loads((tmp_path / "demo" / "artifact.json").read_text())
    assert manifest["graphite"] == {"use": True, "version": "0.14.15"}
    assert 'href="/.ech0/graphite/graphite.css"' in (tmp_path / "demo" / "index.html").read_text()


def test_with_graphite_off_the_page_carries_its_own_style_and_needs_nothing_from_ech0(tmp_path):
    artifact_store.create(tmp_path, "demo", "Demo", graphite=graphite.OFF_CHOICE)
    assert json.loads((tmp_path / "demo" / "artifact.json").read_text())["graphite"] == {"use": False}
    html = (tmp_path / "demo" / "index.html").read_text()
    assert "/.ech0/" not in html and "<link" not in html
    assert "--paper:" in html and "html { background: var(--paper); }" in html
    assert html == artifact_template.render("Demo", "es", graphite.OFF_CHOICE)["index.html"]


def test_a_caller_s_own_page_gets_no_switch(tmp_path):
    artifact_store.create(tmp_path, "demo", "Demo", page="<p>mine</p>")
    assert "graphite" not in json.loads((tmp_path / "demo" / "artifact.json").read_text())


# ── the layer ───────────────────────────────────────────────────────────────────────────────────────────────────────
def _blocks(css: str) -> list[str]:
    """The top-level statements of `css` (comments dropped): each a prelude with its block, or an at-rule with `;`."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    found, depth, start = [], 0, 0
    for i, ch in enumerate(css):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                found.append(css[start:i + 1].strip())
                start = i + 1
        elif ch == ";" and depth == 0:
            found.append(css[start:i + 1].strip())
            start = i + 1
    assert depth == 0 and not css[start:].strip()
    return found


def test_all_of_graphite_sits_in_one_low_cascade_layer():
    """Styles outside a layer beat every layered style, whatever the order or specificity: the artifact's own CSS
    always wins over Graphite's, with no !important."""
    release = Release("0.14.16", ':root { --paper: #101010; }\n@media (prefers-color-scheme: light) { :root { --paper: #fff; } }')
    css = graphite.stylesheet(release, served.BASE)
    blocks = _blocks(css)
    assert len(blocks) == 1 and blocks[0].startswith("@layer graphite {"), blocks[:2]
    inner = blocks[0][len("@layer graphite {"):-1]
    assert "--paper: #101010" in inner and "@media (prefers-color-scheme: light)" in inner
    assert "html { background: var(--paper); }" in inner and ":focus-visible" in inner
    assert "!important" not in css


def test_the_base_typography_is_one_file_for_both_ways():
    assert artifact_template.BASE.strip() in served.BASE
    off = artifact_template.render("T", "es", graphite.OFF_CHOICE)["index.html"]
    for rule in ("main { max-width: var(--main-width);", "button {", ":root[data-clear] { background: transparent;"):
        assert rule in off and rule in served.BASE


# ── the releases ────────────────────────────────────────────────────────────────────────────────────────────────────
def test_latest_is_the_newest_copy_ech0_ships_and_each_one_is_kept(tmp_path, ech0):
    copies, releases = ech0
    ship(copies[1], "0.14.15")
    assert releases.latest().version == "0.14.15"
    ship(copies[0], "0.14.16", colour="#000000")
    assert releases.latest().version == "0.14.16"
    assert releases.versions() == ["0.14.15", "0.14.16"]
    kept = tmp_path / "data" / "graphite"
    assert sorted(p.name for p in kept.iterdir()) == ["0.14.15", "0.14.16"]
    assert graphite_releases.read_copy(kept / "0.14.15").version == "0.14.15"


def test_a_pinned_release_stays_after_ech0_moves_on(tmp_path, ech0):
    copies, releases = ech0
    ship(copies[0], "0.14.15", colour="#111111")
    assert releases.latest().version == "0.14.15"
    # ECH0 updates its UI: the copy now holds 0.14.16 and 0.14.15 is gone from it.
    ship(copies[0], "0.14.16", colour="#222222")
    assert releases.latest().version == "0.14.16"
    old = releases.get("0.14.15")
    assert old is not None and "--paper: #111111" in old.tokens
    assert releases.get("0.13.0") is None


def test_a_copy_whose_files_differ_from_its_lock_is_not_graphite(tmp_path, ech0):
    copies, releases = ech0
    ship(copies[0], "0.14.16")
    (copies[0] / "graphite.iife.js").write_bytes(b"tampered")
    assert releases.latest() is None and releases.versions() == []


def test_with_no_copy_the_runtime_s_tokens_stand_in(tmp_path):
    releases = graphite_releases.VendorReleases(sources=lambda: [], archive=None, fallback=lambda: ":root{--paper:#1}")
    found = releases.latest()
    assert found.version == graphite.BUILTIN and found.components is None
    assert b"has Graphite's tokens but not its components" in graphite.script(found)


@pytest.mark.parametrize("have, want, got", [
    (["0.14.15", "0.14.16"], "0.14.15", "0.14.15"),
    (["0.13.0", "0.14.16"], "0.14.2", "0.13.0"),
    (["0.14.16"], "0.12.0", "0.14.16"),
    ([], "0.14.16", None),
])
def test_a_pin_this_computer_never_had_gets_the_nearest(have, want, got):
    assert graphite.nearest(have, want) == got


# ── the address ─────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("path, parsed", [
    ("/.ech0/graphite/graphite.css", (None, "graphite.css")),
    ("/.ech0/graphite/graphite.js", (None, "graphite.js")),
    ("/.ech0/graphite/latest/graphite.css", ("latest", "graphite.css")),
    ("/.ech0/graphite/0.14.16/graphite.js", ("0.14.16", "graphite.js")),
    ("/.ech0/graphite/../graphite.css", None),
    ("/.ech0/graphite/tokens.css", None),
    ("/.ech0/graphite/0.14/graphite.css", None),
])
def test_the_address_names_a_file_and_maybe_a_release(path, parsed):
    assert graphite.parse_address(path) == parsed


def _artifact(root: Path, name: str, choice) -> None:
    artifact_store.create(root, name, name.title(), graphite=choice)


def _header(answer, name):
    return dict(answer.headers)[name]


def test_the_artifact_s_manifest_decides_which_release_answers(tmp_path, ech0):
    copies, _releases = ech0
    root = tmp_path / "artifacts"
    ship(copies[0], "0.14.15", colour="#111111")
    _artifact(root, "follows", None)
    _artifact(root, "pinned", Choice(True, "0.14.15"))
    _artifact(root, "plain", graphite.OFF_CHOICE)
    assert _header(served.answer(graphite.STYLE_ADDRESS, "GET", root=root, label="follows"),
                   "ECH0-Graphite-Version") == "0.14.15"
    ship(copies[0], "0.14.16", colour="#222222")
    follows = served.answer(graphite.STYLE_ADDRESS, "GET", root=root, label="follows")
    pinned = served.answer(graphite.STYLE_ADDRESS, "GET", root=root, label="pinned")
    assert follows.status == pinned.status == 200
    assert _header(follows, "ECH0-Graphite-Version") == "0.14.16" and b"#222222" in follows.body
    assert _header(pinned, "ECH0-Graphite-Version") == "0.14.15" and b"#111111" in pinned.body
    assert _header(follows, "Cache-Control") == "no-cache"
    assert "immutable" in _header(pinned, "Cache-Control")
    assert _header(follows, "Content-Type").startswith("text/css")
    assert _header(follows, "Access-Control-Expose-Headers") == "ECH0-Graphite-Version"
    assert follows.body.startswith(b"/* Graphite 0.14.16") and b"@layer graphite {" in follows.body
    plain = served.answer(graphite.STYLE_ADDRESS, "GET", root=root, label="plain")
    assert plain.status == 404 and b"Graphite is off for this artifact" in plain.body
    script = served.answer(graphite.SCRIPT_ADDRESS, "GET", root=root, label="follows")
    assert script.body == b"/* gr-* 0.14.16 */ customElements;"
    assert _header(script, "Content-Type").startswith("application/javascript")


def test_a_release_named_in_the_path_wins_and_no_artifact_means_latest(tmp_path, ech0):
    copies, releases = ech0
    root = tmp_path / "artifacts"
    ship(copies[0], "0.14.15")
    releases.versions()  # seen, so kept
    ship(copies[0], "0.14.16")
    _artifact(root, "plain", graphite.OFF_CHOICE)
    named = served.answer("/.ech0/graphite/0.14.15/graphite.css", "GET", root=root, label="plain")
    assert named.status == 200 and _header(named, "ECH0-Graphite-Version") == "0.14.15"
    assert _header(served.answer(graphite.STYLE_ADDRESS, "GET"), "ECH0-Graphite-Version") == "0.14.16"
    assert _header(served.answer(graphite.STYLE_ADDRESS, "GET", root=root, label="nobody"),
                   "ECH0-Graphite-Version") == "0.14.16"
    near = served.answer("/.ech0/graphite/0.14.20/graphite.css", "GET")
    assert _header(near, "ECH0-Graphite-Version") == "0.14.16" and _header(near, "Cache-Control") == "no-cache"


def test_the_address_revalidates_answers_head_and_refuses_writes(tmp_path, ech0):
    copies, _releases = ech0
    ship(copies[0], "0.14.16")
    first = served.answer(graphite.STYLE_ADDRESS, "GET")
    again = served.answer(graphite.STYLE_ADDRESS, "GET", _header(first, "ETag"))
    assert again.status == 304 and again.body == b""
    head = served.answer(graphite.STYLE_ADDRESS, "HEAD")
    assert head.status == 200 and head.body == b"" and _header(head, "Content-Length") == str(len(first.body))
    assert served.answer(graphite.STYLE_ADDRESS, "POST").status == 405
    assert served.answer("/.ech0/graphite/secret.txt", "GET").status == 404


# ── the frozen copy ─────────────────────────────────────────────────────────────────────────────────────────────────
PAGE = ('<!doctype html><html><head><link rel="stylesheet" href="/.ech0/graphite/graphite.css">'
        '<style>main { color: rgb(1, 2, 3); }</style>'
        '<script src="/.ech0/graphite/graphite.js" defer></script></head><body><main><gr-button>Hi</gr-button></main>'
        '</body></html>')


def test_freezing_points_every_page_at_a_copy_inside_and_drops_the_switch(ech0):
    copies, _releases = ech0
    ship(copies[0], "0.14.16")
    manifest = {"name": "demo", "title": "Demo", "graphite": {"use": True, "version": "latest"}}
    files = {"index.html": PAGE.encode(), "docs/more.html": PAGE.encode(), "theme.css":
             b'@import url("/.ech0/graphite/graphite.css");', "data.json": b'{"x": "/.ech0/graphite/graphite.css"}'}
    manifest, out, versions = export.freeze(manifest, files)
    assert "graphite" not in manifest and versions == ["0.14.16"]
    index = out["index.html"].decode()
    assert 'href="ech0-graphite/0.14.16/graphite.css"' in index
    assert 'src="ech0-graphite/0.14.16/graphite.js"' in index and "/.ech0/" not in index
    assert 'href="../ech0-graphite/0.14.16/graphite.css"' in out["docs/more.html"].decode()
    assert out["theme.css"] == b'@import url("ech0-graphite/0.14.16/graphite.css");'
    assert out["data.json"] == files["data.json"], "only pages and stylesheets are rewritten"
    css = out["ech0-graphite/0.14.16/graphite.css"].decode()
    assert _blocks(css)[0].startswith("@layer graphite {")
    assert out["ech0-graphite/0.14.16/graphite.js"] == b"/* gr-* 0.14.16 */ customElements;"


def test_a_pinned_artifact_freezes_its_pin_even_after_ech0_moved_on(ech0):
    copies, releases = ech0
    ship(copies[0], "0.14.15")
    releases.versions()  # seen, so kept
    ship(copies[0], "0.14.16")
    _manifest, out, versions = export.freeze({"name": "d", "title": "D", "graphite": {"use": True, "version": "0.14.15"}},
                                             {"index.html": PAGE.encode()})
    assert versions == ["0.14.15"] and "ech0-graphite/0.14.15/graphite.css" in out


def test_an_artifact_that_never_points_at_graphite_is_copied_as_it_is(ech0):
    files = {"index.html": b"<p>plain</p>"}
    manifest, out, versions = export.freeze({"name": "d", "title": "D"}, files)
    assert out == files and versions == [] and manifest == {"name": "d", "title": "D"}


def test_the_clean_export_another_plugin_publishes_carries_graphite_frozen(tmp_path, ech0):
    copies, _releases = ech0
    ship(copies[0], "0.14.16")
    root = tmp_path / "artifacts"
    _artifact(root, "demo", None)
    manifest, files = export.committed_files(root, "demo", 100, 8 * 1024 * 1024)
    assert "graphite" not in manifest
    assert 'href="ech0-graphite/0.14.16/graphite.css"' in files["index.html"].decode()
    # Only what the page points at goes in: the template links the stylesheet, not the components.
    assert "ech0-graphite/0.14.16/graphite.css" in files and "ech0-graphite/0.14.16/graphite.js" not in files
    _manifest, plain = artifact_store.committed_files(root, "demo", 100, 8 * 1024 * 1024)
    with pytest.raises(ValueError, match="with its Graphite frozen in"):
        export.committed_files(root, "demo", 100, sum(len(d) for d in plain.values()) + 1000)


def test_the_standalone_copy_is_kept_beside_the_artifacts(tmp_path, ech0, monkeypatch):
    from backend.adapters import exports as export_folders

    copies, _releases = ech0
    monkeypatch.setattr(export, "exports", export_folders)
    ship(copies[0], "0.14.16")
    root = tmp_path / "artifacts"
    _artifact(root, "demo", None)
    folder, versions = export.export_artifact(root, "demo")
    folder = Path(folder)
    assert folder.parent == tmp_path / "artifacts-exports" and folder.name.startswith("demo-")
    assert versions == ["0.14.16"]
    assert (folder / "ech0-graphite" / "0.14.16" / "graphite.css").is_file()
    assert "graphite" not in json.loads((folder / "artifact.json").read_text())
    page = (folder / "index.html").read_text()
    assert "/.ech0/" not in page and 'href="ech0-graphite/0.14.16/graphite.css"' in page
