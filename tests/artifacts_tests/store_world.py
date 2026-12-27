"""A store package as artifacts sees it: a folder in the artifacts store whose name nix-marketplace answers for
(`pages.state`: installed, the kill switch's refusal, the package's page policy). The answers are the marketplace's;
these tests pin what artifacts does with them."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest

from backend import wiring
from backend.adapters import file_ports
from backend.adapters.store_pages import MarketplacePages

PACKAGE_CSP = ("default-src 'none'; script-src 'self' https://api.weather.example.com "
               "https://api.weather.example.com:8443; connect-src 'self' https://api.weather.example.com "
               "https://api.weather.example.com:8443; frame-ancestors http://localhost:8766 http://127.0.0.1:8766")
NO_GRANT_CSP = "default-src 'none'; script-src 'self'; frame-ancestors http://localhost:8766 http://127.0.0.1:8766"


@dataclass
class Marketplace:
    """nix-marketplace's `pages.state`, faked: `packages` {name: {"refusal", "csp"}}; `down` = nobody answers."""

    packages: dict = field(default_factory=dict)
    down: bool = False

    def pages_state(self, name):
        if self.down:
            raise ConnectionError("nix-marketplace is not there")
        found = self.packages.get(name)
        if found is None:
            return {"installed": False, "refusal": None, "csp": None}
        return {"installed": True, "refusal": found.get("refusal"), "csp": found.get("csp", PACKAGE_CSP)}

    def stop(self, name):
        self.packages[name]["refusal"] = "this package was stopped"

    def resume(self, name):
        self.packages[name]["refusal"] = None


@dataclass
class World:
    home: Path
    market: Marketplace
    pages: MarketplacePages


def page_manifest_files(folder: Path, runtime: str = "static") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text("<p>habits</p>")
    (folder / "artifact.json").write_text(
        '{"name": "habit-tracker", "title": "Habits", "runtime": "%s", "entry": "index.html"}' % runtime)


@pytest.fixture
def store(tmp_path):
    home = tmp_path / "ECH0"
    page_manifest_files(home / "artifacts" / "habit-tracker")
    market = Marketplace({"habit-tracker": {"refusal": None, "csp": PACKAGE_CSP}})
    pages = MarketplacePages(market.pages_state, clock=lambda: 0.0)
    pages.TTL_S = -1  # every look asks again: the tests change the answer between looks
    wiring.connect(file_ports(), store_pages=pages)
    yield World(home, market, pages)
    wiring._store_pages = None
    wiring.connect(file_ports())


@pytest.fixture
def world(store):
    return store
