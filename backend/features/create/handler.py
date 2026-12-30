"""create: a new folder artifact from the ECH0 template, a blank Graphite page."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ...lib.unconnected import unconnected
from ...ports.repository import ArtifactRepository
from ...domain.graphite import Choice
from ...domain.model import NameHeld, NewArtifact

repo: ArtifactRepository = unconnected("artifacts", "repo", lambda: repo)


def create_artifact(root: Path, name: str, title: object, owner: str | None = None,
                    held: Callable[[str], bool] | None = None, lang: str = "es", page: str | None = None,
                    graphite: Choice | None = None) -> NewArtifact:
    """Creates it. `owner` is the account's slug, which caps the name (store.flat_cap); `held(name)` asks
    nix-publish whether a deleted artifact's public or private choice still holds the name (a new one would
    inherit it; the next start's sweep forgets it): such a name is refused (NameHeld). `lang` is the page's language, its <html lang> ("en", else Spanish); `page`, a page of the
    caller's own instead of the template (what NIX MCP asks); `graphite`, the template's Graphite switch (None: on,
    following ECH0's latest). Raises ValueError for a bad name or title, or a name that exists."""
    if held is not None and held(name):
        raise NameHeld(name)
    if page is None:
        lang = "en" if lang == "en" else "es"
        if graphite is None:
            return repo.create(root, name, title, owner=owner, lang=lang)
        return repo.create(root, name, title, owner=owner, lang=lang, graphite=graphite)
    return repo.create(root, name, title, owner=owner, page=page)
