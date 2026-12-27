"""The fences every artifacts test runs inside, carried from the repository's root conftest.py (which will not exist
after the cutover, SEAMS.md 13:53): no test listens on every interface, and no test touches the real keychain or the
person's hooks.

`WildcardBind` is raised by a wildcard bind (not an OSError, so no retry loop in the code under test swallows it)."""

from __future__ import annotations

import ipaddress
import socket


class WildcardBind(RuntimeError):
    """A test asked to listen on every interface."""


def is_wildcard(host) -> bool:
    """Whether `host` (a bind address) means every interface: "", "<any>", an unspecified IPv4 or IPv6 address in any
    spelling, or legacy IPv4 text that inet_aton reads as 0.0.0.0 ("0", "0.0")."""
    if not isinstance(host, str):
        return False
    if host in ("", "<any>"):
        return True
    try:
        address = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        address = None
    if address is not None and address.is_unspecified:
        return True
    try:
        return socket.inet_aton(host) == b"\0\0\0\0"
    except OSError:
        return False


class OpensTheDesktop(RuntimeError):
    """A test reached a command that opens a window on the person's screen (Finder, Explorer, a desktop opener, a
    browser, AppleScript): SEAMS.md 16:41. Not an OSError, so no retry loop in the code under test swallows it."""


def opens_the_desktop(args) -> bool:
    """Whether a subprocess argv (a list, or one shell line) starts a program that shows something on the desktop:
    the runtime's own rule (`ech0_plugin.platform.desktop.shows_something`), never a copy of its list."""
    from ech0_plugin.platform import desktop

    try:
        return desktop.shows_something(args)
    except (TypeError, ValueError):
        return False
