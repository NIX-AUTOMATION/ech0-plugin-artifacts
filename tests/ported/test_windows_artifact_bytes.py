"""An artifact's files on Windows keep their bytes: what is served, copied, read for a review or written by the store
is, byte for byte, what it is on this Mac.

There is no Windows here. `tests/windows_os.py` stands in for Windows' `os` (it notes each raw read or write on a
descriptor Windows would have opened in text mode, where a line end is changed, a Ctrl-Z ends the file and a write
adds a CR), and `tests/windows_text.py` for the text layer of a file object there (the old code page when no encoding
is given, CR LF for each line end written). Every file here holds the bytes that go wrong on Windows when a file is
not opened binary: 0x0D 0x0A, 0x1A and 0x00.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path

import pytest

from backend.adapters import proxy as proxy_apps
from backend.adapters.git import store as artifact_store
from artifacts_tests.features.address.test_address import _make, ask
from backend.features.address import handler as address
from backend.adapters.git import folders
from backend.adapters.files import loose_files
from .windows_os import windows_os
from .windows_text import windows_text

# A PNG's first bytes are the very ones text mode damages: CR LF, then Ctrl-Z, then LF, then zeros.
PAYLOAD = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\r\n\x1a\x00after the Ctrl-Z\n\r\n\x00"
TEXT = "línea uno\r\nlínea dos\n\x1a después\x00 fin → 🎉\n"
TITLE = "Café de José → 🎉"


class Writer:
    def __init__(self):
        self.data = b""

    def write(self, data):
        self.data += data

    async def drain(self):
        return None


def _stream(reply) -> bytes:
    writer = Writer()
    asyncio.run(proxy_apps.Proxy(lambda name: None, port=0)._reply(writer, reply))
    return writer.data.split(b"\r\n\r\n", 1)[1]


def _files(folder: Path) -> dict[str, bytes]:
    """Every file of an artifact folder outside its history: {path: bytes}."""
    out = {}
    for top, dirs, names in os.walk(folder):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in names:
            path = Path(top, name)
            out[path.relative_to(folder).as_posix()] = path.read_bytes()
    return out


class Windows:
    def __init__(self, monkeypatch):
        self.os = windows_os(monkeypatch)
        self.text = windows_text(monkeypatch)

    def clean(self) -> None:
        """Nothing went through a text-mode descriptor, and no file was opened as text in the old code page or with
        Windows' line ends."""
        assert self.os.raw_text == []
        assert self.text == []


@pytest.fixture
def windows(monkeypatch):
    return Windows(monkeypatch)


def test_a_new_artifact_on_windows_holds_the_bytes_it_holds_on_this_mac(tmp_path, monkeypatch):
    here = tmp_path / "here"
    artifact_store.create(here, "cafe", TITLE)
    expected = _files(here / "cafe")
    assert TITLE.encode("utf-8") in expected["artifact.json"] and b"\r\n" not in expected["artifact.json"]
    windows = Windows(monkeypatch)
    there = tmp_path / "there"
    artifact_store.create(there, "cafe", TITLE)
    assert _files(there / "cafe") == expected
    assert folders.read_manifest(there / "cafe") == (
        {"name": "cafe", "title": TITLE, "graphite": {"use": True, "version": "latest"}}, None)
    manifest, committed = artifact_store.committed_files(there, "cafe", 100, 1 << 20)
    assert manifest["title"] == TITLE
    assert committed == {path: data for path, data in expected.items() if path != "artifact.json"}
    windows.clean()


def test_a_manifest_from_another_computer_reads_the_same_on_windows(tmp_path, windows):
    folder = tmp_path / "cafe"
    folder.mkdir()
    (folder / "artifact.json").write_bytes(artifact_store.manifest_text({"name": "cafe", "title": TITLE}).encode("utf-8"))
    # «Á» in UTF-8 holds the byte 0x81, which the old code page has no letter for: read that way, the file is refused.
    (folder / "package.json").write_bytes(json.dumps({"name": "cafe", "author": "Ángel", "main": "server.js"},
                                                     ensure_ascii=False).encode("utf-8"))
    assert folders.read_manifest(folder) == ({"name": "cafe", "title": TITLE}, None)
    assert [a["title"] for a in folders.list_folders(tmp_path)] == [TITLE]
    assert folders.deduce_runtime(folder, None)["start"] == ["node", "server.js"]
    windows.clean()


