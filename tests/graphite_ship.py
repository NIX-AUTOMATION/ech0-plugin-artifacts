"""A fake ECH0 copy of Graphite for the tests: a vendor folder as nix-ui ships it (tokens, components, a lock with
their sha256), so the artifacts' Graphite can be served, followed, pinned and frozen without the real 1 MB bundle."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


def ship(folder: Path, version: str, colour: str = "#101010", components: bytes | None = None) -> Path:
    """`folder` holding Graphite `version`, its paper `colour`; written over whatever it held."""
    folder.mkdir(parents=True, exist_ok=True)
    tokens = (f"/* Graphite tokens {version} */\n:root, [data-theme=\"noche\"] {{\n  color-scheme: dark;\n"
              f"  --paper: {colour};\n  --text: #f4f3f1;\n}}\n").encode()
    components = components if components is not None else f"/* gr-* {version} */ customElements;".encode()
    (folder / "graphite.tokens.css").write_bytes(tokens)
    (folder / "graphite.iife.js").write_bytes(components)
    (folder / "graphite.lock.json").write_text(json.dumps({
        "version": version,
        "files": {"graphite.iife.js": {"sha256": hashlib.sha256(components).hexdigest()},
                  "graphite.tokens.css": {"sha256": hashlib.sha256(tokens).hexdigest()}},
    }))
    return folder
