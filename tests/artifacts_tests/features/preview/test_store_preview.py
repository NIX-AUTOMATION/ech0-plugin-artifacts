"""The panel's preview never serves a store package (docs/marketplace/package-format.md, «An artifact package», «Revocation list»).

`GET /artifacts/<name>/` is on the panel's origin, with the old sandbox CSP and the ECH0 layer: a store package's entry
served there would have no package CSP (its connect-src unbounded) and would be served while the kill switch holds
it. `/artifacts/<slug>` and `/artifacts/<slug>/` send a store package to its own address, where the bridge serves it
with both; nothing else of it, and no loose link into it, is served here."""

from __future__ import annotations

import pytest

from artifacts_tests.store_world import store  # noqa: F401  (a fixture)

from backend.features.preview import handler as preview
from backend.http_routes import Routes, Who
from artifacts_tests import store_world


@pytest.fixture
def world(store):  # noqa: F811
    world = store
    mine = world.home / "artifacts" / "mine"
    mine.mkdir()
    (mine / "index.html").write_text("<p>mine</p>")
    (mine / "artifact.json").write_text('{"name": "mine", "title": "Mine", "runtime": "static", "entry": "index.html"}')
    return world


def located(world, name):
    return preview.locate_preview(world.home / "artifacts", name)


@pytest.mark.parametrize("name", ["habit-tracker", "habit-tracker/"])
def test_a_store_package_is_sent_to_its_own_address(world, name):
    found = located(world, name)
    assert found.file is None and found.redirect is None and found.own_address == "habit-tracker"


def test_a_stopped_or_revoked_store_package_is_not_served_either(world):
    # The reviewer's case: after a stop, resolve() says offline, and the preview served index.html anyway.
    world.market.stop("habit-tracker")
    assert located(world, "habit-tracker/").file is None
    world.market.packages["habit-tracker"]["refusal"] = "its install record cannot be trusted"
    assert located(world, "habit-tracker/").file is None



def test_nothing_under_a_store_package_and_no_loose_link_into_it_is_served(world):
    assert located(world, "habit-tracker/index.html").file is None
    (world.home / "artifacts" / "link.html").symlink_to(world.home / "artifacts" / "habit-tracker" / "index.html")
    assert located(world, "link.html").file is None


def test_the_owners_own_artifact_is_previewed_as_before(world):
    assert located(world, "mine").redirect == "mine"
    assert located(world, "mine/").file.name == "index.html"
    (world.home / "artifacts" / "note.html").write_text("<p>note</p>")
    (world.home / "artifacts" / "alias.html").symlink_to(world.home / "artifacts" / "mine" / "index.html")
    assert located(world, "note.html").file.name == "note.html"
    assert located(world, "alias.html").file is not None  # a link into the owner's own folder still works


class _Request:
    def __init__(self, path):
        self.method, self.path, self.body = "GET", path, b""
        self.headers = {"host": "127.0.0.1:8766", "sec-fetch-dest": "iframe"}

    def header(self, name, default=None):
        return self.headers.get(name.lower(), default)


def test_the_route_redirects_a_store_package_to_the_bridge_and_never_writes_its_page(world):
    engine = type("Engine", (), {"ARTEFACTOS": world.home / "artifacts", "_origenes_ok": lambda self: [],
                                 "APPS": type("Apps", (), {"store_installed": staticmethod(lambda name: False)})()})()
    routes = Routes({}, engine, requester=lambda headers: None)
    status, headers, body = routes.artifact_file("/artifacts/habit-tracker/", _Request("/artifacts/habit-tracker/"),
                                                 Who({"who": "owner"}))
    assert status == 302 and body == b""
    assert headers["Location"] == "http://habit-tracker.localhost:8767/"
