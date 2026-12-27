"""Artefactos by NIX, Plugin API 4: the whole artifacts engine in one process.

What the AI makes (folder artifacts with their git history, loose files, the canvas), the apps that run (the runner and
the keeper of their power modes), the edge that serves every artifact at its own address on 8767 (this computer, the
LAN, the web through the tunnel), the ECH0 layer (the view the AI sees and acts on), and the provider of
`nix.artifacts` v1 and of the AI's artifact tools. `plugin.py` puts it together.
"""

from __future__ import annotations


def setup(ctx) -> None:
    from . import plugin

    plugin.setup(ctx)
