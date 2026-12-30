"""The template every new folder artifact is born from: an invisible base, no content.

The page is `ui/index_template.html`, read once when this module is imported
so a bundle that lacks it fails at start. The specs ship that folder with a
`Tree`.

It shows nothing (Hector, 30-dec): no title on the page, no text, no buttons,
only an empty `<main>` for the AI to fill. What it keeps is ECH0's look, so
whatever the AI writes there reads like ECH0: Graphite's tokens (colours, type
and measures) and ECH0's base typography on them (features/graphite/ui/base.css).

Two ways, by the artifact's Graphite switch (2.12.0, domain/graphite.py):
- on (the default, `latest` or a pinned version): the page links ECH0's Graphite
  at its stable address, `/.ech0/graphite/graphite.css`, as its first stylesheet.
  ECH0 serves it in `@layer graphite`, so the AI's own CSS always wins, and an
  artifact on `latest` follows every Graphite update with no edit.
- off: the tokens it uses, taken from the vendored tokens file at import, and the
  same base typography, inline: the page needs nothing from ECH0.

Beside the chat or on the Canvas it has no fill and takes ECH0's day or night
theme: the same look script as ECH0's viewer pages (features/address/ui/look.js),
inline in its <head>. Opened alone it keeps Graphite's paper.

It carries no VCP marks (data-vcp-*): an artifact that wants the AI to act on
it declares `actions` in artifact.json and registers them with WebMCP after
/.ech0/panel.js, which the AI adds when it writes them. The page loads nothing
from the internet: off it loads nothing at all, on only ECH0's Graphite from its
own address on this computer; both work offline and in the canvas sandbox.
"""

from __future__ import annotations

import re
from pathlib import Path

from ech0_plugin.platform.plain_page import TOKENS
from ...domain import graphite
from ...domain.graphite import Choice
from ...domain.model import Template

_HERE = Path(__file__).resolve().parent
_PAGE = (_HERE / "ui" / "index_template.html").read_text(encoding="utf-8")
# One look script for ECH0's viewer pages and new artifacts: clear in a frame, ECH0's theme from the frame's word.
# Its whole-line comments stay out of the page (they speak of the viewer); its code is the same.
LOOK = "\n".join(line for line in (_HERE.parents[1] / "features" / "address" / "ui" / "look.js")
                 .read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("//"))

# The Graphite tokens the page uses; every other custom property of the tokens file is left out.
USED_TOKENS = ("paper", "text", "text-soft", "on-ink", "line", "fill", "main-width", "radius-row", "radius-pill",
               "font-sans", "font-mono", "focus-ring", "focus-offset")
_PROPERTY = re.compile(r"^\s*--([\w-]+)\s*:")
_DECLARATION = re.compile(r"^\s*-?[a-z][\w-]*\s*:[^{]*;\s*$")


def tokens(css: str) -> str:
    """The tokens file with only the USED_TOKENS declarations: its selectors, its dark and light themes and its
    `prefers-color-scheme` rule as they are, and no block left empty."""
    # Comments go first, whole: since Graphite 0.13.0 one spans several lines.
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    # A declaration stays if it is a used token or the theme's color-scheme; the rest (Graphite 0.13.0's touch root
    # font, under pointer: coarse) is not the page's: it draws at its own sizes and uses no --gr-text-* step.
    kept = [line for line in css.splitlines()
            if (m := _PROPERTY.match(line)) and m.group(1) in USED_TOKENS
            or not m and (not _DECLARATION.match(line) or line.strip().startswith("color-scheme:"))]
    text = "\n".join(kept)
    empty = re.compile(r"[^{}\n][^{}]*\{\s*\}")
    while empty.search(text):
        text = empty.sub("", text)
    return "\n".join(line for line in text.splitlines() if line.strip())


def _literal(text: str) -> str:
    """`text` as a literal inside the str.format page: its braces doubled."""
    return text.replace("{", "{{").replace("}", "}}")


# ECH0's base typography, one file for both ways (its opening comment speaks of itself: it stays out of the page).
BASE = re.sub(r"\A\s*/\*.*?\*/\s*", "", (_HERE.parents[1] / "features" / "graphite" / "ui" / "base.css")
              .read_text(encoding="utf-8"), count=1, flags=re.S)


def _indented(css: str) -> str:
    return "\n".join(("  " + line) if line.strip() else line for line in css.strip().splitlines())


# Graphite off: the used tokens and the base, inline.
OFF_STYLE = f"<style>\n{tokens(TOKENS)}\n{_indented(BASE)}\n</style>"
# Graphite on: ECH0's Graphite at its stable address; the artifact.json says which release answers there.
ON_STYLE = f'<link rel="stylesheet" href="{graphite.STYLE_ADDRESS}">'

# The style and the look script go in now, as text: str.format reads braces only in the template, never in what it
# puts in.
_INDEX = _PAGE.replace("{style}", _literal(ON_STYLE)).replace("{look}", _literal(LOOK))
_INDEX_OFF = _PAGE.replace("{style}", _literal(OFF_STYLE)).replace("{look}", _literal(LOOK))

# The page's only word: its language, for <html lang>. It shows no text.
WORDS = {"es": {"lang": "es"}, "en": {"lang": "en"}}

# The files a new artifact gets, by path. The manifest is not here: the
# store writes it (artifact_store.create).
FILES = ("index.html",)


def render(title: str, lang: str = "es", choice: Choice = graphite.Choice(True)) -> dict[str, str]:
    """{path: content} for a new artifact titled `title` (escaped, only in <title>), in `lang` ("en", else Spanish),
    with Graphite as `choice` says (on, following the latest, unless told otherwise)."""
    page = _INDEX if choice.use else _INDEX_OFF
    return Template(page).render(title, WORDS["en" if lang == "en" else "es"])
