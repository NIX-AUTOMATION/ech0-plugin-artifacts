"""Artefactos' tests: the API 4 runtime from the repo's sdk/python and the plugin's own `backend` package, inside the
fences the repository's root conftest.py kept (fences.py): no wildcard listener, no real keychain, no hooks."""

import os
import socket
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
SDK = PLUGIN.parents[1] / "sdk" / "python"
TESTS = Path(__file__).resolve().parent
for folder in (SDK, PLUGIN, TESTS, TESTS / "ported"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

# No test ever writes into this computer's real keychain, and no test runs the person's hooks: every process a test
# starts inherits both.
os.environ["ECH0_SECRET_STORE"] = "file"
os.environ["ECH0_HOOKS"] = "off"

from fences import OpensTheDesktop, WildcardBind, is_wildcard, opens_the_desktop  # noqa: E402


@pytest.fixture(autouse=True)
def no_wildcard_bind(monkeypatch):
    """No test opens a real listener on every interface: that would serve the test's store to anyone on the network
    while it runs. A wildcard bind of an IPv4 or IPv6 socket raises WildcardBind instead, and is recorded in the list
    this fixture returns. Loopback stands in."""
    refused = []
    real = socket.socket.bind

    def bind(self, address):
        if (self.family in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple)
                and address and is_wildcard(address[0])):
            refused.append(address)
            raise WildcardBind(f"a test asked to listen on every interface: {address!r}")
        return real(self, address)

    monkeypatch.setattr(socket.socket, "bind", bind)
    return refused


@pytest.fixture(autouse=True)
def no_desktop(monkeypatch):
    """No test opens a window on the person's screen (SEAMS.md 16:41): `ECH0_NO_DESKTOP=1` for this process and every
    process a test starts (the plugin answers as if shown and shows nothing), and every way to start a program that
    shows something (`subprocess.run`, `Popen` and what is built on them, `os.system`, `os.posix_spawn`,
    `webbrowser`) raises OpensTheDesktop instead. Every module shares the one `subprocess` and `os`, so this reaches
    the plugin as the harness loads it too. tests/test_fences.py fails when any part of it is missing."""
    import subprocess
    import webbrowser

    monkeypatch.setenv("ECH0_NO_DESKTOP", "1")
    real_run, real_popen = subprocess.run, subprocess.Popen

    def refuse(args):
        if opens_the_desktop(args):
            raise OpensTheDesktop(f"a test tried to open the desktop: {args!r}")

    def run(args, *a, **k):
        refuse(args)
        return real_run(args, *a, **k)

    class Popen(real_popen):  # type: ignore[misc, valid-type]
        def __init__(self, args, *a, **k):
            refuse(args)
            super().__init__(args, *a, **k)

    def system(command):
        refuse(command)
        return real_system(command)

    def spawn(real):
        def wrapped(path, argv, *a, **k):
            refuse([path, *list(argv)[1:]])
            refuse(list(argv))
            return real(path, argv, *a, **k)
        return wrapped

    def browser(*_a, **_k):
        raise OpensTheDesktop("a test tried to open a browser window")

    real_system = os.system
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(subprocess, "Popen", Popen)
    monkeypatch.setattr(os, "system", system)
    for name in ("posix_spawn", "posix_spawnp"):
        if hasattr(os, name):
            monkeypatch.setattr(os, name, spawn(getattr(os, name)))
    for name in ("open", "open_new", "open_new_tab"):
        monkeypatch.setattr(webbrowser, name, browser)