def test_the_manifests_the_store_writes_on_windows_are_utf8_with_no_cr(tmp_path, windows):
    manifest = {"name": "puntero", "title": TITLE}
    artifact_store.create_bare(tmp_path, "puntero", manifest, "A pointer")
    assert (tmp_path / "puntero" / "artifact.json").read_bytes() == artifact_store.manifest_text(manifest).encode("utf-8")
    plain = tmp_path / "suelto"
    plain.mkdir()
    (plain / "a.png").write_bytes(PAYLOAD)
    artifact_store.import_folder(plain, {"name": "suelto", "title": TITLE}, "Import")
    assert (plain / "artifact.json").read_bytes() == artifact_store.manifest_text(
        {"name": "suelto", "title": TITLE}).encode("utf-8")
    assert artifact_store.committed_files(tmp_path, "suelto", 100, 1 << 20)[1] == {"a.png": PAYLOAD}
    windows.clean()


def test_a_file_the_store_writes_on_windows_is_the_text_as_utf8(tmp_path, windows):
    artifact_store.create(tmp_path, "notas", "Notas")
    artifact_store.write(tmp_path, "notas", [{"path": "docs/notas.md", "content": TEXT}], "Add the notes")
    assert (tmp_path / "notas" / "docs" / "notas.md").read_bytes() == TEXT.encode("utf-8")
    assert artifact_store.committed_files(tmp_path, "notas", 100, 1 << 20)[1]["docs/notas.md"] == TEXT.encode("utf-8")
    windows.clean()


def test_a_store_packages_files_are_copied_whole_on_windows(tmp_path, windows):
    source = tmp_path / "package"
    (source / "media").mkdir(parents=True)
    (source / "media" / "a.png").write_bytes(PAYLOAD)
    (source / "index.html").write_bytes(TEXT.encode("utf-8"))
    manifest = {"name": "paquete", "title": TITLE}
    artifact_store.import_package(tmp_path / "artifacts", "paquete", source, manifest, "nix", "Install")
    assert _files(tmp_path / "artifacts" / "paquete") == {
        "media/a.png": PAYLOAD, "index.html": TEXT.encode("utf-8"),
        "artifact.json": artifact_store.manifest_text(manifest).encode("utf-8")}
    windows.clean()


@pytest.mark.parametrize("name,kind,data", [("foto.png", "image", PAYLOAD), ("doc.pdf", "pdf", b"%PDF-1.4\r\n" + PAYLOAD),
                                            ("notas.md", "markdown", TEXT.encode("utf-8"))],
                         ids=["image", "pdf", "markdown"])
def test_the_viewer_sends_a_folder_artifacts_file_whole_on_windows(tmp_path, windows, name, kind, data):
    artifact_store.create(tmp_path, "visor", "Visor")
    folder = tmp_path / "visor"
    (folder / "index.html").unlink()
    (folder / name).write_bytes(data)
    assert folders.viewer_file(tmp_path, "visor") == (name, kind)
    what = {"kind": "viewer", "folder": str(folder), "main": name, "type": kind, "title": "Visor"}
    raw = address.serve_viewer(what, "GET", f"/{name}", [])
    assert raw is not None and raw.file == folder / name
    assert _stream(raw) == data
    part = address.serve_viewer(what, "GET", f"/{name}", [("Range", "bytes=4-12")])
    assert _stream(part) == data[4:13]
    page = address.serve_viewer(what, "GET", "/", [])
    assert page is not None
    if kind == "markdown":
        assert "línea uno" in page.body.decode("utf-8") and "🎉" in page.body.decode("utf-8")
    windows.clean()


