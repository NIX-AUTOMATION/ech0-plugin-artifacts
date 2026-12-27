"""preview: a loose file that is a symlink is served only when its real path stays in the artifacts folder.

`GET /artifacts/<file>` followed a link anywhere (`enlace.html` -> `/etc/hosts` gave the hosts file). A link out of
the folder, to a file or a folder, through a chain of links or with a `..` in its target, now answers exactly as a
missing file does; a link that stays inside still works.
"""

import json
import os

import pytest

from backend.adapters.files import loose_files
from backend.features.preview import handler
from artifacts_tests.panel_port import dos_cuentas, layered, panel, pedir  # noqa: F401
from artifacts_tests.test_loose_files import DOCUMENT, carpeta  # noqa: F401  (a fixture)

SECRET = b"outside-the-artifacts-folder"


@pytest.fixture
def outside(tmp_path):
    """A folder next to the artifacts folder, with a file the panel must never serve."""
    o = tmp_path / "outside"
    o.mkdir()
    (o / "secret.html").write_bytes(SECRET)
    return o


def _links(carpeta, outside):  # noqa: F811
    carpeta.mkdir()
    (carpeta / "informe.html").write_text("<h1>informe</h1>")
    (carpeta / "to-file.html").symlink_to(outside / "secret.html")
    (carpeta / "to-folder.html").symlink_to(outside)
    (carpeta / "hop.html").symlink_to(carpeta / "to-file.html")  # a chain: inside, then out
    (carpeta / "dots.html").symlink_to(os.path.join("..", "artifacts", "..", "outside", "secret.html"))
    (carpeta / "alias.html").symlink_to("informe.html")  # stays inside


def _missing(port, carpeta):  # noqa: F811
    r = pedir(port, "GET", "/artifacts/no-such-file.html", {})
    return r.status, r.getheader("Content-Type"), r.read()


@pytest.mark.parametrize("name", ["to-file.html", "to-folder.html", "hop.html", "dots.html"])
def test_a_link_out_of_the_folder_answers_as_a_missing_file(dos_cuentas, carpeta, outside, name):  # noqa: F811
    _links(carpeta, outside)
    r = pedir(dos_cuentas["puerto"], "GET", f"/artifacts/{name}", {**DOCUMENT})
    body = r.read()
    assert SECRET not in body
    assert (r.status, r.getheader("Content-Type"), body) == _missing(dos_cuentas["puerto"], carpeta)
    assert r.status == 404 and json.loads(body) == {"error": "no existe ese artifact"}


def test_a_link_that_stays_inside_still_works(dos_cuentas, carpeta, outside):  # noqa: F811
    _links(carpeta, outside)
    r = pedir(dos_cuentas["puerto"], "GET", "/artifacts/alias.html", {**DOCUMENT})
    assert r.status == 200 and r.read() == layered(b"<h1>informe</h1>")


def test_the_handler_names_no_file_for_a_link_out(carpeta, outside):  # noqa: F811
    _links(carpeta, outside)
    assert handler.locate_preview(carpeta, "to-file.html").file is None
    assert handler.locate_preview(carpeta, "hop.html").file is None
    assert handler.locate_preview(carpeta, "dots.html").file is None
    assert handler.locate_preview(carpeta, "alias.html").file == carpeta / "alias.html"
    assert handler.locate_preview(carpeta, "informe.html").file == carpeta / "informe.html"


def test_the_artifacts_folder_reached_through_a_link_still_serves(tmp_path, outside):
    """The folder itself may sit behind a link (the app data folder moved): both sides are compared as real paths."""
    real = tmp_path / "real-artifacts"
    real.mkdir()
    (real / "a.html").write_text("a")
    (tmp_path / "linked").symlink_to(real)
    assert loose_files.stays_inside(tmp_path / "linked", tmp_path / "linked" / "a.html")
    assert not loose_files.stays_inside(tmp_path / "linked", outside / "secret.html")
    assert not loose_files.stays_inside(real, real)  # the folder itself is not a file in it



# ── the check and the read are one descriptor: nothing swapped after the check is read ──


def test_a_hard_link_to_a_file_outside_answers_as_a_missing_file(dos_cuentas, carpeta, outside):  # noqa: F811
    carpeta.mkdir()
    os.link(outside / "secret.html", carpeta / "hard.html")
    r = pedir(dos_cuentas["puerto"], "GET", "/artifacts/hard.html", {**DOCUMENT})
    body = r.read()
    assert SECRET not in body and (r.status, r.getheader("Content-Type"), body) == _missing(dos_cuentas["puerto"], carpeta)


