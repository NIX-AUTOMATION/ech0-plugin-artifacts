"""The child process an artifact runs as: a free port, spawning with a log, waiting for the port, and where an app that
listens on a Unix socket instead of a port is reached (`ServedSocket`).

Technical only. The program, its folder, its port and the environment it is told are the caller's (the
whole environment: nothing of this process's own is added), and the child gets a process group of its own
(and no console window on Windows), so killing it (processes.kill_tree) reaches `npm` and `node`, not only the shell.
"""

from __future__ import annotations

import socket
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ech0_plugin.platform import processes as procesos


@dataclass(frozen=True)
class ServedSocket:
    """An app reached on a Unix socket, not a port: its
    `path`, and `peer_ok(pid, uid)`, whether the process that accepted a connection there may be talked to. Whoever
    connects reads the peer first and sends nothing unless it passes: a link at that path can name another socket."""

    path: str
    peer_ok: Callable[[int, int], bool]


def free_port() -> int:
    """A port nobody listens on now, asked of the system."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# On native Windows the line runs in PowerShell, the shell the AI is told it has there; `$PORT` and `$BASE_PATH` are
# made PowerShell variables first, so the line an app's manifest keeps means the same as in a Mac's shell.
WINDOWS_SHELL = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"]
WINDOWS_PRELUDE = "$PORT = $env:PORT; $BASE_PATH = $env:BASE_PATH; "


def spawn(command: str, cwd: str, log_path: Path, env: dict[str, str]) -> subprocess.Popen:
    """Run `command` in a shell, in `cwd`, with exactly the environment `env`; its output goes to `log_path`
    (rewritten). stdin is closed. On Windows the shell is PowerShell (`WINDOWS_SHELL`)."""
    windows = procesos.windows()
    log = open(log_path, "wb")
    try:
        return subprocess.Popen(
            [*WINDOWS_SHELL, WINDOWS_PRELUDE + command] if windows else command, shell=not windows, cwd=cwd, env=env,
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            # Grupo propio (y sin ventana de consola en Windows): asi
            # `_matar` alcanza a npm y a node, no solo al shell.
            **procesos.child_options(),
        )
    finally:
        log.close()


def wait_listening(port: int, seconds: float, process_of: Callable[[], subprocess.Popen | None],
                   listening: Callable[[int], bool]) -> None:
    """Wait up to `seconds` for `port` to answer, giving up early when the process is gone or has ended."""
    limite = time.monotonic() + seconds
    while time.monotonic() < limite:
        proceso = process_of()
        if proceso is None or proceso.poll() is not None or listening(port):
            return
        time.sleep(0.2)