def test_a_static_artifacts_file_is_sent_whole_on_windows(tmp_path, windows):
    artifact_store.create(tmp_path, "sitio", "Sitio")
    folder = tmp_path / "sitio"
    (folder / "img").mkdir()
    (folder / "img" / "x.png").write_bytes(PAYLOAD)
    (folder / "fuente.woff2").write_bytes(b"wOF2" + PAYLOAD)
    for path, data in (("/img/x.png", PAYLOAD), ("/fuente.woff2", b"wOF2" + PAYLOAD)):
        reply = address.serve_static(folder, "index.html", "GET", path)
        assert reply.status == "200 OK"
        assert (reply.body or _stream(reply)) == data
    page = address.serve_static(folder, "index.html", "GET", "/")
    assert (page.body or _stream(page)) == (folder / "index.html").read_bytes()
    # A page that gets ECH0's layer is read whole first (proxy._with_layer): its own bytes go out first, untouched.
    html = b"<!doctype html><html><body>l\xc3\xadnea\r\nfin\x1a\x00 despu\xc3\xa9s</body></html>\r\n"
    (folder / "pagina.html").write_bytes(html)
    layered = address.serve_static(folder, "index.html", "GET", "/pagina.html")
    writer = Writer()
    asyncio.run(proxy_apps.Proxy(lambda name: None, port=0)._reply(writer, layered, "/_ech0/layer.js", "sitio",
                                                                      document=True))
    sent = writer.data.split(b"\r\n\r\n", 1)[1]
    assert sent.startswith(html) and len(sent) > len(html)
    windows.clean()


def test_a_loose_file_is_read_whole_on_windows(tmp_path, windows, monkeypatch):
    # loose_files asks at import whether the system can walk by descriptor; Windows cannot (os.supports_dir_fd is
    # empty there), and this Mac answered for itself.
    monkeypatch.setattr(loose_files, "_WALK", False)
    (tmp_path / "foto.png").write_bytes(PAYLOAD)
    assert loose_files.read(tmp_path, tmp_path / "foto.png") == PAYLOAD
    windows.clean()


# ── the store's side: what comes down, what goes up, what ECH0 carries ───────


class _Answer:
    """A download's answer, as urllib gives it."""

    def __init__(self, data: bytes):
        self.status, self._left = 200, data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, n: int) -> bytes:
        out, self._left = self._left[:n], self._left[n:]
        return out


# ── the panel's own texts ────────────────────────────────────────────────────


# ── the owner's own steps on his Windows, run here on the stand-ins ─────────────────────────────────────────────────


def test_an_artifact_made_by_hand_shows_its_pdf_and_a_hard_link_is_refused_on_windows(tmp_path, windows):
    pdf = b"%PDF-1.4\r\n" + PAYLOAD + b"%%EOF\r\n"
    folder = tmp_path / "prueba-pdf"
    folder.mkdir()
    (folder / "documento.pdf").write_bytes(pdf)
    (folder / "artifact.json").write_bytes(b'{"name": "prueba-pdf", "title": "Prueba PDF"}')
    assert folders.is_folder(tmp_path, "prueba-pdf")
    assert [(a["name"], a["title"]) for a in folders.list_folders(tmp_path)] == [("prueba-pdf", "Prueba PDF")]
    assert folders.viewer_file(tmp_path, "prueba-pdf") == ("documento.pdf", "pdf")
    what = {"kind": "viewer", "folder": str(folder), "main": "documento.pdf", "type": "pdf", "title": "Prueba PDF"}
    assert address.serve_viewer(what, "GET", "/", []).status == "302 Found"
    assert _stream(address.serve_viewer(what, "GET", "/documento.pdf", [])) == pdf
    os.link(folder / "documento.pdf", folder / "otro.pdf")
    assert address.serve_viewer(what, "GET", "/documento.pdf", []) is None
    os.unlink(folder / "otro.pdf")
    assert _stream(address.serve_viewer(what, "GET", "/documento.pdf", [])) == pdf
    windows.clean()


