"""The built-in viewer (S-037): a folder artifact with neither an HTML entry
nor a way to run shows its main file.

`artifact_store.viewer_file` picks the main file, `bridge.resolve` answers
`{"kind": "viewer", ...}` for a folder that would otherwise be missing, and
`bridge.serve_viewer` answers ECH0's viewer page at `/` and the raw file at
`/<quoted main file>` (Range included), nothing else. Every row talks to a
real `proxy_apps.Proxy` on an ephemeral loopback port (or calls the pure
pieces), over a store in `tmp_path`, with fake hosts only. Each row names
the mutant it kills.
"""

import asyncio
import base64
import hashlib
import html
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient
from artifacts_tests.features.address.test_address import (  # noqa: F401 — `store` and `web` are fixtures
    AWS,
    CF,
    LAN,
    PNG,
    _folder_artifact,
    _make,
    ask,
    browse,
    flat_host,
    layered,
    store,
    web,
    web_missing,
)

from backend.adapters.git import store as artifact_store
from backend.features.address import handler as bridge
from backend.adapters import proxy as proxy_apps

OUTSIDE = b"OUTSIDE-MARKER-7f3a"
CLIP = bytes(range(256)) * 3 + bytes(range(232))  # 1000 bytes, each offset known
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script><circle r="4"/></svg>'
PDF = b"%PDF-1.4\n%demo\n1 0 obj << >> endobj\ntrailer << >>\n%%EOF\n"
HOSTILE_MD = ("# Notes\n\n<script>alert(1)</script>\n\n<img src=x onerror=alert(1)>\n\n"
              "[x](javascript:alert(1))\n\n</pre><script>alert(2)</script>\n\n**bold** and `code`\n")
CODE = "def greet(name):\n    return f'<b>{name}</b>'\n"
TEXT = "line one\nline two & <three>\n"


def _viewer(root, slug, files, title=None, manifest=None):
    """A folder artifact with `files` and no index.html."""
    folder = _folder_artifact(root, slug, title, files, manifest)
    (folder / "index.html").unlink()
    return folder


# ── the main file: artifact_store.viewer_file ───────────────────────────────

# One literal row per VIEWER_TYPES entry: (suffix, kind, Content-Type).
TYPE_ROWS = [
    (".png", "image", "image/png"),
    (".jpg", "image", "image/jpeg"),
    (".jpeg", "image", "image/jpeg"),
    (".gif", "image", "image/gif"),
    (".webp", "image", "image/webp"),
    (".avif", "image", "image/avif"),
    (".svg", "image", "image/svg+xml"),
    (".mp4", "video", "video/mp4"),
    (".webm", "video", "video/webm"),
    (".pdf", "pdf", "application/pdf"),
    (".md", "markdown", "text/plain; charset=utf-8"),
    (".markdown", "markdown", "text/plain; charset=utf-8"),
    (".txt", "text", "text/plain; charset=utf-8"),
    (".csv", "text", "text/plain; charset=utf-8"),
    (".json", "text", "text/plain; charset=utf-8"),
    (".log", "text", "text/plain; charset=utf-8"),
    (".xml", "text", "text/plain; charset=utf-8"),
    (".yaml", "text", "text/plain; charset=utf-8"),
    (".yml", "text", "text/plain; charset=utf-8"),
    (".toml", "text", "text/plain; charset=utf-8"),
    (".py", "text", "text/plain; charset=utf-8"),
    (".js", "text", "text/plain; charset=utf-8"),
    (".mjs", "text", "text/plain; charset=utf-8"),
    (".ts", "text", "text/plain; charset=utf-8"),
    (".css", "text", "text/plain; charset=utf-8"),
    (".sh", "text", "text/plain; charset=utf-8"),
    (".sql", "text", "text/plain; charset=utf-8"),
]


def test_the_viewer_types_are_exactly_the_list():
    # kills a type added or dropped without its row (an HTML type above all)
    assert artifact_store.VIEWER_TYPES == {s: (k, t) for s, k, t in TYPE_ROWS}
    assert artifact_store.VIEWER_KINDS == ("markdown", "pdf", "image", "video", "text")
    assert artifact_store.VIEWER_SCAN_MAX == 500


@pytest.mark.parametrize("suffix, kind, _ctype", TYPE_ROWS, ids=[r[0] for r in TYPE_ROWS])
def test_each_listed_type_is_the_main_file(tmp_path, suffix, kind, _ctype):
    root = tmp_path / "artifacts"
    _viewer(root, "one", {f"file{suffix}": b"x"})
    assert artifact_store.viewer_file(root, "one") == (f"file{suffix}", kind)


@pytest.mark.parametrize("name", ["page.html", "page.htm", "page.xhtml", "tool.exe", "data.bin", "noext"])
def test_a_page_or_an_unlisted_type_is_never_the_main_file(tmp_path, name):
    # kills a pick that takes any regular file, or one that renders HTML inline
    root = tmp_path / "artifacts"
    _viewer(root, "one", {name: b"<p>x</p>"})
    assert artifact_store.viewer_file(root, "one") is None


def _pick_outside_symlink(root, tmp_path):
    (tmp_path / "secret.png").write_bytes(PNG)
    folder = _viewer(root, "one", {})
    (folder / "photo.png").symlink_to(tmp_path / "secret.png")


def _pick_outside_symlink_beside_a_text(root, tmp_path):
    _pick_outside_symlink(root, tmp_path)
    (root / "one" / "zz.txt").write_text("ok")


def _pick_inside_symlink(root, tmp_path):
    folder = _viewer(root, "one", {"real.txt": "x"})
    (folder / "a.md").symlink_to(folder / "real.txt")


def _pick_dot_file(root, tmp_path):
    _viewer(root, "one", {".secret.md": "x"})


def _pick_manifest_alone(root, tmp_path):
    _viewer(root, "one", {})


def _pick_start_and_readme(root, tmp_path):
    _viewer(root, "one", {"README.md": "x", "run.sh": "x"}, manifest={"start": ["sh", "run.sh"]})


def _pick_deduced_start_and_readme(root, tmp_path):
    _viewer(root, "one", {"README.md": "x", "app.py": "print(1)"})


def _pick_node_runtime(root, tmp_path):
    _viewer(root, "one", {"README.md": "x", "package.json": "{}"})


def _pick_index_html(root, tmp_path):
    _folder_artifact(root, "one", files={"notes.md": "x"})


def _pick_html_entry(root, tmp_path):
    _viewer(root, "one", {"notes.md": "x", "page.htm": "<p>x</p>"}, manifest={"entry": "page.htm"})


def _pick_fifo(root, tmp_path):
    folder = _viewer(root, "one", {})
    os.mkfifo(folder / "notes.md")


