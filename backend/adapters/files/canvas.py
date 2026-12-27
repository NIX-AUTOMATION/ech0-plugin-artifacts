"""The canvas request file: what the agent asked the panel to show, in `canvas.json` (the panel is another process and
asks every few seconds). Moved from `features/show/handler.py` as it was."""

from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path


def pedir_mostrar(path: Path, name: str) -> None:
    path = Path(path)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}.{secrets.token_hex(4)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps({"show": name, "at": time.time()}) + "\n")
    os.replace(tmp, path)


def leer_mostrar(path: Path) -> dict:
    """Lo último que pidió enseñar el agente, o {}."""
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("show"), str):
        return {}
    return {"show": data["show"], "at": float(data.get("at") or 0)}