def test_the_real_bridge_answers_a_viewer_and_a_static_artifact_whole_on_windows(tmp_path, windows):
    """The same over a socket: the bridge that serves artifacts (adapters/proxy.py), started for real on a
    loopback port the system picks, asked as a browser on this computer asks it."""
    root = tmp_path / "artifacts"
    for slug, name, data in (("foto", "foto.png", PAYLOAD), ("papel", "papel.pdf", b"%PDF-1.4\r\n" + PAYLOAD),
                             ("notas", "notas.md", TEXT.encode("utf-8"))):
        artifact_store.create(root, slug, TITLE)
        (root / slug / "index.html").unlink()
        (root / slug / name).write_bytes(data)
    artifact_store.create(root, "sitio", TITLE)
    (root / "sitio" / "fuente.woff2").write_bytes(b"wOF2" + PAYLOAD)
    manager, bridge = _make(tmp_path, root)
    port = bridge.start()
    try:
        def host(label):
            return f"{label}.localhost:{port}"

        for slug, name, data in (("foto", "foto.png", PAYLOAD), ("papel", "papel.pdf", b"%PDF-1.4\r\n" + PAYLOAD),
                                 ("notas", "notas.md", TEXT.encode("utf-8"))):
            answer = ask(port, host(slug), f"/{name}")
            assert (answer.status, answer.body) == (200, data), slug
            assert answer.headers["content-length"] == [str(len(data))]
            part = ask(port, host(slug), f"/{name}", extra="Range: bytes=4-12\r\n")
            assert (part.status, part.body) == (206, data[4:13]), slug
        page = ask(port, host("notas"), "/")
        assert page.status == 200 and "línea uno" in page.body.decode("utf-8")
        assert TITLE in page.body.decode("utf-8")
        assert ask(port, host("papel"), "/").status == 302
        font = ask(port, host("sitio"), "/fuente.woff2")
        assert (font.status, font.body) == (200, b"wOF2" + PAYLOAD)
        index = ask(port, host("sitio"), "/")
        assert (index.status, index.body) == (200, (root / "sitio" / "index.html").read_bytes())
    finally:
        bridge.stop()
        manager.stop_all()
    windows.clean()


# ── a name's second spelling ─────────────────────────────────────────────────


def test_a_second_spelling_of_a_hidden_name_is_not_served_on_windows(tmp_path, windows, monkeypatch):
    """A Windows disk answers to more spellings of a name than the one it lists: `.git` is also `GIT~1` (its short
    name), and a name answers with a dot or a space after it. A path with a part that starts with a dot never reaches
    the disk; a second spelling of one must not either. Windows' `os.path.realpath` gives each name as the disk holds
    it (the long name, no dot or space at its end, its own capitals): stood in for here, with the short name as a
    folder of its own that holds the same file."""
    artifact_store.create(tmp_path, "sitio", "Sitio")
    folder = tmp_path / "sitio"
    (folder / "img").mkdir()
    (folder / "img" / "x.png").write_bytes(PAYLOAD)
    (folder / ".env").write_bytes(b"SECRET=1\r\n")
    (folder / "ENV~1").write_bytes(b"SECRET=1\r\n")
    (folder / "GIT~1").mkdir()
    (folder / "GIT~1" / "HEAD").write_bytes((folder / ".git" / "HEAD").read_bytes())
    (folder / "notas.md.").write_bytes(b"notes")
    real = os.path.realpath
    as_the_disk_holds_it = {"GIT~1": ".git", "ENV~1": ".env", "notas.md.": "notas.md", "IMG": "img"}

    def windows_realpath(path, **kwargs):
        parts = real(path, **kwargs).split(os.sep)
        return os.sep.join(as_the_disk_holds_it.get(part, part) for part in parts)

    monkeypatch.setattr(os.path, "realpath", windows_realpath)
    for path in ("/GIT~1/HEAD", "/ENV~1", "/notas.md."):
        assert address.serve_static(folder, "index.html", "GET", path).status == "404 Not Found", path
        with pytest.raises(ValueError):
            folders.inside_is_file(folder, path[1:])
    # The same name in other capitals is the same file there, as on a Mac: still served.
    for path in ("/img/x.png", "/IMG/x.png"):
        reply = address.serve_static(folder, "index.html", "GET", path)
        assert reply.status == "200 OK" and _stream(reply) == PAYLOAD, path
    windows.clean()


def test_a_second_spelling_is_served_as_before_off_windows(tmp_path):
    """The other systems have no second spelling: a file really called `GIT~1` is a file like any other."""
    artifact_store.create(tmp_path, "sitio", "Sitio")
    (tmp_path / "sitio" / "GIT~1").write_bytes(b"a file of its own")
    reply = address.serve_static(tmp_path / "sitio", "index.html", "GET", "/GIT~1")
    assert reply.status == "200 OK" and _stream(reply) == b"a file of its own"


# ── a process's own log ──────────────────────────────────────────────────────

