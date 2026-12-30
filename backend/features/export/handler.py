"""export: a folder artifact as a copy that needs no ECH0 (2.12.0).

Wherever a copy of an artifact leaves ECH0, the Graphite it uses goes inside it, frozen: the clean export another
plugin publishes (`store.committed_files`, plugin-maker's share to the store) and the standalone copy the AI makes for
the person (the `artifacts` tool's action export, into `<home>/artifacts-exports/<name>-<UTC stamp>/`).

`freeze` is the rule both follow: every page or stylesheet that points at `/.ech0/graphite/…` points instead at
`ech0-graphite/<version>/<file>` inside the copy (relative, so it opens from a disk, a server or a store package
under its `script-src 'self'`), and those files go in: the release the artifact was using at that moment (its pin,
else ECH0's latest), served the very way the address serves it. The copy's manifest loses its `graphite` switch: it
carries its Graphite now.
"""

from __future__ import annotations

import json
from pathlib import Path, PurePath

from ...domain import graphite
from ...lib.unconnected import unconnected
from ...ports.exports import ExportFolders
from ...ports.store import ArtifactStore
from ..graphite import handler as served

artifact_store: ArtifactStore = unconnected("artifacts", "artifact_store", lambda: artifact_store)
exports: ExportFolders = unconnected("artifacts", "exports", lambda: exports)

FOLDER = "artifacts-exports"
FILES_MAX = 2000
BYTES_MAX = 64 * 1024 * 1024
MANIFEST = "artifact.json"


def freeze(manifest: dict | None, files: dict[str, bytes]) -> tuple[dict | None, dict[str, bytes], list[str]]:
    """(the manifest without its switch, `files` with Graphite frozen in, the versions frozen). Files that do not
    point at Graphite are returned as they are; an artifact that never points at it gets nothing added."""
    choice = graphite.choice_of(manifest)
    found: dict[str, tuple[str, set]] = {}
    for path, data in files.items():
        if not graphite.freezes(path):
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        refs = graphite.references(text)
        if refs:
            found[path] = (text, refs)
    out = dict(files)
    frozen: dict[str, graphite.Release] = {}
    versions: dict[str | None, str] = {}
    for _text, refs in found.values():
        for named, _file in refs:
            if named in versions:
                continue
            # The stable address freezes what the artifact was using: its pin, else the latest (also when its switch
            # is off but a page still points at Graphite: the copy then shows what ECH0 would serve without a pin).
            want = named if named is not None else (choice.version if choice.use else graphite.LATEST)
            release = served.resolve(want)
            if release is None:
                raise ValueError("this computer has no Graphite to freeze into the copy")
            versions[named] = release.version
            frozen[release.version] = release
    for path, (text, _refs) in found.items():
        out[path] = graphite.freeze(text, path, versions).encode("utf-8")
    for _text, refs in found.values():
        for named, file in refs:
            version = versions[named]
            out[graphite.frozen_path(version, file)] = graphite.body(frozen[version], file, served.BASE)
    if isinstance(manifest, dict) and graphite.KEY in manifest:
        manifest = {k: v for k, v in manifest.items() if k != graphite.KEY}
    return manifest, out, sorted(frozen, key=graphite.version_key)


def committed_files(root: Path, name: object, files_max: int, bytes_max: int) -> tuple[dict, dict[str, bytes]]:
    """`store.committed_files` with Graphite frozen in, held to the same caps once frozen."""
    manifest, files = artifact_store.committed_files(root, name, files_max, bytes_max)
    manifest, files, _versions = freeze(manifest, files)
    if len(files) > files_max or sum(len(d) for d in files.values()) > bytes_max:
        raise ValueError(f"'{name}' holds more than {files_max} files or {bytes_max // (1024 * 1024)} MiB "
                         "with its Graphite frozen in")
    return manifest, files


def export_artifact(root: Path, name: str) -> tuple[PurePath, list[str]]:
    """The standalone copy of the folder artifact `name`, as its last commit holds it: (its folder, the Graphite
    versions frozen into it). The folder is `<root's parent>/artifacts-exports/<name>-<UTC stamp>`, kept."""
    manifest, files = committed_files(root, name, FILES_MAX, BYTES_MAX)
    if manifest is not None:
        files[MANIFEST] = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    versions = sorted({p.split("/")[1] for p in files if p.startswith(graphite.FROZEN_FOLDER + "/")},
                      key=graphite.version_key)
    return exports.keep(Path(root).parent / FOLDER, name, files), versions
