"""The template every new folder artifact is born from.

The page is `ui/index_template.html`, read once when this module is imported
so a bundle that lacks it fails at start. The specs ship that folder with a
`Tree`.

Every control carries its VCP marks: `data-vcp-action` on what does
something, `data-vcp-field` on what holds a value, and `data-vcp-label` on
both, in words a person would say. The VCP layer reads those marks to act on
the page by voice. The visible text speaks as ECH0, in the owner's language
(Spanish or English), and the page loads nothing from outside: it works
offline and in the canvas sandbox.

It wears ECH0's look: the few Graphite tokens it uses (colours, type and
measures), taken from the vendored tokens file at import so an update of
Graphite reaches it, and inline. The AI replaces the page, so it stays tiny.
"""

from __future__ import annotations

import re
from pathlib import Path

from ech0_plugin.platform.plain_page import TOKENS
from ...domain.model import Template

_PAGE = (Path(__file__).resolve().parent / "ui" / "index_template.html").read_text(encoding="utf-8")

# The Graphite tokens the page uses; every other custom property of the tokens file is left out.
USED_TOKENS = ("paper", "text", "text-soft", "on-ink", "line", "lead-width", "radius-pill", "font-sans",
               "focus-ring", "focus-offset")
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


# The style goes in now, as text: str.format reads braces only in the template, never in what it puts in.
_INDEX = _PAGE.replace("{style}", tokens(TOKENS).replace("{", "{{").replace("}", "}}"))

# The page's words in each language: its lead, the note's field and the two buttons (and what a person says for them).
WORDS = {
    "es": {"lang": "es", "lead": "ECH0 hizo esta página. Pídele a tu IA que la cambie como quieras.",
           "label": "Nota", "placeholder": "Escribe una nota", "add": "Añadir", "add_label": "Añadir nota",
           "clear": "Borrar todo", "clear_label": "Borrar las notas"},
    "en": {"lang": "en", "lead": "ECH0 made this page. Ask your AI to change it any way you like.",
           "label": "Note", "placeholder": "Write a note", "add": "Add", "add_label": "Add note",
           "clear": "Clear all", "clear_label": "Clear the notes"},
}

# What the AI may do in a new artifact (plan-panel-ia step 4): the page registers these with WebMCP and the manifest
# lists them, so the AI finds them while it is closed (domain/actions.py).
ACTIONS = [
    {"name": "add_note", "description": "Add a note to the list",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "list_notes", "description": "Read the notes on the list", "readOnly": True},
]

# The files a new artifact gets, by path. The manifest is not here: the
# store writes it (artifact_store.create).
FILES = ("index.html",)


def render(title: str, lang: str = "es") -> dict[str, str]:
    """{path: content} for a new artifact titled `title` (escaped), in `lang` ("en", else Spanish)."""
    return Template(_INDEX).render(title, WORDS["en" if lang == "en" else "es"])
