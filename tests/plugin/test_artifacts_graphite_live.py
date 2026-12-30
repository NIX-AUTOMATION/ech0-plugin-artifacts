"""Graphite for artifacts (2.12.0) in the running plugin: a new artifact links ECH0's Graphite and the edge serves it on
the artifact's own address by its artifact.json (latest follows an update of ECH0's copy, a pin stays on the release
the plugin kept, off is refused); the door serves it public too; the AI's export makes a copy with Graphite frozen in,
which opens with ECH0 out of reach; and the AI is told the switch exists."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from graphite_ship import ship
from test_artifacts_plugin_live import Publish, _start, edge_port, own_home  # noqa: F401


def _edge(port: int, label: str, path: str) -> tuple[int, dict, bytes]:
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"Host": f"{label}.localhost:{port}"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=20) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), err.read()


def _manifest(name: str, title: str, graphite: dict) -> str:
    return json.dumps({"name": name, "title": title, "graphite": graphite}, indent=2)


def test_ech0_serves_graphite_by_the_artifact_s_switch_and_the_export_freezes_it(tmp_path, edge_port):
    vendor = tmp_path / "plugins" / "nix-ui" / "ui" / "vendor"
    ship(vendor, "0.14.15", colour="#111111")
    with _start(tmp_path, Publish()) as h:
        made = h.call_tool("artifacts_create", {"name": "board", "title": "Board"})
        assert made["is_error"] is False and "following its updates" in made["text"], made
        pinned = h.call_tool("artifacts_create", {"name": "pinned", "title": "Pinned", "graphite": "0.14.15"})
        assert pinned["is_error"] is False and "pinned to 0.14.15" in pinned["text"], pinned
        plain = h.call_tool("artifacts_create", {"name": "plain", "title": "Plain", "graphite": "off"})
        assert plain["is_error"] is False and "Graphite off" in plain["text"], plain
        bad = h.call_tool("artifacts_create", {"name": "bad", "title": "Bad", "graphite": "newest"})
        assert bad["is_error"] is True

        status, headers, body = _edge(edge_port, "board", "/")
        assert status == 200 and b'href="/.ech0/graphite/graphite.css"' in body
        status, headers, body = _edge(edge_port, "board", "/.ech0/graphite/graphite.css")
        assert status == 200 and headers["ECH0-Graphite-Version"] == "0.14.15"
        assert b"@layer graphite {" in body and b"#111111" in body

        # ECH0's UI updates its Graphite: the artifact on latest follows with no edit, the pinned one stays.
        ship(vendor, "0.14.16", colour="#222222")
        status, headers, body = _edge(edge_port, "board", "/.ech0/graphite/graphite.css")
        assert headers["ECH0-Graphite-Version"] == "0.14.16" and b"#222222" in body
        status, headers, body = _edge(edge_port, "pinned", "/.ech0/graphite/graphite.css")
        assert status == 200 and headers["ECH0-Graphite-Version"] == "0.14.15" and b"#111111" in body
        assert (tmp_path / "plugin-data").exists()
        status, _headers, body = _edge(edge_port, "plain", "/.ech0/graphite/graphite.css")
        assert status == 404 and b"Graphite is off" in body
        status, headers, body = _edge(edge_port, "board", "/.ech0/graphite/graphite.js")
        assert status == 200 and body == b"/* gr-* 0.14.16 */ customElements;"

        # Pinning is one edit of artifact.json; the page stays as it is.
        wrote = h.call_tool("artifacts_write", {"name": "board", "message": "Pin Graphite", "files": [
            {"path": "artifact.json", "content": _manifest("board", "Board", {"use": True, "version": "0.14.15"})}]})
        assert wrote["is_error"] is False, wrote
        _status, headers, _body = _edge(edge_port, "board", "/.ech0/graphite/graphite.css")
        assert headers["ECH0-Graphite-Version"] == "0.14.15"

        # Through the door, as public as the panel's helper.
        status, headers, body = h.request("GET", "/.ech0/graphite/graphite.css")
        assert status == 200 and b"@layer graphite {" in body

        # The export: Graphite frozen inside, the copy kept beside the artifacts.
        out = h.call_tool("artifacts", {"action": "export", "name": "pinned"})
        assert out["is_error"] is False and "Graphite 0.14.15 frozen inside" in out["text"], out
        folder = next((tmp_path / "artifacts-exports").iterdir())
        page = (folder / "index.html").read_text()
        assert 'href="ech0-graphite/0.14.15/graphite.css"' in page and "/.ech0/" not in page
        assert b"#111111" in (folder / "ech0-graphite" / "0.14.15" / "graphite.css").read_bytes()

        assert any(line.startswith("Graphite in artifacts") for line in h.instructions())
        listed = {t["name"]: t for t in h.tools()}
        assert len(listed["artifacts_create"]["description"]) <= 1024
        assert len(listed["artifacts"]["description"]) <= 1024
