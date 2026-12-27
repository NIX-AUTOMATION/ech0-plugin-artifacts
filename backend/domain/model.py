"""Artifacts' model: the entities and value objects of the canvas, in the ubiquitous language. No I/O.

An artifact is either a loose file in the artifacts folder or a folder artifact (its own git history,
a manifest, a slug that is also its web address). The store speaks rows as dicts, which are the wire
format (the panel's listing, the route-matrix golden, the tool answers); each entity here reads one
and gives it back key for key and in the same order.
"""

from __future__ import annotations

import html
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any, Literal, NewType


Slug = NewType("Slug", str)  # a folder artifact's name; also a DNS label
Sha = NewType("Sha", str)  # a commit
ArtifactKind = Literal["file", "folder"]


class NotShowable(Exception):
    """The canvas cannot show this artifact. `reason` says why: `no_entry_page` (a folder artifact with
    neither an entry page nor a file the built-in viewer shows) or `suffix` (a loose file the canvas
    does not take)."""

    def __init__(self, reason: Literal["no_entry_page", "suffix"], name: str, suffix: str = "") -> None:
        super().__init__(f"{name}: {reason}")
        self.reason = reason
        self.name = name
        self.suffix = suffix


class NameHeld(Exception):
    """A deleted artifact's public or private choice still holds the name, until the panel's next start."""


@dataclass(frozen=True)
class Artifact:
    """A row of the canvas listing. A loose file has a name, a size, a time and whether the canvas shows
    it; a folder artifact adds its title, its runtime and what is wrong with its manifest. `extra` is what
    a caller adds after the row (the panel adds its addresses and whether it is public)."""

    name: str
    kind: ArtifactKind
    size: Any
    modified: Any
    viewable: bool
    title: str | None
    runtime: str | None
    manifest_error: str | None
    extra: dict

    _FILE = ("name", "kind", "size", "modified", "viewable")
    _FOLDER = ("name", "title", "kind", "runtime", "size", "modified", "viewable", "manifest_error")

    @classmethod
    def from_dict(cls, d: dict) -> "Artifact":
        keys = cls._FOLDER if d["kind"] == "folder" else cls._FILE
        return cls(d["name"], d["kind"], d["size"], d["modified"], d["viewable"], d.get("title"), d.get("runtime"),
                   d.get("manifest_error"), {k: v for k, v in d.items() if k not in keys})

    def to_dict(self) -> dict:
        row = {"name": self.name, "kind": self.kind, "size": self.size, "modified": self.modified,
               "viewable": self.viewable}
        if self.kind == "folder":
            row = {"name": self.name, "title": self.title, "kind": self.kind, "runtime": self.runtime,
                   "size": self.size, "modified": self.modified, "viewable": self.viewable,
                   "manifest_error": self.manifest_error}
        return {**row, **self.extra}


@dataclass(frozen=True)
class Version:
    """One commit of a folder artifact's history."""

    sha: Sha
    message: str
    time: Any

    @classmethod
    def from_dict(cls, d: dict) -> "Version":
        return cls(d["sha"], d["message"], d["time"])

    def to_dict(self) -> dict:
        return {"sha": self.sha, "message": self.message, "time": self.time}


@dataclass(frozen=True)
class NewArtifact:
    """What creating a folder artifact made: its name, its title and the first commit."""

    name: Slug
    title: str
    sha: Sha

    @classmethod
    def from_dict(cls, d: dict) -> "NewArtifact":
        return cls(d["name"], d["title"], d["sha"])


@dataclass(frozen=True)
class Located:
    """Where an artifact named by the user turned out to be: a folder artifact, or a loose file (whose
    `name` is the file's own name, as the folder gave it)."""

    kind: ArtifactKind
    name: str


@dataclass(frozen=True)
class Preview:
    """Where a panel request for `/artifacts/<name>` lands: `redirect` is the slug of a folder artifact asked
    without its trailing slash; otherwise `file` is the file to serve, or None when there is none."""

    redirect: str | None
    file: PurePath | None
    # A store-installed folder artifact: its pages are served only at its own address, by the bridge, with the package
    # CSP and the kill switch (docs/marketplace/package-format.md, «An artifact package»); the panel's preview sends it there.
    own_address: str | None = None


@dataclass(frozen=True)
class Template:
    """The page every new folder artifact is born from. `index` is its HTML as a `str.format` template:
    `{title}` is the page's title, any other field one of `words` (its language, its texts), and a literal brace is
    written twice."""

    index: str

    def render(self, title: str, words: Mapping[str, str] | None = None) -> dict[str, str]:
        """{path: content} for a new artifact titled `title`; the title and every word escaped."""
        said = {key: html.escape(value) for key, value in (words or {}).items()}
        return {"index.html": self.index.format(**said, title=html.escape(title))}


@dataclass(frozen=True)
class RunSpec:
    """How a folder artifact runs, the run keys of its manifest: `command` (its `start`), the folder it runs in
    (`cwd`), its `port`, whether the proxy strips `/app/<name>` (`strip_prefix`) and its power `mode` (None: manual).

    The owner approves exactly these (rules.run_keys_digest); nothing starts by itself with other ones."""

    command: Any
    cwd: Any
    port: Any
    strip_prefix: Any
    mode: Any


@dataclass(frozen=True)
class RunStatus:
    """A folder artifact that runs, or could: its name, its address on this Mac (`/app/<name>/`), how it runs, whether its
    process is alive and its port answers, and the exit code of a process that ended (`NOT_ENDED` while it has not)."""

    name: str
    path: str
    spec: RunSpec
    running: Any
    listening: Any
    exit_code: Any = None
    ended: bool = False

    @classmethod
    def from_row(cls, row: Mapping) -> RunStatus:
        """A row of the manager's listing, key for key."""
        spec = RunSpec(row["command"], row["cwd"], row["port"], row["strip_prefix"], row["mode"])
        return cls(row["name"], row["path"], spec, row["running"], row["listening"], row.get("exit_code"), "exit_code" in row)

    def to_row(self) -> dict:
        """The row as the panel and the tools read it: the same keys in the same order, `exit_code` last and only when it ended."""
        row = {"name": self.name, "path": self.path, "command": self.spec.command, "cwd": self.spec.cwd, "port": self.spec.port,
               "strip_prefix": self.spec.strip_prefix, "mode": self.spec.mode, "running": self.running, "listening": self.listening}
        if self.ended:
            row["exit_code"] = self.exit_code
        return row


class Busy(Exception):
    """Another process holds the migration lock."""


class RemoveFailed(OSError):
    """The removal itself failed on the disk (an OSError): the panel's "no pude". An OSError from what is dropped
    after it (the registries, through the bus) is not this one: it goes out to the caller as it is. Artefactos'
    nix.artifacts provider raises it (plugins/artifacts, backend/contract_v1) and the panel's delete route answers it."""