def _pick_folder_named_like_a_file(root, tmp_path):
    folder = _viewer(root, "one", {})
    (folder / "notes.md").mkdir()


def _pick_upper_suffix(root, tmp_path):
    _viewer(root, "one", {"PHOTO.PNG": PNG})


def _pick_nested_entry(root, tmp_path):
    _viewer(root, "one", {"docs/notes.md": "x", "top.txt": "x"}, manifest={"entry": "docs/notes.md"})


def _pick_unlisted_entry(root, tmp_path):
    _viewer(root, "one", {"tool.exe": "x", "b.txt": "x"}, manifest={"entry": "tool.exe"})


def _pick_symlinked_entry(root, tmp_path):
    folder = _viewer(root, "one", {"b.txt": "x"}, manifest={"entry": "a.md"})
    (tmp_path / "out.md").write_text("x")
    (folder / "a.md").symlink_to(tmp_path / "out.md")


def _pick_backslash(root, tmp_path):
    _viewer(root, "one", {"a\\b.md": "x", "z.txt": "x"})


def _pick_too_long(root, tmp_path):
    _viewer(root, "one", {"a" * 200 + ".md": "x", "z.txt": "x"})


def _pick_only_exe(root, tmp_path):
    _viewer(root, "one", {"tool.exe": "x"})


def _pick_kinds(*names):
    def make(root, tmp_path):
        _viewer(root, "one", {name: b"x" for name in names})
    return make


def _pick_casefolded(root, tmp_path):
    _viewer(root, "one", {"b.md": "x", "C.md": "x", "a.txt": "x"})


def _pick_entries(count):
    """A folder of exactly `count` entries (the manifest, .git and the rest)."""
    def make(root, tmp_path):
        folder = _viewer(root, "one", {})
        have = len(os.listdir(folder))
        for i in range(count - have - 1):
            (folder / f"blob{i:04d}.bin").write_bytes(b"")
        (folder / "zz.txt").write_text("x")
        assert len(os.listdir(folder)) == count
    return make


PICK_ROWS = {
    "an outside symlink: none (kills following links)": (_pick_outside_symlink, None),
    "an outside symlink beside a text: the text": (_pick_outside_symlink_beside_a_text, ("zz.txt", "text")),
    "an inside symlink: none (kills is_file following links)": (_pick_inside_symlink, ("real.txt", "text")),
    "a dot file: none (kills dropping the dot check)": (_pick_dot_file, None),
    "artifact.json alone: none (kills dropping the manifest check)": (_pick_manifest_alone, None),
    "a start in the manifest and a README: none (kills ignoring start)": (_pick_start_and_readme, None),
    "a deduced python start and a README: none (kills ignoring the runtime)": (_pick_deduced_start_and_readme, None),
    "a node runtime with no start and a README: none": (_pick_node_runtime, None),
    "index.html: none, the static path serves it": (_pick_index_html, None),
    "an existing .htm entry: none (kills the HTML entry check)": (_pick_html_entry, None),
    "a fifo named notes.md: none (kills taking any entry)": (_pick_fifo, None),
    "a folder named notes.md: none": (_pick_folder_named_like_a_file, None),
    "an upper-case suffix: an image (kills a case-sensitive lookup)": (_pick_upper_suffix, ("PHOTO.PNG", "image")),
    "a nested entry: the entry (kills top level only)": (_pick_nested_entry, ("docs/notes.md", "markdown")),
    "an unlisted entry: the scan's pick (kills trusting any entry)": (_pick_unlisted_entry, ("b.txt", "text")),
    "a symlinked entry: the scan's pick (kills a link as the entry)": (_pick_symlinked_entry, ("b.txt", "text")),
    "only an .exe: none": (_pick_only_exe, None),
    "a name with a backslash: the next file (kills dropping the store-path check)": (_pick_backslash, ("z.txt", "text")),
    "a name over the path cap: the next file": (_pick_too_long, ("z.txt", "text")),
    "md and png: the markdown (kills the kind order)": (_pick_kinds("a.png", "z.md"), ("z.md", "markdown")),
    "pdf and png: the pdf": (_pick_kinds("a.png", "z.pdf"), ("z.pdf", "pdf")),
    "video and text: the video": (_pick_kinds("a.txt", "z.mp4"), ("z.mp4", "video")),
    "png and text: the image": (_pick_kinds("a.txt", "z.png"), ("z.png", "image")),
    "names by casefold: b.md before C.md (kills a plain name sort)": (_pick_casefolded, ("b.md", "markdown")),
    "500 entries: a viewer": (_pick_entries(500), ("zz.txt", "text")),
    "501 entries: none (kills the scan cap)": (_pick_entries(501), None),
}


@pytest.mark.parametrize("row", list(PICK_ROWS.values()), ids=list(PICK_ROWS))
def test_the_main_file_pick(tmp_path, row):
    make, expected = row
    root = tmp_path / "artifacts"
    make(root, tmp_path)
    assert artifact_store.viewer_file(root, "one") == expected


def test_a_scan_that_raises_is_no_viewer(tmp_path, monkeypatch):
    # kills an OSError escaping the pick (every caller would crash)
    root = tmp_path / "artifacts"
    _viewer(root, "one", {"notes.md": "x"})

    def broken(path):
        raise PermissionError(13, "denied")

    monkeypatch.setattr(artifact_store.os, "scandir", broken)
    assert artifact_store.viewer_file(root, "one") is None


def test_no_folder_is_no_viewer(tmp_path):
    root = tmp_path / "artifacts"
    root.mkdir()
    (root / "loose.md").write_text("x")
    assert artifact_store.viewer_file(root, "loose.md") is None
    assert artifact_store.viewer_file(root, "nope") is None


# ── list_folders, lienzo, server: the same helper ───────────────────────────


def test_list_folders_marks_a_viewer_folder_viewable(tmp_path, monkeypatch):
    root = tmp_path / "artifacts"
    _viewer(root, "notes", {"notes.md": "x"})
    _viewer(root, "empty", {})
    rows = {r["name"]: r for r in artifact_store.list_folders(root)}
    assert rows["notes"]["viewable"] is True and rows["empty"]["viewable"] is False
    # a scan that raises still lists the folder, not viewable (kills dropping the guard)
    monkeypatch.setattr(artifact_store.os, "scandir", lambda path: (_ for _ in ()).throw(PermissionError(13, "x")))
    rows = {r["name"]: r for r in artifact_store.list_folders(root)}
    assert set(rows) == {"notes", "empty"} and rows["notes"]["viewable"] is False


def test_list_folders_over_the_cap_is_not_viewable(tmp_path):
    root = tmp_path / "artifacts"
    _pick_entries(501)(root, tmp_path)
    [row] = artifact_store.list_folders(root)
    assert row["viewable"] is False


