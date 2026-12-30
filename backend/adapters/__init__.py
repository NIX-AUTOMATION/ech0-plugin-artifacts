"""Artifacts' adapters: the real implementations of its ports, over git, the files of this machine and the panel next
door. Only `app/` builds them (`file_ports`) and hands them in; a feature never imports one."""

from __future__ import annotations

from dataclasses import dataclass

from ..ports import Ports
from ..ports.canvas import CanvasFile
from ..ports.exports import ExportFolders
from ..ports.files import LooseFiles
from ..ports.graphite import GraphiteReleases
from ..ports.migration import Migration
from ..ports.repository import ArtifactRepository
from ..ports.runner import KeeperRunner, PowerApprovals
from ..ports.store import ArtifactStore
from ..ports.tunnel import Tunnel


class RouterTunnel:
    """The tunnel's names, read from its capability when they are asked."""

    @property
    def ROUTER_HOST(self) -> str:
        from ..domain.rules import ROUTER_HOST

        return ROUTER_HOST


@dataclass(frozen=True)
class FilePorts:
    """The set of ports over this machine (it satisfies ports.Ports). Each is the module or class that does it: its
    names are looked up when a use case calls them, so a patch of one reaches the use case."""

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


def file_ports(graphite_archive=None) -> Ports:
    """The ports over this machine's git repositories, files and panel. The adapters load here, not with the package: one
    of them imported alone (the migration's rollback command) loads no other. `graphite_archive`: the folder that keeps
    every Graphite release seen (the plugin's data folder hands it in); None keeps none."""
    from . import exports as _exports
    from . import migration as _migration
    from . import repository as _repository
    from .files import approvals as _approvals
    from .files import canvas as _canvas
    from .files import graphite_releases as _graphite_releases
    from .files import loose_files as _loose_files
    from .git import store as _store
    from .runner import keeper_thread as _keeper_thread

    return FilePorts(
        repository=_repository,
        store=_store,
        loose_files=_loose_files,
        canvas=_canvas,
        tunnel=RouterTunnel(),
        migration=_migration,
        approvals=_approvals.Approvals,
        keeper_runner=_keeper_thread,
        graphite=_graphite_releases.VendorReleases(archive=graphite_archive),
        exports=_exports,
    )
