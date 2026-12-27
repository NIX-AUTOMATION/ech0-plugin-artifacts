"""The bytes of the pages the artifacts slice renders, pinned as sha256 goldens.

The pages used to be Python literals (bridge's viewer and status pages, the new
folder artifact's `index.html`, the old welcome file) and are now files read at
import time. The other tests check substrings or compare the output with
itself, so a stray space, a lost final newline or a `{{` turned into `{` would
pass them. These hashes were captured on the commit before the extraction, with
fixed inputs that include the characters templating trips on: `{x}`, `{0}`,
`%s`, `<script>`, `ñ` and `—`.

They change only on purpose: a new page text is a visible change. The hashes are 0.35.0's
(tests/golden/artifacts_html.json at f34e5974), copied into the plugin as tests/golden/artifacts_html_0350.json.
"""

import hashlib
import json
from pathlib import Path

import pytest

from backend.adapters.files import template as artifact_template
from backend.adapters.files import loose_files as artifacts
from backend.features.address import handler as bridge

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "artifacts_html_0350.json"
EXPECTED = json.loads(GOLDEN.read_text(encoding="utf-8"))
TRAPS = ["plain", "{x}", "{0}", "%s %d", "<script>alert(1)</script>", 'q"uo\'te & amp', "ñandú — año", "{{x}}"]
LABELS = [None, "demo", "{x}", "<b>ñ</b>"]


def sha(data: bytes | str) -> str:
    return hashlib.sha256(data.encode("utf-8") if isinstance(data, str) else data).hexdigest()


def status_pages() -> dict[str, str]:
    """bridge.page for every kind, language, label and owner link, as status + headers + body."""
    out = {}
    for kind in ("offline", "starting", "missing", "reserved"):
        for lang in ("es", "en", "fr"):
            for label in LABELS:
                for title in (None, "{x}", "T<i>ñ"):
                    for owner in (None, "https://h.example/ech0/handoff?a=1&b={x}"):
                        reply = bridge.page(kind, label, title, lang, owner)
                        out[f"{kind}|{lang}|{label}|{title}|{owner}"] = sha(
                            reply.status.encode() + repr(reply.headers).encode() + reply.body)
    return out


def viewer_pages(tmp_path: Path) -> dict[str, str]:
    """bridge.serve_viewer for each kind of main file, in both languages, GET and HEAD."""
    out = {}
    rows = [
        ("md", "notes.md", "markdown", "# Hi {x} <b> %s\n\nñ — año\n".encode()),
        ("txt", "a.txt", "text", "line {0}\n<script>x</script> & ñ\n".encode()),
        ("img", "pic.png", "image", b"\x89PNG\r\n\x1a\n"),
        ("vid", "clip.mp4", "video", b"\x00\x00\x00\x18ftypmp42"),
        ("big", "big.txt", "text", b"x" * (bridge.VIEW_TEXT_MAX + 1)),
        ("empty", "empty.md", "markdown", b""),
    ]
    for slug, main, kind, data in rows:
        folder = tmp_path / slug
        folder.mkdir()
        (folder / main).write_bytes(data)
        for title in ("Notes", "{x} & <i>ñ"):
            what = {"kind": "viewer", "folder": str(folder), "main": main, "type": kind, "title": title}
            for lang in ("es-PR", "en", "de"):
                for method in ("GET", "HEAD"):
                    reply = bridge.serve_viewer(what, method, "/", [("Accept-Language", lang)])
                    out[f"{slug}|{title}|{lang}|{method}"] = sha(
                        reply.status.encode() + repr(reply.headers).encode() + reply.body)
    return out


def folder_templates() -> dict[str, str]:
    """artifact_template.render for every title, as the files it returns."""
    out = {}
    for title in TRAPS + ["", "Café {x}"]:
        files = artifact_template.render(title)
        out[title] = sha(repr(sorted(files.items())))
    return out


def welcome_files(tmp_path: Path) -> dict[str, str]:
    """artifacts._bienvenida for folders whose names carry the same traps."""
    out = {}
    for name in ["canvas", "{b}", "%s", "ñandú", "a b {x}", "<i>"]:
        out[name] = sha(artifacts._bienvenida(tmp_path / name).replace(str(tmp_path), "<TMP>"))
    return out


def test_template_and_page_texts_are_unchanged():
    raw = {
        "viewer_page": sha(bridge._VIEWER_PAGE),
        "status_page": sha(bridge._PAGE),
        "folder_index": sha(artifact_template._INDEX),
        "viewer_script": sha(bridge.VIEWER_SCRIPT),
        "viewer_csp": sha(bridge.VIEWER_CSP),
        "files": sha(repr(artifact_template.FILES)),
    }
    assert raw == EXPECTED["raw"]


def test_status_pages_are_byte_identical():
    assert status_pages() == EXPECTED["status"]


def test_viewer_pages_are_byte_identical(tmp_path):
    assert viewer_pages(tmp_path) == EXPECTED["viewer"]


def test_new_folder_artifact_index_is_byte_identical():
    assert folder_templates() == EXPECTED["template"]


def test_old_welcome_file_is_still_recognised_byte_for_byte(tmp_path):
    assert welcome_files(tmp_path) == EXPECTED["welcome"]


def test_a_welcome_file_nobody_touched_is_still_deleted(tmp_path):
    """The reason the welcome text is frozen: asegurar deletes a file equal to it, and keeps any other."""
    canvas = tmp_path / "{x} ñ"
    canvas.mkdir()
    old = canvas / artifacts.BIENVENIDA
    old.write_text(artifacts._bienvenida(canvas))
    artifacts.asegurar(canvas)
    assert not old.exists()
    old.write_text(artifacts._bienvenida(canvas) + " ")
    artifacts.asegurar(canvas)
    assert old.exists()


@pytest.mark.parametrize(("name", "end"), [("_VIEWER_PAGE", "</html>\n"), ("_PAGE", "</p>{owner}\n")])
def test_the_pages_end_with_one_newline(name, end):
    # The status page is the body only: the page's frame draws the document around it.
    text = getattr(bridge, name)
    assert text.endswith(end) and not text.endswith("\n\n")