def _show(root, tmp_path, name):
    """The plugin's own `artifacts_show` (0.35.0's canvas tool `show`)."""
    from backend.features.show import tool as show_tool

    return show_tool.run(name, root, tmp_path / "canvas.json")


def test_show_accepts_a_viewer_folder(tmp_path):
    root = tmp_path / "artifacts"
    _viewer(root, "notes", {"notes.md": "x"})
    result = _show(root, tmp_path, "notes")
    assert not result.is_error and result.content[0].text == "Done: notes is in the canvas."


def test_show_refuses_a_folder_with_nothing_to_view_and_names_the_viewer(tmp_path, monkeypatch):
    root = tmp_path / "artifacts"
    _viewer(root, "empty", {"tool.exe": "x"})
    expected = ("The canvas cannot show 'empty' yet: it has no entry page (index.html) and no file the "
                "built-in viewer shows (an image, Markdown, a PDF, a video or a text file).")
    result = _show(root, tmp_path, "empty")
    assert result.is_error and result.content[0].text == expected
    # the raise row: a scan that raises refuses with the same words
    _viewer(root, "notes", {"notes.md": "x"})
    monkeypatch.setattr(artifact_store.os, "scandir", lambda path: (_ for _ in ()).throw(PermissionError(13, "x")))
    result = _show(root, tmp_path, "notes")
    assert result.is_error and result.content[0].text == expected.replace("'empty'", "'notes'")


def _padded(root, slug, count):
    """A viewer folder `slug` of exactly `count` top-level entries (the
    manifest, .git, blobs and one text file the viewer would show)."""
    folder = _viewer(root, slug, {})
    have = len(os.listdir(folder))
    for i in range(count - have - 1):
        (folder / f"blob{i:04d}.bin").write_bytes(b"")
    (folder / "zz.txt").write_text("x")
    assert len(os.listdir(folder)) == count
    return folder


def _caller_show_at_the_cap(root, tmp_path, monkeypatch):
    # block row: at the cap `show` accepts the folder
    _padded(root, "atcap", artifact_store.VIEWER_SCAN_MAX)
    result = _show(root, tmp_path, "atcap")
    return (result.is_error, result.content[0].text), (False, "Done: atcap is in the canvas.")


def _caller_show_over_the_cap(root, tmp_path, monkeypatch):
    # block row: over the cap `show` refuses, naming the viewer (kills an uncapped pick in show)
    _padded(root, "overcap", artifact_store.VIEWER_SCAN_MAX + 1)
    result = _show(root, tmp_path, "overcap")
    return (result.is_error, result.content[0].text), (True, (
        "The canvas cannot show 'overcap' yet: it has no entry page (index.html) and no file the "
        "built-in viewer shows (an image, Markdown, a PDF, a video or a text file)."))


CALLER_ROWS = {
    "lienzo show, block row: at the cap, accepted": _caller_show_at_the_cap,
    "lienzo show, block row: at cap+1, refused": _caller_show_over_the_cap,
}


@pytest.mark.parametrize("row", list(CALLER_ROWS.values()), ids=list(CALLER_ROWS))
def test_each_viewer_caller_meets_a_raise_and_the_scan_cap(tmp_path, monkeypatch, row):
    got, expected = row(tmp_path / "artifacts", tmp_path, monkeypatch)
    assert got == expected


# ── resolve: viewer on every tier ───────────────────────────────────────────


class NoApps:
    def registered(self, name):
        return None

    def target(self, name):
        return None


TIERS = {
    "mac, owner": ("mac", "owner", None),
    "lan, visitor": ("lan", "visitor", None),
    "web, owner": ("web", "owner", None),
    "web, visitor, visible": ("web", "visitor", True),
}


@pytest.mark.parametrize("tier, viewer, visible", list(TIERS.values()), ids=list(TIERS))
@pytest.mark.parametrize("suffix, kind", [(".png", "image"), (".mp4", "video"), (".pdf", "pdf"),
                                          (".md", "markdown"), (".py", "text")])
def test_resolve_answers_the_viewer(tmp_path, tier, viewer, visible, suffix, kind):
    root = tmp_path / "artifacts"
    # never main.py: app.py, main.py and server.py make a python runtime
    folder = _viewer(root, "one", {f"file{suffix}": b"x"}, title="One")
    got = bridge.resolve("one", tier, root, NoApps(), viewer, lambda name: bool(visible))
    assert got == {"kind": "viewer", "folder": folder, "main": f"file{suffix}", "type": kind, "title": "One"}


def test_resolve_keeps_a_private_viewer_missing_for_a_web_visitor(tmp_path):
    root = tmp_path / "artifacts"
    _viewer(root, "one", {"main.md": "x"})
    assert bridge.resolve("one", "web", root, NoApps(), "visitor", lambda name: False) == {"kind": "missing"}


def test_resolve_with_a_scan_that_raises_is_missing(tmp_path, monkeypatch):
    root = tmp_path / "artifacts"
    _viewer(root, "one", {"main.md": "x"})
    monkeypatch.setattr(artifact_store.os, "scandir", lambda path: (_ for _ in ()).throw(PermissionError(13, "x")))
    assert bridge.resolve("one", "mac", root, NoApps(), "owner", lambda name: True) == {"kind": "missing"}


# ── the page and the raw file, through the bridge on this Mac ───────────────


@pytest.fixture
def mac(tmp_path):
    root = tmp_path / "artifacts"
    _viewer(root, "photo", {"photo.png": PNG}, title="Photo")
    _viewer(root, "vector", {"vector.svg": SVG}, title="Vector")
    _viewer(root, "notes", {"notes.md": HOSTILE_MD}, title='<b>"Notes"</b>')
    _viewer(root, "paper", {"paper.pdf": PDF}, title="Paper")
    _viewer(root, "clip", {"clip.mp4": CLIP}, title="Clip")
    _viewer(root, "code", {"snippet.py": CODE}, title="Code")
    _viewer(root, "plain", {"log.txt": TEXT}, title="Plain")
    (root / "x").write_bytes(OUTSIDE)
    (tmp_path / "x").write_bytes(OUTSIDE)
    g, p = _make(tmp_path, root)
    port = p.start()
    yield SimpleNamespace(g=g, p=p, port=port, root=root, tmp=tmp_path,
                          host=lambda label: f"{label}.localhost:{port}")
    p.stop()
    g.stop_all()


def _one(r, name):
    values = r.headers.get(name, [])
    assert len(values) == 1, (name, values)
    return values[0]


def _csp() -> str:
    def digest(script):
        return base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode()
    return ("default-src 'none'; style-src 'unsafe-inline'; script-src 'self' 'sha256-"
            + digest(bridge.VIEWER_LOOK_SCRIPT) + "' 'sha256-" + digest(bridge.VIEWER_SCRIPT) + "'; "
            "connect-src 'self'; img-src 'self'; media-src 'self'")


