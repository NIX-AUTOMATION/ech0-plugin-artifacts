"""Artifacts' ports: what its use cases need from the outside, as interfaces (typing.Protocol). The adapters/ folder has the
real implementations (git, files, processes, the network); `app/` builds them and hands them in (`Ports`)."""

from __future__ import annotations

from typing import Protocol

from .canvas import CanvasFile
from .exports import ExportFolders
from .files import LooseFiles
from .graphite import GraphiteReleases
from .migration import Migration
from .repository import ArtifactRepository
from .runner import KeeperRunner, PowerApprovals
from .store import ArtifactStore
from .tunnel import Tunnel


class Ports(Protocol):
    """Everything artifacts' features reach outside through, as one set. The approvals are a class (the panel makes
    them with the file it keeps them in). The owner's hand-off codes and artifact sessions are Entrada's
    (`nix.entry@1` `handoff.redeem`, `owner_session.check`): not a port here."""

    repository: ArtifactRepository
    store: ArtifactStore
    loose_files: LooseFiles
    canvas: CanvasFile
    tunnel: Tunnel
    migration: Migration
    approvals: type[PowerApprovals]
    keeper_runner: KeeperRunner
    graphite: GraphiteReleases
    exports: ExportFolders
