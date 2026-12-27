"""open_inside where the system has no `dir_fd` walk (Windows): the file is opened by its real path, which must stay
inside the artifact folder with no link on the way. Windows is simulated: `portable.windows` patched and `os.open`
refusing `dir_fd` and a folder, as it does there."""

from __future__ import annotations

import errno
import os

import pytest

from ech0_plugin.platform import portable
from backend.adapters.git import folders


@pytest.fixture
def no_walk(monkeypatch):
    real_open = os.open

    def windows_open(path, flags, mode=0o777, *, dir_fd=None):
        if dir_fd is not None:
            raise NotImplementedError("dir_fd unavailable on this platform")
        if os.path.isdir(path):
            raise PermissionError(13, "Permission denied", str(path))
        return real_open(path, flags, mode)

    monkeypatch.setattr(portable, "windows", lambda: True)
    monkeypatch.setattr(folders.os, "open", windows_open)


def _artifact(root):
    (root / "doc" / "media").mkdir(parents=True)
    (root / "doc" / "notes.md").write_bytes(b"# hi\r\n")
    (root / "doc" / "media" / "a.png").write_bytes(b"\x89PNG\r\n\x1a\n")


def _read(fd):
    with os.fdopen(fd, "rb") as handle:
        return handle.read()


def test_a_file_of_a_folder_artifact_opens_without_a_dir_fd_walk(tmp_path, no_walk):
    _artifact(tmp_path)
    assert _read(folders.open_inside(tmp_path, "doc", "notes.md")) == b"# hi\r\n"
    assert _read(folders.open_inside(tmp_path, "doc", "media/a.png")) == b"\x89PNG\r\n\x1a\n"


def test_a_link_at_any_step_is_refused_without_a_dir_fd_walk(tmp_path, no_walk):
    _artifact(tmp_path)
    outside = tmp_path.parent / (tmp_path.name + "-outside")
    outside.mkdir()
    (outside / "secret.md").write_bytes(b"secret")
    os.symlink(outside / "secret.md", tmp_path / "doc" / "link.md")
    os.symlink(outside, tmp_path / "doc" / "out")
    os.symlink(tmp_path / "doc" / "media", tmp_path / "doc" / "inner")
    os.symlink(outside, tmp_path / "linked")
    for slug, rel in (("doc", "link.md"), ("doc", "out/secret.md"), ("doc", "inner/a.png"), ("linked", "secret.md")):
        with pytest.raises(OSError):
            folders.open_inside(tmp_path, slug, rel)


def test_a_folder_or_a_missing_file_is_refused_without_a_dir_fd_walk(tmp_path, no_walk):
    _artifact(tmp_path)
    for rel in ("media", "nothing.md"):
        with pytest.raises(OSError):
            folders.open_inside(tmp_path, "doc", rel)
    with pytest.raises(ValueError):
        folders.open_inside(tmp_path, "doc", "../doc/notes.md")


def test_a_file_with_a_second_name_is_refused_on_windows_only(tmp_path, monkeypatch):
    """A hard link is the one link an ordinary Windows account can make to a file, and the path walk there cannot tell
    it from the folder's own file: refused on Windows; the other systems keep reading it as the folder's own file."""
    _artifact(tmp_path)
    outside = tmp_path.parent / (tmp_path.name + "-outside")
    outside.mkdir()
    (outside / "secret.md").write_bytes(b"secret")
    os.link(outside / "secret.md", tmp_path / "doc" / "hard.md")
    os.link(tmp_path / "doc" / "notes.md", tmp_path / "doc" / "twice.md")
    assert _read(folders.open_inside(tmp_path, "doc", "hard.md")) == b"secret"
    monkeypatch.setattr(portable, "windows", lambda: True)
    opened = []
    real_open = os.open

    def windows_open(path, flags, mode=0o777, *, dir_fd=None):
        if dir_fd is not None:
            raise NotImplementedError("dir_fd unavailable on this platform")
        opened.append(real_open(path, flags, mode))
        return opened[-1]

    monkeypatch.setattr(folders.os, "open", windows_open)
    for rel in ("hard.md", "twice.md", "notes.md"):
        with pytest.raises(OSError) as refused:
            folders.open_inside(tmp_path, "doc", rel)
        assert refused.value.errno == errno.EMLINK
    # the refused descriptor is closed, not left open
    for fd in opened:
        with pytest.raises(OSError):
            os.fstat(fd)
    assert _read(folders.open_inside(tmp_path, "doc", "media/a.png")) == b"\x89PNG\r\n\x1a\n"