LOOK = f"<script>{bridge.VIEWER_LOOK_SCRIPT}</script>"


def test_the_csp_is_exact_and_its_hash_is_the_inline_script():
    # kills 'unsafe-inline' in the script policy, and a script edited without its hash
    assert bridge.VIEWER_CSP == _csp()
    assert "'unsafe-inline'" not in bridge.VIEWER_CSP.split("script-src")[1].split(";")[0]
    markdown = (Path(__file__).resolve().parents[4] / "backend" / "features" / "address" / "ui" / "markdown.js").read_text(encoding="utf-8")
    viewer = (Path(__file__).resolve().parents[4] / "backend" / "features" / "address" / "ui" / "viewer.js").read_text(encoding="utf-8")
    assert bridge.VIEWER_SCRIPT == markdown + "\n" + viewer
    assert "</script" not in bridge.VIEWER_SCRIPT.lower() and "<!--" not in bridge.VIEWER_SCRIPT
    look = (Path(__file__).resolve().parents[4] / "backend" / "features" / "address" / "ui" / "look.js").read_text(encoding="utf-8")
    assert bridge.VIEWER_LOOK_SCRIPT == look
    assert "</script" not in look.lower() and "<!--" not in look


def test_framed_the_viewer_has_no_fill_and_takes_only_the_parents_theme_words():
    # Hector, 30-dec: beside the chat ECH0's gradient shows behind the file; opened alone it keeps Graphite's paper.
    style = bridge._VIEWER_STYLE
    assert "html { background: var(--paper); }" in style
    assert "html[data-clear] { background: transparent; color-scheme: normal; }" in style
    look = bridge.VIEWER_LOOK_SCRIPT
    assert "e.source !== window.parent" in look and 'd.ech0 !== "theme"' in look
    assert 'd.theme === "dia" || d.theme === "noche"' in look
    for never in ("innerHTML", "eval(", "fetch(", "location", "postMessage"):
        assert never not in look, never


def _page_headers(r):
    assert _one(r, "content-type") == "text/html; charset=utf-8"
    assert _one(r, "x-content-type-options") == "nosniff"
    assert _one(r, "content-security-policy") == _csp()
    assert int(_one(r, "content-length")) == len(r.body)


PAGE_ROWS = {
    "image": ("photo", '<img src="/photo.png" alt="photo.png">'),
    "svg only in <img>": ("vector", '<img src="/vector.svg" alt="vector.svg">'),
    "video": ("clip", '<video src="/clip.mp4" controls playsinline></video>'),
    "code": ("code", "<pre>def greet(name):\n    return f&#x27;&lt;b&gt;{name}&lt;/b&gt;&#x27;\n</pre>"),
    "text": ("plain", "<pre>line one\nline two &amp; &lt;three&gt;\n</pre>"),
}


@pytest.mark.parametrize("label, element", list(PAGE_ROWS.values()), ids=list(PAGE_ROWS))
def test_each_viewer_page(mac, label, element):
    r = ask(mac.port, mac.host(label), "/")
    assert r.status == 200
    _page_headers(r)
    assert r.body.decode().count(element) == 1, r.body
    # only ECH0's look script in <head>; no script of the content, and no other way to embed it
    body = r.body.decode()
    assert body.count(LOOK) == 1 and body.index(LOOK) < body.index("</head>")
    rest = body.replace(LOOK, "").encode()
    for tag in (b"<script", b"<object", b"<embed", b"<iframe"):
        assert tag not in rest.lower()
    assert SVG not in r.body


def test_the_markdown_page_carries_the_source_escaped_and_one_script(mac):
    r = ask(mac.port, mac.host("notes"), "/")
    assert r.status == 200
    _page_headers(r)
    body = r.body.decode()
    assert f'<pre id="ech0-source">{html.escape(HOSTILE_MD)}</pre>' in body
    assert '<article id="ech0-doc"></article>' in body
    # the only script is ours, whole, and the content's markup is text
    assert body.count("<script") == 2 and f"<script>{bridge.VIEWER_SCRIPT}</script>" in body and LOOK in body
    for raw in ("<script>alert", "<img src=x", "</pre><script>"):
        assert raw not in body
    # the title escaped (kills an unescaped title)
    assert "<title>&lt;b&gt;&quot;Notes&quot;&lt;/b&gt; · ECH0</title>" in body


def test_a_name_that_needs_escaping_is_escaped_and_quoted(tmp_path):
    root = tmp_path / "artifacts"
    _viewer(root, "odd", {'a "b" <c>.png': PNG})
    r = bridge.serve_viewer({"kind": "viewer", "folder": root / "odd", "main": 'a "b" <c>.png', "type": "image",
                             "title": "Odd"}, "GET", "/", [])
    assert '<img src="/a%20%22b%22%20%3Cc%3E.png" alt="a &quot;b&quot; &lt;c&gt;.png">' in r.body.decode()
    raw = bridge.serve_viewer({"kind": "viewer", "folder": root / "odd", "main": 'a "b" <c>.png', "type": "image",
                               "title": "Odd"}, "GET", "/a%20%22b%22%20%3Cc%3E.png", [])
    assert raw.status == "200 OK" and raw.file == root / "odd" / 'a "b" <c>.png'


RAW_ROWS = {
    "png": ("photo", "/photo.png", "image/png", PNG, True),
    "svg, sandboxed": ("vector", "/vector.svg", "image/svg+xml", SVG, True),
    "mp4": ("clip", "/clip.mp4", "video/mp4", CLIP, True),
    "pdf, no sandbox (ruling d)": ("paper", "/paper.pdf", "application/pdf", PDF, False),
    "markdown as text": ("notes", "/notes.md", "text/plain; charset=utf-8", HOSTILE_MD.encode(), True),
    "code as text": ("code", "/snippet.py", "text/plain; charset=utf-8", CODE.encode(), True),
}


@pytest.mark.parametrize("label, path, ctype, data, sandboxed", list(RAW_ROWS.values()), ids=list(RAW_ROWS))
def test_each_raw_file(mac, label, path, ctype, data, sandboxed):
    r = ask(mac.port, mac.host(label), path, extra="Sec-Fetch-Dest: document\r\n")
    assert r.status == 200 and r.body == data
    assert _one(r, "content-type") == ctype
    assert _one(r, "x-content-type-options") == "nosniff"
    assert _one(r, "cache-control") == "no-cache"
    assert _one(r, "accept-ranges") == "bytes"
    assert _one(r, "content-length") == str(len(data))
    assert r.headers.get("content-security-policy", []) == (["sandbox"] if sandboxed else [])


