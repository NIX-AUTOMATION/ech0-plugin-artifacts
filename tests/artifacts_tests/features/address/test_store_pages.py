"""A store package's pages through the bridge (docs/marketplace/package-format.md, «An artifact package»): served from its folder
with the package CSP on every answer, its offline page while the kill switch holds it or its record cannot be trusted,
and never the built-in viewer. The owner's own artifacts are served as before, with no package CSP."""

from __future__ import annotations

import pytest

from backend.features.address import handler as address
from artifacts_tests.store_world import NO_GRANT_CSP, store, world  # noqa: F401  (fixtures)


class NoApps:
    def registered(self, label):
        return None

    def target(self, label):
        return None


def page_for(world, label="habit-tracker"):
    return address.resolve(label, "mac", world.home / "artifacts", NoApps(), "owner", lambda name: True)


def test_a_store_page_is_served_with_the_package_csp(world):
    found = page_for(world)
    assert found["kind"] == "static"
    reply = address.serve_static(found["folder"], found["entry"], "GET", "/index.html")
    csp = dict(reply.headers)["Content-Security-Policy"]
    assert csp.startswith("default-src 'none'; script-src 'self' https://api.weather.example.com "
                          "https://api.weather.example.com:8443;")
    assert "connect-src 'self' https://api.weather.example.com https://api.weather.example.com:8443;" in csp
    assert csp.endswith("frame-ancestors http://localhost:8766 http://127.0.0.1:8766")


def test_the_owners_own_artifact_gets_no_package_csp(world):
    mine = world.home / "artifacts" / "mine"
    mine.mkdir()
    (mine / "index.html").write_text("<p>mine</p>")
    (mine / "artifact.json").write_text('{"name": "mine", "title": "Mine", "runtime": "static", "entry": "index.html"}')
    found = page_for(world, "mine")
    reply = address.serve_static(found["folder"], found["entry"], "GET", "/index.html")
    assert "Content-Security-Policy" not in dict(reply.headers)


def test_a_held_store_page_is_offline(world):
    world.market.stop("habit-tracker")
    assert page_for(world)["kind"] == "offline"
    world.market.resume("habit-tracker")
    assert page_for(world)["kind"] == "static"


def test_a_record_that_cannot_be_trusted_is_offline_and_never_the_owners(world):
    # The marketplace says the record cannot be trusted: refused, with the policy that grants no domain.
    world.market.packages["habit-tracker"] = {"refusal": "its install record cannot be trusted", "csp": NO_GRANT_CSP}
    assert page_for(world)["kind"] == "offline"
    reply = address.serve_static(world.home / "artifacts" / "habit-tracker", "index.html", "GET", "/index.html")
    assert dict(reply.headers)["Content-Security-Policy"].startswith("default-src 'none'; script-src 'self';")


def test_with_no_marketplace_answer_a_store_package_is_offline_and_closed(world):
    world.market.down = True
    (world.home / "plugins" / "habit-tracker").mkdir(parents=True)
    (world.home / "plugins" / "habit-tracker" / "install.json").write_text("{}")
    import ech0_plugin.platform.paths as paths

    real = paths.home
    paths.home = lambda: world.home
    try:
        assert page_for(world)["kind"] == "offline"
        reply = address.serve_static(world.home / "artifacts" / "habit-tracker", "index.html", "GET", "/index.html")
        assert dict(reply.headers)["Content-Security-Policy"] == "default-src 'none'; frame-ancestors 'none'"
    finally:
        paths.home = real


def test_a_store_package_that_is_not_pages_is_never_the_built_in_viewer(world):
    (world.home / "artifacts" / "habit-tracker" / "artifact.json").write_text(
        '{"name": "habit-tracker", "title": "x", "runtime": "node", "start": ["node", "x.js"]}')
    assert page_for(world)["kind"] == "offline"
