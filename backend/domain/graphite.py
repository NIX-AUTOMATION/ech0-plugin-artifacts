"""Graphite for an artifact (2.12.0): the switch in its artifact.json, the address ECH0 serves Graphite at, the
stylesheet it serves there, and the frozen copy an export carries. Pure rules: no file, no network.

The switch is opt-in, per artifact: `"graphite": {"use": true, "version": "latest"}` follows ECH0's Graphite as it
updates; `"version": "0.14.16"` stays on that release; `{"use": false}` (or no key at all) leaves the artifact on its
own style, needing nothing from ECH0.

The address is stable and lives on the artifact's own origin: `/.ech0/graphite/graphite.css` (the tokens and ECH0's
base typography) and `/.ech0/graphite/graphite.js` (the gr-* web components). On an artifact's own address the
artifact.json decides which release answers, so pinning is one edit of the manifest and the page never changes. A
page may also name a release in the path (`/.ech0/graphite/latest/…`, `/.ech0/graphite/0.14.16/…`): that wins.

The stylesheet puts all of Graphite in the cascade layer `graphite`. Styles in no layer always beat styles in a layer,
whatever their order or specificity, so anything the artifact writes overrides Graphite without `!important`; an
artifact that uses layers of its own still finds `graphite` first, the lowest, as long as the link comes first.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

KEY = "graphite"
LATEST = "latest"
OFF = "off"
LAYER = "graphite"
PREFIX = "/.ech0/graphite/"
STYLE = "graphite.css"
SCRIPT = "graphite.js"
FILES = (STYLE, SCRIPT)
STYLE_ADDRESS = PREFIX + STYLE
SCRIPT_ADDRESS = PREFIX + SCRIPT
# Where an export keeps the frozen release, beside the artifact's own files: `ech0-graphite/<version>/<file>`.
FROZEN_FOLDER = "ech0-graphite"
# The release a computer falls back to when it has no Graphite with a version (only the runtime's tokens).
BUILTIN = "builtin"

VERSION = re.compile(r"(?:0|[1-9]\d{0,3})\.(?:0|[1-9]\d{0,3})\.(?:0|[1-9]\d{0,3})")
_WORD = rf"(?:{LATEST}|{VERSION.pattern})"
_ADDRESS = re.compile(rf"/\.ech0/graphite/(?:({_WORD})/)?(graphite\.(?:css|js))")
# A reference inside a page or a stylesheet: the address right after a quote or `url(`, ended by a quote, `)`, `?` or `#`.
_REFERENCE = re.compile(rf"""(?<=["'(])/\.ech0/graphite/(?:({_WORD})/)?(graphite\.(?:css|js))(?=["')?#])""")
# The files of an artifact that can name the address: pages and stylesheets.
FROZEN_TYPES = (".html", ".htm", ".css")


@dataclass(frozen=True)
class Choice:
    """What an artifact's manifest says: whether it uses ECH0's Graphite, and which release (`latest` or a version)."""

    use: bool
    version: str = LATEST

    @property
    def pinned(self) -> bool:
        return self.use and self.version != LATEST

    def to_manifest(self) -> dict:
        return {"use": True, "version": self.version} if self.use else {"use": False}


OFF_CHOICE = Choice(False)


@dataclass(frozen=True)
class Release:
    """One Graphite release as ECH0 has it: its version, its tokens stylesheet and its components bundle (None when
    only the tokens are known, as with the runtime's own copy)."""

    version: str
    tokens: str
    components: bytes | None = None


def version_key(version: str) -> tuple[int, ...]:
    """A version's order: `0.14.16` after `0.14.9`. BUILTIN sorts before every real release."""
    if not VERSION.fullmatch(version or ""):
        return (-1,)
    return tuple(int(part) for part in version.split("."))


def choice_error(value: object) -> str | None:
    """Why `value` is not a valid `graphite` entry of a manifest, or None."""
    if not isinstance(value, dict):
        return 'graphite must be an object like {"use": true, "version": "latest"}'
    unknown = sorted(set(value) - {"use", "version"})
    if unknown:
        return f"unknown graphite keys: {', '.join(str(k) for k in unknown)[:80]}"
    if not isinstance(value.get("use"), bool):
        return "graphite.use must be true or false"
    version = value.get("version", LATEST)
    if not isinstance(version, str) or not (version == LATEST or VERSION.fullmatch(version)):
        return 'graphite.version must be "latest" or a version like "0.14.16"'
    return None


def choice_of(manifest: object) -> Choice:
    """The manifest's choice; no `graphite` key, or one that is not valid, is off."""
    value = manifest.get(KEY) if isinstance(manifest, Mapping) else None
    if value is None or choice_error(value):
        return OFF_CHOICE
    return Choice(True, value.get("version", LATEST)) if value["use"] else OFF_CHOICE


def choice_from_word(word: object) -> Choice:
    """The choice a caller names in one word: `latest` (also no word), a version like `0.14.16`, or `off`.
    ValueError for anything else."""
    if word is None or word == "" or word == LATEST:
        return Choice(True, LATEST)
    if word == OFF:
        return OFF_CHOICE
    if isinstance(word, str) and VERSION.fullmatch(word):
        return Choice(True, word)
    raise ValueError('graphite must be "latest", "off" or a version like "0.14.16"')


def parse_address(path: str) -> tuple[str | None, str] | None:
    """(the release the path names, or None for the stable address; the file) for a Graphite address, else None."""
    match = _ADDRESS.fullmatch(path or "")
    return (match.group(1), match.group(2)) if match else None


def is_address(path: str) -> bool:
    return isinstance(path, str) and path.startswith(PREFIX)


def wanted(named: str | None, choice: Choice | None) -> str | None:
    """The release a request wants: the one its path names; else the artifact's choice (None when it is off); else
    (no artifact behind the address) the latest."""
    if named is not None:
        return named
    if choice is None:
        return LATEST
    return choice.version if choice.use else None


def nearest(versions: Iterable[str], version: str) -> str | None:
    """`version` when it is there; else the newest one before it; else the oldest one after it; None when there are
    none. A pinned artifact whose release this computer never had still gets the closest one."""
    real = sorted({v for v in versions if VERSION.fullmatch(v)}, key=version_key)
    if not real:
        return None
    if version in real:
        return version
    before = [v for v in real if version_key(v) < version_key(version)]
    return before[-1] if before else real[0]


def stylesheet(release: Release, base: str) -> str:
    """graphite.css: the release's tokens and ECH0's base typography, all inside the cascade layer `graphite`."""
    return (f"/* Graphite {release.version} for ECH0 artifacts. Everything here is in the cascade layer `{LAYER}`: "
            f"any style the page writes outside a layer wins over it. */\n"
            f"@layer {LAYER} {{\n{release.tokens.strip()}\n\n{base.strip()}\n}}\n")


def script(release: Release) -> bytes:
    """graphite.js: the release's gr-* components, or a script that says there are none."""
    if release.components is not None:
        return release.components
    return f"/* Graphite {release.version}: this computer has Graphite's tokens but not its components. */\n".encode()


def body(release: Release, file: str, base: str) -> bytes:
    return stylesheet(release, base).encode("utf-8") if file == STYLE else script(release)


def content_type(file: str) -> str:
    return "text/css; charset=utf-8" if file == STYLE else "application/javascript; charset=utf-8"


def references(text: str) -> set[tuple[str | None, str]]:
    """Every (release named or None, file) a page or stylesheet points at."""
    return {(m.group(1), m.group(2)) for m in _REFERENCE.finditer(text)}


def frozen_path(version: str, file: str) -> str:
    return f"{FROZEN_FOLDER}/{version}/{file}"


def freeze(text: str, path: str, versions: Mapping[str | None, str]) -> str:
    """`text` (the file at `path` inside the artifact) with every Graphite address turned into the relative path of
    its frozen copy: `versions` maps each release named (None for the stable address) to the version frozen."""
    up = "../" * path.count("/")

    def relative(match: re.Match) -> str:
        return up + frozen_path(versions[match.group(1)], match.group(2))

    return _REFERENCE.sub(relative, text)


def freezes(path: str) -> bool:
    return path.lower().endswith(FROZEN_TYPES) and not path.startswith(FROZEN_FOLDER + "/")