def test_the_pdf_page_is_a_redirect_to_the_raw_file(mac):
    r = ask(mac.port, mac.host("paper"), "/")
    assert r.status == 302 and _one(r, "location") == "/paper.pdf" and r.body == b""


def test_head_answers_the_heads_with_no_body(mac):
    r = ask(mac.port, mac.host("clip"), "/clip.mp4", method="HEAD")
    assert r.status == 200 and r.body == b"" and _one(r, "content-length") == str(len(CLIP))
    r = ask(mac.port, mac.host("photo"), "/", method="HEAD")
    assert r.status == 200 and r.body == b""


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE"])
def test_only_get_and_head(mac, method):
    r = ask(mac.port, mac.host("photo"), "/", method=method, extra="Content-Length: 0\r\n")
    assert r.status == 405 and _one(r, "allow") == "GET, HEAD"


def test_over_size_text_shows_the_words_and_a_raw_link(tmp_path):
    root = tmp_path / "artifacts"
    big = "a" * (bridge.VIEW_TEXT_MAX + 1)
    _viewer(root, "big", {"big.txt": big})
    what = {"kind": "viewer", "folder": root / "big", "main": "big.txt", "type": "text", "title": "Big"}
    for lang, words, link in (
        ("es", "Este archivo es demasiado grande para mostrarlo aquí.", "Abrir big.txt tal cual"),
        ("en", "This file is too large to show here.", "Open big.txt as it is"),
    ):
        body = bridge.serve_viewer(what, "GET", "/", [("Accept-Language", lang)]).body.decode()
        assert f"<p>{words}</p>" in body and f'<p><a href="/big.txt">{link}</a></p>' in body
        assert "aaaa" not in body, "kills reading past the cap"
    # exactly at the cap it shows (kills an off-by-one at the boundary)
    (root / "big" / "big.txt").write_text("a" * bridge.VIEW_TEXT_MAX)
    assert ("a" * bridge.VIEW_TEXT_MAX) in bridge.serve_viewer(what, "GET", "/", []).body.decode()


def test_an_unreadable_main_file_is_missing(tmp_path):
    root = tmp_path / "artifacts"
    folder = _viewer(root, "notes", {"notes.md": "x"})
    what = {"kind": "viewer", "folder": folder, "main": "notes.md", "type": "markdown", "title": "Notes"}
    os.chmod(folder / "notes.md", 0)
    try:
        assert bridge.serve_viewer(what, "GET", "/", []) is None
        assert bridge.serve_viewer(what, "GET", "/notes.md", []) is None
    finally:
        os.chmod(folder / "notes.md", 0o600)


def test_a_main_file_swapped_for_a_symlink_or_a_fifo_is_missing(tmp_path):
    root = tmp_path / "artifacts"
    folder = _viewer(root, "notes", {"notes.md": "x"})
    what = {"kind": "viewer", "folder": folder, "main": "notes.md", "type": "markdown", "title": "Notes"}
    (tmp_path / "out.md").write_bytes(OUTSIDE)
    (folder / "notes.md").unlink()
    (folder / "notes.md").symlink_to(tmp_path / "out.md")
    for path in ("/", "/notes.md"):
        assert bridge.serve_viewer(what, "GET", path, []) is None
    (folder / "notes.md").unlink()
    os.mkfifo(folder / "notes.md")
    for path in ("/", "/notes.md"):
        assert bridge.serve_viewer(what, "GET", path, []) is None


def test_a_main_file_whose_fstat_fails_is_missing(tmp_path, monkeypatch):
    # kills an OSError of the open descriptor's fstat escaping serve_viewer
    root = tmp_path / "artifacts"
    folder = _viewer(root, "notes", {"notes.md": "x"})
    what = {"kind": "viewer", "folder": folder, "main": "notes.md", "type": "markdown", "title": "Notes"}

    def broken(fd):
        raise OSError(5, "I/O error")

    monkeypatch.setattr(bridge.artifact_store.os, "fstat", broken)
    assert bridge.serve_viewer(what, "GET", "/", []) is None


# ── a swapped folder: the walk from the root, then the ident ────────────────
#
# The owner's `one` has the nested entry docs/notes.md, and OUTSIDE sits at
# the same relative paths under tmp_path/outside/one. Each row swaps a folder
# on the path (the nested `docs/` or the artifact folder <root>/one) for a
# symlink to that outside copy at one hop of the viewer's read, on the owner
# tier (no review), and reads what would go out: the page at `/`, the raw
# file, or a range of it. Hops: `resolve` (the pick, a check only), then
# `serve_viewer` off the loop (`_open_main` walks from the artifacts root
# with O_NOFOLLOW on each folder and on the file, and takes the file's
# (st_dev, st_ino)), then `_reply` on the loop (streams only a file with that
# ident). A swap is refused, never followed: the answer is the missing page
# (None) or a raise before the head, and no outside byte goes out.

SWAP_INSIDE = b"# Inside\n\n" + b"inside words " * 20 + b"\n"
RAW_PATH = "/docs/notes.md"


def _swap_world(tmp_path):
    root = tmp_path / "artifacts"
    folder = _viewer(root, "one", {"docs/notes.md": SWAP_INSIDE}, title="One", manifest={"entry": "docs/notes.md"})
    outside = tmp_path / "outside" / "one"
    (outside / "docs").mkdir(parents=True)
    (outside / "docs" / "notes.md").write_bytes(OUTSIDE * 20)
    (outside / artifact_store.MANIFEST).write_bytes((folder / artifact_store.MANIFEST).read_bytes())
    return SimpleNamespace(root=root, folder=folder, outside=outside, tmp=tmp_path)


def _swap(world, which):
    """`docs` (the nested entry's folder) or `slug` (the artifact folder)
    moved away and replaced by a symlink to its outside copy."""
    here = world.folder / "docs" if which == "docs" else world.folder
    there = world.outside / "docs" if which == "docs" else world.outside
    here.rename(world.tmp / f"kept-{which}")
    here.symlink_to(there, target_is_directory=True)


