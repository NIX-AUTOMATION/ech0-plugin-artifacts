"""The artifacts panel's rules (2.6.0): what an artifact may ask in its artifact.json `panel`, what the person granted,
and what applies. Pure: no I/O, only the standard library.

The request (artifact.json `panel`) is a closed list:

    {"wants": [...], "tools": [...], "hosts": [...], "suggest": true}

- `wants`: some of WANTS, each once;
- `tools`: at most TOOLS_MAX exposed tool names (`<plugin>__<tool>` or a bare one), each once;
- `hosts`: at most HOSTS_MAX exact internet names (port 443 only: no scheme, port, path, wildcard or IP), each once;
- `suggest`: whether it may fill the person's message box (never send).

Writing the request grants nothing: the agent's artifact tools may write it. Only the person's own click grants
(features/panel: `panel.grant`, `panel.revoke`). What applies is the grant ∩ the request of now (`effective`): a request
that narrows applies at once; one that widens waits (`more`), and the tab says so.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping

WANTS = ("conversation.read", "topic.read", "agent.status", "files.read")
TOOLS_MAX = 16
HOSTS_MAX = 8
KEYS = ("wants", "tools", "hosts", "suggest")
# An exposed tool's name as the hub lists it: `<plugin>__<tool>` (a plugin's name, then its tool's), or a bare one.
TOOL = re.compile(r"^(?:[a-z0-9][a-z0-9._-]{0,63}__)?[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
# The hub's own tools are never a panel's: they search and run every other.
HUB_TOOLS = frozenset({"tools_search", "tools_run", "tools_connect", "tools_favorite"})
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
HOST = re.compile(rf"^(?:{_LABEL}\.)+[a-z]{{2,63}}\Z")
HOST_MAX = 253
# Names that never leave this computer or its network: a panel's internet is the internet.
LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa", ".test", ".invalid", ".example")

# The methods a tab may call through the bridge that reach ECH0 (panel.call), and what each needs.
METHODS = {
    "conversation.messages": ("wants", "conversation.read"),
    "topic.get": ("wants", "topic.read"),
    "agent.status": ("wants", "agent.status"),
    "files.list": ("wants", "files.read"),
    "files.get": ("wants", "files.read"),
    "tools.run": ("tools", None),
    "chat.suggest": ("suggest", None),
}
# The live notices a tab hears, and what each needs (None: every tab in the panel hears it).
NOTICES = {
    "conversation": "conversation.read",
    "topic": "topic.read",
    "files": "files.read",
    "agent": "agent.status",
    "theme": None,
    "visible": None,
}
# What `panel.revoke` takes off: everything, one want, one tool, one host, or the message box.
SCOPE = re.compile(r"^(?:all|suggest|conversation\.read|topic\.read|agent\.status|files\.read|tool:.{1,130}|host:.{1,253})\Z")


def empty() -> dict:
    return {"wants": [], "tools": [], "hosts": [], "suggest": False}


def _host_error(host: object) -> str | None:
    if not isinstance(host, str) or not host or len(host) > HOST_MAX or not HOST.match(host):
        return "a host is an exact internet name in lower case, like api.example.com (no scheme, port or path)"
    if host.endswith(LOCAL_SUFFIXES) or host in ("localhost",):
        return "a host is on the internet, not on this computer or its network"
    return None


def _list_error(value: object, what: str, most: int, check) -> str | None:
    if not isinstance(value, list) or len(value) > most:
        return f"panel.{what} is a list of at most {most}"
    if len(set(map(str, value))) != len(value):
        return f"panel.{what} names each one once"
    for item in value:
        error = check(item)
        if error:
            return f"panel.{what}: {error}"
    return None


def _tool_error(name: object) -> str | None:
    if not isinstance(name, str) or len(name) > 130 or not TOOL.match(name):
        return "a tool is named as the tools list names it, like odoo__sale_orders_search"
    if name in HUB_TOOLS or name.split("__")[-1] in HUB_TOOLS:
        return "the tools that find and run every other tool are not a panel's"
    return None


def request_error(value: object) -> str | None:
    """Why `value` is not a valid artifact.json `panel`, or None. Never raises."""
    if not isinstance(value, dict):
        return "panel must be an object"
    unknown = sorted(set(value) - set(KEYS))
    if unknown:
        return f"unknown panel keys: {', '.join(str(k) for k in unknown)[:120]}"
    if "wants" in value:
        error = _list_error(value["wants"], "wants", len(WANTS),
                            lambda w: None if w in WANTS else f"one of {', '.join(WANTS)}")
        if error:
            return error
    if "tools" in value:
        error = _list_error(value["tools"], "tools", TOOLS_MAX, _tool_error)
        if error:
            return error
    if "hosts" in value:
        error = _list_error(value["hosts"], "hosts", HOSTS_MAX, _host_error)
        if error:
            return error
    if "suggest" in value and not isinstance(value["suggest"], bool):
        return "panel.suggest must be true or false"
    return None


def canonical(value: object) -> dict:
    """A request (or a grant) in one form: each list sorted, each key there. Anything that is not a valid request is
    the empty one (a broken artifact.json asks for nothing)."""
    if value is None or request_error(value) is not None:
        return empty()
    return {"wants": sorted(value.get("wants") or []), "tools": sorted(value.get("tools") or []),
            "hosts": sorted(value.get("hosts") or []), "suggest": value.get("suggest") is True}


def is_empty(value: Mapping) -> bool:
    c = canonical(value)
    return not (c["wants"] or c["tools"] or c["hosts"] or c["suggest"])


def digest(name: str, request: object) -> str:
    """The SHA-256 of `name` and the canonical request, canonical JSON (as rules.run_keys_digest): what a grant was
    given for."""
    blob = json.dumps({"name": name, "panel": canonical(request)}, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True)
    return hashlib.sha256(blob.encode()).hexdigest()


def subset(inner: object, outer: object) -> bool:
    """Whether everything `inner` holds is in `outer`."""
    a, b = canonical(inner), canonical(outer)
    return (set(a["wants"]) <= set(b["wants"]) and set(a["tools"]) <= set(b["tools"])
            and set(a["hosts"]) <= set(b["hosts"]) and (not a["suggest"] or b["suggest"]))


def effective(granted: object, request: object) -> dict:
    """What applies: the grant ∩ the request of now."""
    g, r = canonical(granted), canonical(request)
    return {"wants": [w for w in r["wants"] if w in g["wants"]], "tools": [t for t in r["tools"] if t in g["tools"]],
            "hosts": [h for h in r["hosts"] if h in g["hosts"]], "suggest": g["suggest"] and r["suggest"]}


def missing(granted: object, request: object) -> dict:
    """What the request asks that the grant does not hold."""
    g, r = canonical(granted), canonical(request)
    return {"wants": [w for w in r["wants"] if w not in g["wants"]],
            "tools": [t for t in r["tools"] if t not in g["tools"]],
            "hosts": [h for h in r["hosts"] if h not in g["hosts"]], "suggest": r["suggest"] and not g["suggest"]}


def wants_more(name: str, record: Mapping | None, request: object) -> bool:
    """Whether the tab says «Pide más permisos»: the request changed since the person answered it, and it now asks
    something the grant does not hold. An unchanged request the person answered (even «Abrir sin permisos») never
    asks again."""
    if record is None:
        return False
    return record.get("digest") != digest(name, request) and not subset(request, record.get("granted"))


def revoked(granted: object, scope: str) -> dict:
    """The grant with `scope` taken off (SCOPE)."""
    g = canonical(granted)
    if scope == "all":
        return empty()
    if scope == "suggest":
        return {**g, "suggest": False}
    if scope.startswith("tool:"):
        return {**g, "tools": [t for t in g["tools"] if t != scope[5:]]}
    if scope.startswith("host:"):
        return {**g, "hosts": [h for h in g["hosts"] if h != scope[5:]]}
    return {**g, "wants": [w for w in g["wants"] if w != scope]}


def covers(effective_: Mapping, method: str, arguments: Mapping | None = None) -> bool:
    """Whether what applies lets a tab call `method` (with `arguments`: a tool's name)."""
    need = METHODS.get(method)
    if need is None:
        return False
    key, value = need
    e = canonical(effective_)
    if key == "wants":
        return value in e["wants"]
    if key == "suggest":
        return e["suggest"]
    name = (arguments or {}).get("name")
    return isinstance(name, str) and name in e["tools"]


def hears(effective_: Mapping, notice: str) -> bool:
    """Whether a tab with `effective_` hears the live notice `notice`."""
    if notice not in NOTICES:
        return False
    need = NOTICES[notice]
    return need is None or need in canonical(effective_)["wants"]


def arguments_digest(arguments: object) -> str:
    """The SHA-256 of a tool call's arguments, canonical JSON: what a ticket is bound to."""
    blob = json.dumps(arguments if arguments is not None else {}, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True)
    return hashlib.sha256(blob.encode()).hexdigest()
