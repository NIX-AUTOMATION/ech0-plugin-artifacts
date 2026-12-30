"""graphite: ECH0's Graphite at a stable local address for the artifacts that turn it on (2.12.0).

`/.ech0/graphite/graphite.css` (the tokens and ECH0's base typography, in `@layer graphite`) and
`/.ech0/graphite/graphite.js` (the gr-* components) answer on every artifact's own address, on every tier, as
`/.ech0/panel.js` does: by the edge (adapters/proxy.py) and through the door (http_routes.py, this plugin's `http` entry
with gate public). They hold no secret and nothing of the person: only Graphite's public bytes.

Which release answers (domain/graphite.py `wanted`): a release named in the path; else, on an artifact's own address,
its artifact.json (`latest`, a pinned version, or off: 404, so the switch is real); else (no artifact behind the
address, like the panel's own preview) the latest. A pinned version this computer never kept answers with the nearest
one it has, and says which in `ECH0-Graphite-Version`.

The latest is never cached for long (`no-cache` with an ETag), so ECH0's next Graphite reaches every artifact on
`latest` at its next load; an exact pinned release may be cached for good.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from ech0_plugin.platform import assets

from ...domain import graphite
from ...domain.graphite import Choice, Release
from ...lib.unconnected import unconnected
from ...ports.graphite import GraphiteReleases
from ...ports.store import ArtifactStore

releases: GraphiteReleases = unconnected("artifacts", "graphite releases", lambda: releases)
artifact_store: ArtifactStore = unconnected("artifacts", "artifact_store", lambda: artifact_store)

# Every path under it is this feature's (the edge and the door hand them all here).
PREFIX = graphite.PREFIX
# ECH0's base typography on Graphite's tokens; the template inlines the same file when Graphite is off.
BASE = assets.text(__file__, "ui", "base.css")
OFF_TEXT = ('Graphite is off for this artifact. To use ECH0\'s Graphite, set "graphite": {"use": true, '
            '"version": "latest"} in its artifact.json.')
MISSING_TEXT = "This computer has no Graphite to serve."


@dataclass(frozen=True)
class Served:
    """What the address answers: a status, its headers and its body (empty for HEAD or 304)."""

    status: int
    headers: list[tuple[str, str]]
    body: bytes


def choice_for(root: Path | None, label: str | None) -> Choice | None:
    """The artifact `label`'s choice when a folder artifact answers that label under `root`; None when no artifact
    is behind the address (no label, or a label that names no folder artifact)."""
    if root is None or not label:
        return None
    try:
        if not artifact_store.is_folder(root, label):
            return None
        manifest, _error = artifact_store.read_manifest(Path(root) / label)
    except OSError:
        return None
    return graphite.choice_of(manifest)


def resolve(version: str) -> Release | None:
    """The release that answers for `latest` or a version: that one, else the nearest one kept, else the latest."""
    if version != graphite.LATEST:
        exact = releases.get(version)
        if exact is not None:
            return exact
        near = graphite.nearest(releases.versions(), version)
        if near is not None:
            found = releases.get(near)
            if found is not None:
                return found
    return releases.latest()


def answer(path: str, method: str, if_none_match: str | None = None, root: Path | None = None,
           label: str | None = None) -> Served:
    """The answer to a request for `path` (one of the Graphite addresses, else 404), on the address of `label`."""
    parsed = graphite.parse_address(path)
    if method not in ("GET", "HEAD"):
        return _plain(405, "Only GET and HEAD.", [("Allow", "GET, HEAD")])
    if parsed is None:
        return _plain(404, "No such Graphite file. There are /.ech0/graphite/graphite.css and graphite.js.")
    named, file = parsed
    want = graphite.wanted(named, choice_for(root, label) if named is None else None)
    if want is None:
        return _plain(404, OFF_TEXT)
    release = resolve(want)
    if release is None:
        return _plain(404, MISSING_TEXT)
    data = graphite.body(release, file, BASE)
    tag = '"' + hashlib.sha256(data).hexdigest()[:32] + '"'
    exact = want != graphite.LATEST and release.version == want
    headers = [
        ("Content-Type", graphite.content_type(file)),
        ("Cache-Control", "public, max-age=31536000, immutable" if exact else "no-cache"),
        ("ETag", tag),
        ("ECH0-Graphite-Version", release.version),
        ("X-Content-Type-Options", "nosniff"),
        # Public bytes: a sandboxed frame (an opaque origin) may read them and which release answered.
        ("Access-Control-Allow-Origin", "*"),
        ("Access-Control-Expose-Headers", "ECH0-Graphite-Version"),
    ]
    if if_none_match and tag in [t.strip() for t in if_none_match.split(",")]:
        return Served(304, headers, b"")
    return Served(200, [*headers, ("Content-Length", str(len(data)))], data if method == "GET" else b"")


def _plain(status: int, text: str, extra: list[tuple[str, str]] | None = None) -> Served:
    data = text.encode("utf-8")
    return Served(status, [("Content-Type", "text/plain; charset=utf-8"), ("Content-Length", str(len(data))),
                           ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"), *(extra or [])], data)