def _send(world, path, extra, *, before=None, after=None, at_open=None, monkeypatch=None):
    """("missing" | "refused" | "sent", the bytes that went out) of the
    owner's GET of `path` with the headers `extra`. `before`: a swap between
    `resolve` and `serve_viewer`; `after`: between `serve_viewer` and
    `_reply`; `at_open`: (which, leaf) a swap at the first `os.open` of
    `serve_viewer` (leaf False) or at the open of the file itself (leaf
    True)."""
    what = bridge.resolve("one", "mac", world.root, NoApps(), "owner", lambda name: True)
    assert what["kind"] == "viewer" and what["main"] == "docs/notes.md", what
    if before:
        _swap(world, before)
    if at_open:
        which, leaf = at_open
        real_open, fired = os.open, []

        def swap_then_open(name, *args, **kwargs):
            if not fired and (not leaf or os.path.basename(os.fspath(name)) == "notes.md"):
                fired.append(name)
                if leaf:
                    target = world.folder / "docs" / "notes.md"
                    target.rename(world.tmp / "kept-notes.md")
                    target.symlink_to(world.outside / "docs" / "notes.md")
                else:
                    _swap(world, which)
            return real_open(name, *args, **kwargs)

        monkeypatch.setattr(os, "open", swap_then_open)
    answer = bridge.serve_viewer(what, "GET", path, extra)
    if at_open:
        monkeypatch.setattr(os, "open", real_open)
        assert fired, "the swap never ran"
    if answer is None:
        return "missing", b""
    if after:
        _swap(world, after)
    writer = Writer()
    try:
        asyncio.run(proxy_apps.Proxy(lambda name: None, port=0)._reply(writer, answer))
    except OSError:
        return "refused", writer.data
    return "sent", writer.data


def _open_inside_world(tmp_path):
    root = tmp_path / "artifacts"
    _viewer(root, "one", {"docs/notes.md": "inside", "top.txt": "top"})
    os.mkfifo(root / "one" / "pipe.txt")
    (tmp_path / "secret.txt").write_bytes(OUTSIDE)
    (tmp_path / "away" / "b").mkdir(parents=True)
    (tmp_path / "away" / "b" / "secret.txt").write_bytes(OUTSIDE)
    (root / "a").symlink_to(tmp_path / "away", target_is_directory=True)
    return root


OPEN_INSIDE_ROWS = {
    "a nested file: its bytes": ("one", "docs/notes.md", b"inside"),
    "a top-level file: its bytes": ("one", "top.txt", b"top"),
    "a slug of two parts through a symlink: ValueError (kills dropping the one-part slug check)":
        ("a/b", "secret.txt", ValueError),
    "the slug ..: ValueError (kills dropping path_error on the slug)": ("..", "secret.txt", ValueError),
    "an empty slug: ValueError": ("", "secret.txt", ValueError),
    "a slug that is no string: ValueError": (None, "top.txt", ValueError),
    "a rel with ..: ValueError (kills dropping path_error on rel)": ("one", "../secret.txt", ValueError),
    "a rel that is absolute: ValueError": ("one", str(Path("/") / "etc" / "hosts"), ValueError),
    "a folder: OSError (kills dropping the regular-file check)": ("one", "docs", OSError),
    "a fifo: OSError, never blocking": ("one", "pipe.txt", OSError),
    "a file that is not there: OSError": ("one", "gone.txt", OSError),
    "a folder that is not there: OSError": ("one", "nope/notes.md", OSError),
    "a file where a folder should be: OSError": ("one", "top.txt/notes.md", OSError),
}


@pytest.mark.parametrize("slug, rel, expected", list(OPEN_INSIDE_ROWS.values()), ids=list(OPEN_INSIDE_ROWS))
def test_open_inside_walks_from_the_root(tmp_path, slug, rel, expected):
    root = _open_inside_world(tmp_path)
    before = len(os.listdir("/dev/fd"))
    if isinstance(expected, bytes):
        fd = artifact_store.open_inside(root, slug, rel)
        with os.fdopen(fd, "rb") as handle:
            assert handle.read() == expected
    else:
        with pytest.raises(expected):
            artifact_store.open_inside(root, slug, rel)
    assert len(os.listdir("/dev/fd")) == before, "kills leaking a folder's descriptor"


RANGE_10 = [("Range", "bytes=0-9")]
SWAP_ROWS = {
    # the controls: with no swap the inside bytes go out (the rows below are not empty passes)
    "no swap, page": ("/", [], {}, "sent", html.escape(SWAP_INSIDE.decode()).encode()),
    "no swap, raw": (RAW_PATH, [], {}, "sent", SWAP_INSIDE),
    "no swap, Range": (RAW_PATH, RANGE_10, {}, "sent", SWAP_INSIDE[:10]),
    # (a) docs/ swapped after serve_viewer (kills streaming with no ident compare)
    "(a) docs/ after serve_viewer, raw": (RAW_PATH, [], {"after": "docs"}, "refused", b""),
    "(a) docs/ after serve_viewer, Range": (RAW_PATH, RANGE_10, {"after": "docs"}, "refused", b""),
    # (b) <root>/<slug> swapped after serve_viewer (kills _raw_reply dropping the ident)
    "(b) the artifact folder after serve_viewer, raw": (RAW_PATH, [], {"after": "slug"}, "refused", b""),
    "(b) the artifact folder after serve_viewer, Range": (RAW_PATH, RANGE_10, {"after": "slug"}, "refused", b""),
    # (c) docs/ swapped inside _open_main, at its first open (kills `_inside` plus a path open)
    "(c) docs/ inside _open_main, page": ("/", [], {"at_open": ("docs", False)}, "missing", b""),
    # (d) <root>/<slug> swapped between resolve and serve_viewer (kills a walk that starts at the folder)
    "(d) the artifact folder before serve_viewer, page": ("/", [], {"before": "slug"}, "missing", b""),
    "(d) the artifact folder before serve_viewer, raw": (RAW_PATH, [], {"before": "slug"}, "missing", b""),
    # (e) docs/ already an outside symlink when serve_viewer runs (kills O_NOFOLLOW dropped from the folders)
    "(e) docs/ already a symlink, page": ("/", [], {"before": "docs"}, "missing", b""),
    "(e) docs/ already a symlink, raw": (RAW_PATH, [], {"before": "docs"}, "missing", b""),
    # (f) the file itself swapped at its own open (kills O_NOFOLLOW dropped from the file)
    "(f) the file at its open, page": ("/", [], {"at_open": ("docs", True)}, "missing", b""),
}


@pytest.mark.parametrize("path, extra, swaps, outcome, out", list(SWAP_ROWS.values()), ids=list(SWAP_ROWS))
def test_a_swapped_folder_never_streams_outside_bytes(tmp_path, monkeypatch, path, extra, swaps, outcome, out):
    world = _swap_world(tmp_path)
    got, sent = _send(world, path, extra, monkeypatch=monkeypatch, **swaps)
    assert b"OUTSIDE" not in sent
    assert got == outcome, sent[-200:]
    if outcome == "sent":
        assert out in sent and (path == "/" or sent.endswith(b"\r\n\r\n" + out))
    else:
        assert sent == out, "kills writing the head before the check"


