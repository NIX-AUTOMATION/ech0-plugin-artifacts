"""Artifacts' ports as `app/` connected them.

plugin.py builds the adapters (`adapters.file_ports()`) and connects them once with `connect`. Each feature names the ports
it reaches through at the top of its module (`repo: ArtifactRepository = unconnected(...)`); `connect` binds the adapters to
those names, which are the ones the features always had, so a test that patches one of them (or the adapter behind it)
reaches the feature as before. A feature used before anything connected the ports connects the real adapters
(`connect_defaults`), so a module used on its own behaves as it always did.
"""

from __future__ import annotations

from .lib.unconnected import default_when_unconnected
from .ports import Ports
from .ports.runner import StorePages

_connected: Ports | None = None
_store_pages: StorePages | None = None


def connect(ports: Ports, store_pages: StorePages | None = None) -> None:
    """Bind each port to the names the features use it by (see the module's docstring), and keep `store_pages`, which
    the bridge and the panel's preview serve a store package's pages by and the manager of the artifacts that run asks
    before each start (`store_start_refusal`). With no `store_pages` ever connected, a name with an install record is
    refused (adapters/store_pages.py RecordsOnly): never served nor started as the owner's."""
    global _connected, _store_pages
    _connected = ports
    if store_pages is not None:
        _store_pages = store_pages
    from .features.address import handler as address
    from .features.layer import handler as layer
    from .features.power_modes import handler as power_modes
    from .features.preview import handler as preview
    from .features.visibility import handler as visibility

    address.artifact_store, address.artifacts, address.tunnel = ports.store, ports.loose_files, ports.tunnel
    layer.artifact_store = ports.store
    power_modes.Approvals = ports.approvals
    power_modes.keeper_runner = ports.keeper_runner
    visibility.repo = preview.repo = ports.repository
    preview.loose_files = ports.loose_files
    if _store_pages is None:
        from .adapters.store_pages import RecordsOnly

        pages: StorePages = RecordsOnly()
    else:
        pages = _store_pages
    address.store_pages = preview.store_pages = pages
    # The use cases that came from the 1.x plugin (the canvas, folder artifacts and their history) reach the same ports.
    from .features.browse import handler as browse
    from .features.create import handler as create
    from .features.delete import handler as delete
    from .features.history import handler as history
    from .features.show import handler as show
    from .features.write import handler as write

    for module in (browse, create, delete, history, show, write):
        module.repo = ports.repository
    show.canvas_file, show.loose_files = ports.canvas, ports.loose_files
    # ECH0's Graphite for the artifacts that turn it on, and the copies that carry it frozen (2.12.0).
    from .features.export import handler as export
    from .features.graphite import handler as graphite

    graphite.releases, graphite.artifact_store = ports.graphite, ports.store
    export.artifact_store, export.exports = ports.store, ports.exports


def keep_graphite(archive) -> object:
    """Graphite's releases as ECH0 ships them, each one seen kept in `archive` (the plugin's data folder), bound to the
    features that serve and freeze it; returns them. Until this runs, the releases are read but kept nowhere."""
    from .adapters.files.graphite_releases import VendorReleases
    from .features.graphite import handler as graphite

    graphite.releases = VendorReleases(archive=archive)
    return graphite.releases


def store_start_refusal(name: str) -> str | None:
    """Why the store-installed artifact `name` does not start now (the kill switch holds it, its record cannot be
    trusted), or None; never a refusal for the owner's own. With no `store_pages` connected, whatever has an install
    record is refused (RecordsOnly)."""
    if _store_pages is None:
        from .adapters.store_pages import RecordsOnly

        return RecordsOnly().page_refusal(name)
    return _store_pages.page_refusal(name)


def connect_defaults() -> None:
    """Nothing connected anything: the real adapters, as the base always used them. `app/` connects before this runs, and
    can hand in others later."""
    if _connected is None:
        from .adapters import file_ports

        connect(file_ports())


def current() -> Ports:
    connect_defaults()
    assert _connected is not None
    return _connected


default_when_unconnected("artifacts", connect_defaults)
