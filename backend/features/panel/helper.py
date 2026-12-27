"""The helper an artifact beside the chat loads (2.6.0): `/.ech0/panel.js` (ui/panel.js, beside this module), served
public and static on the artifact's own address, as the ECH0 layer's `/.ech0/vcp.js` is: by the edge (any tier, both
modes) and through the door (gateway's OPEN_SCRIPTS, this plugin's `http` entry with gate public). It holds no secret
and no per-person data: it only speaks the bridge's format over the port the chat page hands the frame."""

from __future__ import annotations

from ech0_plugin.platform import assets

SCRIPT_PATH = "/.ech0/panel.js"
SCRIPT_FILE = assets.path(__file__, "ui", "panel.js")


def script() -> bytes:
    return assets.data(SCRIPT_FILE)


def script_headers(length: int) -> list[tuple[str, str]]:
    return [
        ("Content-Type", "application/javascript; charset=utf-8"),
        ("Content-Length", str(length)),
        ("Cache-Control", "no-cache"),
        ("X-Content-Type-Options", "nosniff"),
    ]