@pytest.mark.parametrize("kind, main", [("markdown", "notes.md"), ("text", "log.txt"), ("video", "clip.mp4")])
def test_a_visitor_gets_only_the_reviewed_bytes(tmp_path, kind, main):
    # The bytes on disk differ from the reviewed ones: the page's text, the
    # raw file and a range all come from the reviewed bytes (kills reading
    # the file again for any of them).
    root = tmp_path / "artifacts"
    folder = _viewer(root, "one", {main: "ON-DISK-0123456789"})
    what = {"kind": "viewer", "folder": folder, "main": main, "type": kind, "title": "One"}

    def reviewed(path):
        return b"REVIEWED-abcdefghij"

    raw =bridge.serve_viewer(what, "GET", "/" + main, [], reviewed)
    assert raw.status == "200 OK" and raw.body == b"REVIEWED-abcdefghij" and raw.file is None
    part = bridge.serve_viewer(what, "GET", "/" + main, [("Range", "bytes=0-7")], reviewed)
    assert part.status == "206 Partial Content" and part.body == b"REVIEWED"
    assert dict(part.headers)["Content-Range"] == "bytes 0-7/19"
    if kind != "video":
        page = bridge.serve_viewer(what, "GET", "/", [], reviewed).body
        assert b"REVIEWED-abcdefghij" in page and b"ON-DISK" not in page
    assert bridge.serve_viewer(what, "GET", "/" + main, [], lambda path: None) is None


# ── escapes: only `/` and the quoted main file ──────────────────────────────

ESCAPES = ["/../x", "/%2e%2e/x", "/..%2fx", "/%2Fetc%2Fhosts", "//etc/hosts", "/a%5cb", "/%00",
           "/NOTES.md", "/notes.md/", "/notes.md.", "/notes.md%20", "/notes", "/notes.mdx", "/./notes.md",
           "/notes%2Emd", "/artifact.json", "/.git/config", "/%ff"]


@pytest.mark.parametrize("path", ESCAPES)
def test_every_other_path_is_ech0s_404(mac, path):
    r = browse(mac.port, mac.host("notes"), path)
    assert r.status == 404
    assert r.body == layered(bridge.page("missing", "notes", None, "en").body, mac.host("notes"))
    assert OUTSIDE not in r.raw and b"localhost" not in r.body.split(b"<script")[0]


# ── Range ───────────────────────────────────────────────────────────────────

RANGE_ROWS = {
    "0-99": (["bytes=0-99"], "206 Partial Content", (0, 100), "bytes 0-99/1000"),
    "100-": (["bytes=100-"], "206 Partial Content", (100, 900), "bytes 100-999/1000"),
    "-50": (["bytes=-50"], "206 Partial Content", (950, 50), "bytes 950-999/1000"),
    "a suffix over the size": (["bytes=-5000"], "206 Partial Content", (0, 1000), "bytes 0-999/1000"),
    "an end clamp": (["bytes=990-5000"], "206 Partial Content", (990, 10), "bytes 990-999/1000"),
    "the last byte": (["bytes=999-999"], "206 Partial Content", (999, 1), "bytes 999-999/1000"),
    "a start at the end: 416": (["bytes=1000-"], "416 Range Not Satisfiable", None, "bytes */1000"),
    "a start past the end: 416": (["bytes=4000-5000"], "416 Range Not Satisfiable", None, "bytes */1000"),
    "an empty suffix: 416": (["bytes=-0"], "416 Range Not Satisfiable", None, "bytes */1000"),
    "multi: full": (["bytes=0-1,5-9"], "200 OK", None, None),
    "items=: full": (["items=0-9"], "200 OK", None, None),
    "5-1: full": (["bytes=5-1"], "200 OK", None, None),
    "two headers: full": (["bytes=0-9", "bytes=0-9"], "200 OK", None, None),
    "a non-ASCII digit: full": (["bytes=²-9"], "200 OK", None, None),
    "no number: full": (["bytes=-"], "200 OK", None, None),
    "a huge number: full, no crash": (["bytes=" + "9" * 5000 + "-"], "200 OK", None, None),
    "spaces: full": (["bytes = 0-9"], "200 OK", None, None),
    "no Range: full": ([], "200 OK", None, None),
}


@pytest.mark.parametrize("values, status, span, content_range", list(RANGE_ROWS.values()), ids=list(RANGE_ROWS))
def test_byte_range(values, status, span, content_range):
    headers = [("Range", v) for v in values]
    assert bridge.byte_range(headers, 1000) == (status, span)
    folder_reply = bridge._raw_reply("video/mp4", True, 1000, "GET", headers, data=CLIP)
    assert folder_reply.status == status
    got = dict(folder_reply.headers)
    assert got.get("Content-Range") == content_range
    if status == "200 OK":
        assert folder_reply.body == CLIP
    elif span is None:
        assert folder_reply.body == b"" and got["Content-Length"] == "0"
    else:
        assert folder_reply.body == CLIP[span[0]:span[0] + span[1]] and got["Content-Length"] == str(span[1])


def test_an_empty_file_is_416_for_any_range():
    assert bridge.byte_range([("Range", "bytes=0-")], 0) == ("416 Range Not Satisfiable", None)
    assert bridge.byte_range([("Range", "bytes=-1")], 0) == ("416 Range Not Satisfiable", None)


@pytest.mark.parametrize("value, status, data", [
    ("bytes=0-99", 206, CLIP[:100]),
    ("bytes=100-", 206, CLIP[100:]),
    ("bytes=-50", 206, CLIP[-50:]),
    ("bytes=1000-", 416, b""),
    ("bytes=0-1,5-9", 200, CLIP),
])
def test_range_through_the_bridge(mac, value, status, data):
    r = ask(mac.port, mac.host("clip"), "/clip.mp4", extra=f"Range: {value}\r\n")
    assert r.status == status and r.body == data
    r = ask(mac.port, mac.host("clip"), "/clip.mp4", method="HEAD", extra=f"Range: {value}\r\n")
    assert r.status == status and r.body == b""


# ── _reply streams the span, and never a swapped file ───────────────────────


class Writer:
    def __init__(self):
        self.data = b""

    def write(self, data):
        self.data += data

    async def drain(self):
        return None


def _stream(proxy, reply):
    writer = Writer()
    asyncio.run(proxy._reply(writer, reply))
    return writer.data


def test_reply_streams_exactly_its_span(tmp_path):
    path = tmp_path / "clip.mp4"
    path.write_bytes(CLIP)
    proxy = proxy_apps.Proxy(lambda name: None, port=0)
    out = _stream(proxy, bridge.Reply("206 Partial Content", [("Content-Length", "10")], b"", path, (990, 10)))
    assert out.endswith(b"\r\n\r\n" + CLIP[990:])
    out = _stream(proxy, bridge.Reply("206 Partial Content", [("Content-Length", "3")], b"", path, (5, 3)))
    assert out.endswith(b"\r\n\r\n" + CLIP[5:8]), "kills reading past the span"


