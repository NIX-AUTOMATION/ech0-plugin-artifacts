"""preview: a file of an artifact, for the panel's sandboxed frame."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ...lib.unconnected import unconnected
from ...domain.model import Preview
from ...ports.files import LooseFiles
from ...ports.repository import ArtifactRepository
from ...ports.runner import StorePages

# What the preview reads through (wiring.py binds them): the loose files, the folder artifacts (is_folder, entry_file)
# and the store packages' pages policy.
loose_files: LooseFiles = unconnected("artifacts", "loose_files", lambda: loose_files)
repo: ArtifactRepository = unconnected("artifacts", "repo", lambda: repo)
store_pages: StorePages = unconnected("artifacts", "store_pages", lambda: store_pages)


def locate_preview(folder: Path, name: str, store_installed: Callable[[str], bool] = lambda slug: False) -> Preview:
    """What `/artifacts/<name>` is. A folder artifact asked as `<slug>` goes to `<slug>/`; at `<slug>/` it is its
    entry file, and nothing else under it is served (the whole artifact, assets included, answers at its own
    address). Anything else is a loose file, if the name resolves to one whose real path stays in `folder`: a link
    out of it (to a file or a folder, through a chain of links or a `..`) answers as a missing file.

    A store-installed artifact (the plugins context's record, `store_pages`, or the runner's, `store_installed`) is
    never served here, on the panel's origin, without its package CSP or the kill switch's check: `/artifacts/<slug>`
    and `/artifacts/<slug>/` send it to its own address (`own_address`), where the bridge serves it with both
    (docs/marketplace/package-format.md, «An artifact package», «Revocation list»), and a loose file that is a link into it answers
    as a missing file."""
    def is_store(top: str) -> bool:
        return store_pages.is_store_installed(top) or store_installed(top)

    slug, slash, rest = name.partition("/")
    if repo.is_folder(folder, slug):
        if is_store(slug):
            return Preview(None, None, own_address=slug if not rest else None)
        if not slash:
            return Preview(slug, None)
        return Preview(None, repo.entry_file(folder, slug) if not rest else None)
    found = loose_files.resolver(folder, name)
    if found is None or not loose_files.stays_inside(folder, found):
        return Preview(None, None)
    top = loose_files.top_folder(folder, found)
    if top is not None and is_store(top):
        return Preview(None, None)
    return Preview(None, found)
