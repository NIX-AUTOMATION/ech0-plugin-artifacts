"""The thread the keeper's loop runs in. Moved from `features/power_modes/handler.py` (`start_keeper`) as it was."""

from __future__ import annotations

import threading


def start(run, stop, name: str) -> None:
    threading.Thread(target=run, args=(stop,), daemon=True, name=name).start()
