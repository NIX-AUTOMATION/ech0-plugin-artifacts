"""`nix.sync@1` for one provider: what of a plugin travels between the person's own devices.

The same files in every provider of NIX (memory, agent, nix-marketplace, artifacts): `clock` (the stamps), `journal`
(the order of changes), `files` (heavy content in pieces) and `engine` (the operations, who may call them and the
checks). A provider writes an `engine.Adapter`. The contract: docs/superpowers/specs/2026-12-13-orbit-sync-contract.md.
Standard library and the plugin runtime only.
"""

from .engine import CONTRACT, MOVER, Adapter, Bad, Engine, Item, Seen, SetSpec  # noqa: F401
from .journal import Journal, open_file  # noqa: F401
from .engine import lazy_table  # noqa: F401