def test_a_file_swapped_for_a_link_after_the_check_is_not_read(carpeta, outside, monkeypatch):  # noqa: F811
    """The plugin's own preview route (http_routes.py): a file swapped for a link after the check is a 404."""
    from backend.http_routes import Routes, Who

    _links(carpeta, outside)
    located = handler.locate_preview

    def swap_after_the_check(folder, name, *store):
        found = located(folder, name, *store)
        (carpeta / "informe.html").unlink()
        (carpeta / "informe.html").symlink_to(outside / "secret.html")
        return found

    monkeypatch.setattr(handler, "locate_preview", swap_after_the_check)
    engine = type("Engine", (), {"ARTEFACTOS": carpeta, "_origenes_ok": lambda self: [],
                                 "APPS": type("Apps", (), {"store_installed": staticmethod(lambda n: False)})()})()
    request = type("R", (), {"method": "GET", "path": "/artifacts/informe.html", "body": b"",
                             "headers": {"host": "localhost:8766", "sec-fetch-dest": "document"},
                             "header": lambda self, n, d=None: self.headers.get(n.lower(), d)})()
    status, _, body = Routes({}, engine, requester=lambda h: None).artifact_file("/artifacts/informe.html", request,
                                                                         Who({"who": "owner"}))
    assert SECRET not in body and status == 404 and json.loads(body) == {"error": "no existe ese artifact"}


def test_read_refuses_what_is_no_longer_the_checked_file(carpeta, outside):  # noqa: F811
    _links(carpeta, outside)
    (carpeta / "sub").mkdir()
    (carpeta / "sub" / "page.html").write_text("in")
    assert loose_files.read(carpeta, carpeta / "alias.html") == b"<h1>informe</h1>"  # a link inside: its real file
    assert loose_files.read(carpeta, carpeta / "sub" / "page.html") == b"in"
    for name in ("to-file.html", "hop.html", "dots.html", "to-folder.html"):
        with pytest.raises(OSError):
            loose_files.read(carpeta, carpeta / name)
    os.link(outside / "secret.html", carpeta / "hard.html")
    with pytest.raises(OSError):
        loose_files.read(carpeta, carpeta / "hard.html")
    os.mkfifo(carpeta / "pipe.html")
    with pytest.raises(OSError):
        loose_files.read(carpeta, carpeta / "pipe.html")  # never blocks on a FIFO, and it is no regular file


def test_a_folder_swapped_for_a_link_on_the_way_is_refused(carpeta, outside, monkeypatch):  # noqa: F811
    carpeta.mkdir()
    (carpeta / "sub").mkdir()
    (carpeta / "sub" / "secret.html").write_text("in")
    real = os.path.realpath
    swapped = []

    def realpath_then_swap(path, *args, **kwargs):  # the folder becomes a link out right after the real path is taken
        out = real(path, *args, **kwargs)
        if str(path).endswith("secret.html") and not swapped:
            os.rename(carpeta / "sub", carpeta / "sub-old")
            (carpeta / "sub").symlink_to(outside)
            swapped.append(True)
        return out

    monkeypatch.setattr(loose_files.os.path, "realpath", realpath_then_swap)
    with pytest.raises(OSError):
        loose_files.read(carpeta, carpeta / "sub" / "secret.html")
    assert swapped


# ── a store package's entry is not previewed on the panel's host ──


def test_a_store_packages_entry_is_not_previewed_on_the_panels_host(dos_cuentas, carpeta, monkeypatch):  # noqa: F811
    """package-format.md, «An artifact package»: a store package's pages are served only on their own origin, with the package
    CSP. `/artifacts/<pkg>/` on the panel's host redirects to the package's own address; the owner's own folder still
    previews."""
    from types import SimpleNamespace

    from backend.adapters.git import store as artifact_store

    carpeta.mkdir()
    for slug in ("pkg", "mine"):
        artifact_store.create(carpeta, slug, slug.title())
    monkeypatch.setattr(dos_cuentas["engine"], "APPS", SimpleNamespace(store_installed={"pkg"}.__contains__))
    assert handler.locate_preview(carpeta, "pkg/", {"pkg"}.__contains__).file is None
    assert handler.locate_preview(carpeta, "pkg/").file == carpeta / "pkg" / "index.html"
    r = pedir(dos_cuentas["puerto"], "GET", "/artifacts/pkg/", {**DOCUMENT})
    # The store PR: the panel's preview sends a store package to its own address and writes none of its page.
    assert (r.status, r.read()) == (302, b"") and r.getheader("Location").startswith("http://pkg.localhost:")
    r = pedir(dos_cuentas["puerto"], "GET", "/artifacts/mine/", {**DOCUMENT})
    assert r.status == 200