@pytest.mark.parametrize("swap", ["a symlink", "a fifo"])
def test_reply_refuses_a_file_swapped_after_the_check(tmp_path, swap):
    path = tmp_path / "clip.mp4"
    (tmp_path / "outside").write_bytes(OUTSIDE)
    if swap == "a symlink":
        path.symlink_to(tmp_path / "outside")
    else:
        os.mkfifo(path)
    proxy = proxy_apps.Proxy(lambda name: None, port=0)
    writer = Writer()
    with pytest.raises(OSError):
        asyncio.run(proxy._reply(writer, bridge.Reply("200 OK", [("Content-Length", "10")], b"", path, (0, 10))))
    assert writer.data == b"", "kills writing the head before the open"


# ── privacy: the web visitor, the owner and the LAN ─────────────────────────


def _web_viewers(env):
    _viewer(env.root, "demo-notes", {"notes.md": "# Notes\n\nhello\n"}, title="Notes")
    _viewer(env.root, "demo-clip", {"clip.mp4": CLIP}, title="Clip")
    _viewer(env.root, "demo-photo", {"photo.png": PNG}, title="Photo")


PRIVATE_PATHS = [("demo-notes", "/", ""), ("demo-notes", "/notes.md", ""), ("demo-clip", "/clip.mp4", "Range: bytes=0-99\r\n"),
                 ("demo-photo", "/", ""), ("demo-photo", "/photo.png", "")]


def _unknown(env, label, path, extra):
    """The same request once the folder is gone: an unknown label's 404."""
    artifact_store.trash(env.root, label)
    return ask(env.port, flat_host(label), path, extra=CF + extra)


@pytest.mark.parametrize("label, path, extra", PRIVATE_PATHS)
def test_a_private_viewer_is_an_unknown_labels_404_to_a_web_visitor(web, label, path, extra):  # noqa: F811
    _web_viewers(web)
    private = ask(web.port, flat_host(label), path, extra=CF + extra)
    assert private.status == 404
    assert private.raw == _unknown(web, label, path, extra).raw


@pytest.mark.parametrize("label, path, extra", PRIVATE_PATHS)
def test_a_viewer_turned_private_is_an_unknown_labels_404(web, label, path, extra):  # noqa: F811
    _web_viewers(web)
    web.publish(label)
    assert ask(web.port, flat_host(label), path, extra=CF + extra).status in (200, 206)
    main = next(p for p in (web.root / label).iterdir() if p.suffix in (".md", ".mp4", ".png"))
    with open(main, "ab") as handle:
        handle.write(AWS.encode())
    turned = ask(web.port, flat_host(label), path, extra=CF + extra)
    assert turned.status == 404 and b"AKIA" not in turned.raw
    assert turned.raw == _unknown(web, label, path, extra).raw


def test_a_public_viewer_gives_a_visitor_the_reviewed_bytes(web):  # noqa: F811
    _web_viewers(web)
    web.publish("demo-clip")
    web.publish("demo-notes")
    r = ask(web.port, flat_host("demo-clip"), "/clip.mp4", extra=CF + "Range: bytes=0-99\r\n")
    assert r.status == 206 and r.body == CLIP[:100] and _one(r, "content-range") == "bytes 0-99/1000"
    r = ask(web.port, flat_host("demo-notes"), "/", extra=CF)
    assert r.status == 200 and b"<pre id=\"ech0-source\"># Notes\n\nhello\n</pre>" in r.body


@pytest.mark.parametrize("path, extra", [("/", ""), ("/notes.md", ""), ("/notes.md", "Range: bytes=0-3\r\n")])
def test_a_file_edited_after_the_review_never_reaches_a_visitor(web, monkeypatch, path, extra):  # noqa: F811
    # The review passes, then the file changes before the read: the bytes
    # sent are the reviewed ones or nothing (kills reading the file again
    # for the page, the raw file or the slice).
    from artifacts_tests.features.address import test_address as address  # its `web` sets address.control

    _web_viewers(web)
    web.publish("demo-notes")
    real = address.control.VISIBILITY.check
    edits = []

    def check_then_edit(name, folder, ids):
        passed = real(name, folder, ids)
        if passed and not edits:
            edits.append(1)
            with open(folder / "notes.md", "a") as handle:
                handle.write(AWS)
        return passed

    monkeypatch.setattr(address.control.VISIBILITY, "check", check_then_edit)
    r = ask(web.port, flat_host("demo-notes"), path, extra=CF + extra)
    assert edits == [1] and r.status == 404 and b"AKIA" not in r.raw


def test_the_web_owner_gets_a_private_viewer(web):  # noqa: F811
    _web_viewers(web)
    cookie = web.owner_cookie("demo-notes")
    r = ask(web.port, flat_host("demo-notes"), "/", extra=CF + f"Cookie: {cookie}\r\n")
    assert r.status == 200 and b'id="ech0-source"' in r.body
    cookie = web.owner_cookie("demo-clip")
    r = ask(web.port, flat_host("demo-clip"), "/clip.mp4", extra=CF + f"Cookie: {cookie}\r\nRange: bytes=-50\r\n")
    assert r.status == 206 and r.body == CLIP[-50:]


def test_a_lan_visitor_is_served(tmp_path):
    root = tmp_path / "artifacts"
    _viewer(root, "notes", {"notes.md": "hello"})
    g, p = _make(tmp_path, root, lan=True)
    port = p.start()
    p._peer = lambda writer: "192.168.1.20"
    try:
        r = ask(port, f"notes.{LAN}:{port}", "/notes.md")
        assert r.status == 200 and r.body == b"hello"
    finally:
        p.stop()
        g.stop_all()


# ── /p/: only a public viewer redirects ─────────────────────────────────────


# ── the proxy's viewer branch reads off the loop ────────────────────────────


def test_serve_viewer_runs_off_the_loop(tmp_path, monkeypatch):
    # kills calling serve_viewer on the event loop: it reads the disk
    root = tmp_path / "artifacts"
    _viewer(root, "notes", {"notes.md": "hello"})
    g, p = _make(tmp_path, root)
    threads = []
    real = bridge.serve_viewer

    def spy(*args):
        import threading
        threads.append(threading.current_thread().name)
        return real(*args)

    monkeypatch.setattr(bridge, "serve_viewer", spy)
    port = p.start()
    try:
        assert ask(port, f"notes.localhost:{port}", "/").status == 200
    finally:
        p.stop()
        g.stop_all()
    assert threads and all(name.startswith("ech0-review") for name in threads)


def test_the_viewer_page_carries_the_layer_for_a_document(mac):
    plain = ask(mac.port, mac.host("photo"), "/")
    r = browse(mac.port, mac.host("photo"), "/")
    assert r.status == 200 and r.body == layered(plain.body, mac.host("photo"))
