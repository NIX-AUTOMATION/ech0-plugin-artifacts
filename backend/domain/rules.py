"""Artifacts' rules: what makes a name, a path, a port, a manifest or a file acceptable. Pure: no I/O, only the
standard library.

Moved from `store.py` as they were; `store.py` imports them again under the same names, so what read
`store.RESERVED` or called `store.slug_error` still does. Each rule is the one `store` applies inside its
operations, and the one the panel and the tools show a person.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shlex
from collections.abc import Callable, Container, Mapping
from os.path import isabs, normpath
from pathlib import PurePath

from . import actions as action_rules
from . import graphite as graphite_rules
from . import panel as panel_rules

SLUG = re.compile(r"^(?!.*--)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
NOMBRE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")

# Labels no artifact can take: ECH0's own names and the ones a user could
# mistake for ECH0's (the bridge answers them with its reserved page).
RESERVED = frozenset({
    "www", "mcp", "api", "app", "apps", "panel", "admin", "auth", "login", "oauth", "account",
    "mail", "cdn", "static", "assets", "dl", "status", "docs", "help", "ws", "ech0", "echo",
    "nix", "localhost", "local", "lan", "s", "p",
})

RUNTIMES = ("static", "node", "python")
MODES = ("always", "on_demand")
# `panel` (2.6.0): what the artifact asks to use beside the chat (domain/panel.py). Writing it grants nothing, so the
# agent's artifact tools may write it; only the person's own click grants (features/panel). `graphite` (2.12.0): the
# artifact's switch for ECH0's Graphite (domain/graphite.py); it grants nothing either.
_MANIFEST_KEYS = {"name", "title", "runtime", "entry", "start", "port", "mode", "cwd", "strip_prefix", "panel", "actions",
                  "graphite"}
# How an artifact runs as an app. apps.AppManager runs a manifest's `start`, so
# these keys are privileged: a write adds, changes or removes one only with
# `allow_run_keys=True`, which only apps.py (serve, the panel's app routes)
# and the migration pass. The agent's artifact tools (lienzo.py) never do.
# A manifest on disk that is not valid counts as one with no run keys, so
# no write turns it into a valid one that keeps a run key. Older versions
# let the agent write them: migration v2 strips every run key no app
# vouches for before apps.AppManager trusts any (artifact_migration.py).
RUN_KEYS = ("start", "port", "mode", "cwd", "strip_prefix")
RUN_KEYS_REFUSED = ("an artifact's run keys (start, port, mode, cwd, strip_prefix) are not written through "
                    "artifact.json: use `serve` to run, change or remove an app")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

TITLE_MAX = 80
START_MAX = 32
MESSAGE_MAX = 200

PATH_CHARS_MAX = 200
PATH_DEPTH_MAX = 8
PORT_MIN, PORT_MAX = 1024, 65535
CWD_CHARS_MAX = 1024
HISTORY_MAX = 100

# The built-in viewer (bridge.serve_viewer, S-037): a folder artifact with
# neither an HTML entry nor a way to run shows one main file. A closed
# table, suffix → (kind, Content-Type): an HTML file is never in it, so the
# viewer never renders a page inline; Markdown and code go as plain text.
_PLAIN = "text/plain; charset=utf-8"
VIEWER_TYPES = {
    ".png": ("image", "image/png"),
    ".jpg": ("image", "image/jpeg"),
    ".jpeg": ("image", "image/jpeg"),
    ".gif": ("image", "image/gif"),
    ".webp": ("image", "image/webp"),
    ".avif": ("image", "image/avif"),
    ".svg": ("image", "image/svg+xml"),
    ".mp4": ("video", "video/mp4"),
    ".webm": ("video", "video/webm"),
    ".pdf": ("pdf", "application/pdf"),
    ".md": ("markdown", _PLAIN),
    ".markdown": ("markdown", _PLAIN),
    **{suffix: ("text", _PLAIN) for suffix in (".txt", ".csv", ".json", ".log", ".xml", ".yaml", ".yml", ".toml",
                                               ".py", ".js", ".mjs", ".ts", ".css", ".sh", ".sql")},
}
# The order the top level's files are picked in, by kind.
VIEWER_KINDS = ("markdown", "pdf", "image", "video", "text")


def _title_error(title) -> str | None:
    if not isinstance(title, str) or not 1 <= len(title) <= TITLE_MAX or _CONTROL.search(title):
        return f"the title must be 1 to {TITLE_MAX} characters, with no control characters"
    return None


def path_error(path) -> str | None:
    """Why `path` is not a file path inside an artifact, or None.

    Relative, forward slashes only, no empty part and no part starting with
    a dot: that covers `..`, `.git` (in any case) and every hidden file."""
    if not isinstance(path, str) or not path:
        return "a path must be a non-empty string"
    if len(path) > PATH_CHARS_MAX:
        return f"a path has at most {PATH_CHARS_MAX} characters"
    if "\x00" in path or "\\" in path:
        return "a path cannot hold NUL or a backslash"
    if path.startswith("/"):
        return "a path must be relative to the artifact"
    parts = path.split("/")
    if len(parts) > PATH_DEPTH_MAX:
        return f"a path has at most {PATH_DEPTH_MAX} levels"
    for part in parts:
        if not part:
            return "a path cannot have an empty part"
        if part.startswith("."):
            return "a path cannot have a part that starts with a dot"
    return None


def port_error(port) -> str | None:
    """Why `port` is not an app's port, or None: a whole number from
    PORT_MIN to PORT_MAX (a bool is 0 or 1, under PORT_MIN)."""
    if not isinstance(port, int) or not PORT_MIN <= port <= PORT_MAX:
        return f"port must be a whole number from {PORT_MIN} to {PORT_MAX}"
    return None


def cwd_error(cwd) -> str | None:
    """Why `cwd` is not where an artifact's app runs, or None: a relative
    path `path_error` accepts (inside the folder), or an absolute path that
    is already normalized, with no control character, at most
    CWD_CHARS_MAX characters (a pointer's folder elsewhere)."""
    if isinstance(cwd, str) and cwd and isabs(cwd):
        if len(cwd) <= CWD_CHARS_MAX and not _CONTROL.search(cwd) and normpath(cwd) == cwd:
            return None
    elif path_error(cwd) is None:
        return None
    return "cwd must be a relative path inside the artifact or a normalized absolute path"


def manifest_error(data, slug: str) -> str | None:
    """Why `data` is not a valid manifest for `slug`, or None. Never raises."""
    if not isinstance(data, dict):
        return "the manifest must be a JSON object"
    unknown = sorted(set(data) - _MANIFEST_KEYS)
    if unknown:
        return f"unknown manifest keys: {', '.join(str(k) for k in unknown)[:120]}"
    if data.get("name") != slug:
        return "the manifest name must be the folder's name"
    error = _title_error(data.get("title"))
    if error:
        return error
    if "runtime" in data and data["runtime"] not in RUNTIMES:
        return f"runtime must be one of {', '.join(RUNTIMES)}"
    if "entry" in data and path_error(data["entry"]):
        return "entry must be a relative path inside the artifact"
    if "start" in data:
        start = data["start"]
        if (not isinstance(start, list) or not 1 <= len(start) <= START_MAX
                or not all(isinstance(s, str) and s for s in start)):
            return f"start must be a list of 1 to {START_MAX} non-empty strings"
    if "port" in data and port_error(data["port"]):
        return port_error(data["port"])
    if "mode" in data and data["mode"] not in MODES:
        return f"mode must be one of {', '.join(MODES)}"
    if "cwd" in data and cwd_error(data["cwd"]):
        return cwd_error(data["cwd"])
    if "strip_prefix" in data and not isinstance(data["strip_prefix"], bool):
        return "strip_prefix must be true or false"
    if "panel" in data:
        error = panel_rules.request_error(data["panel"])
        if error:
            return error
    if "actions" in data:
        error = action_rules.actions_error(data["actions"])
        if error:
            return error
    if "graphite" in data:
        error = graphite_rules.choice_error(data["graphite"])
        if error:
            return error
    return None


def start_from_command(command: str) -> list[str]:
    """A shell command line as a manifest `start`: its words when
    `shlex.join` gives the line back exactly and they are at most
    START_MAX, else `["sh", "-c", command]` (so `$PORT`, pipes and quotes
    keep working). `command_of` is its inverse."""
    try:
        words = shlex.split(command)
    except ValueError:
        words = []
    if words and len(words) <= START_MAX and shlex.join(words) == command:
        return words
    return ["sh", "-c", command]


def command_of(start: list[str]) -> str:
    """The shell command line of a manifest `start`: the line of an
    `["sh", "-c", line]` that `start_from_command(line)` made, else the
    words joined with `shlex.join`. `command_of(start_from_command(c)) == c`
    for every non-empty `c`."""
    if len(start) == 3 and start[:2] == ["sh", "-c"] and start_from_command(start[2]) == start:
        return start[2]
    return shlex.join(start)


def flat_cap(owner: str) -> int:
    """The longest artifact name of the account `owner` (its slug): the flat
    name `<owner>--<name>` is one DNS label, at most 63 characters."""
    return 63 - len(owner) - 2


def slug_error(slug, owner: str | None = None) -> str | None:
    """Why `slug` cannot name a new artifact, or None. With `owner` (the
    account's slug), a name over `flat_cap(owner)` is refused too; without
    one there is no cap beyond SLUG's 63."""
    if not isinstance(slug, str) or not SLUG.match(slug):
        return ("the name must be lowercase letters, digits and single hyphens, "
                "1 to 63 characters, not starting or ending with a hyphen")
    if slug in RESERVED:
        return f"the name '{slug}' is reserved"
    if owner is not None and len(slug) > flat_cap(owner):
        return (f"the name is too long: at most {flat_cap(owner)} characters, so that "
                f"{owner}--<name> fits one 63-character web address label")
    return None


def viewer_kind(name: str) -> str | None:
    """The viewer's kind of a file named `name` (VIEWER_TYPES, any case), or None."""
    found = VIEWER_TYPES.get(PurePath(name).suffix.lower())
    return found[0] if found else None


# ── new: what the use cases decide ──────────────────────────────────────────


def loose_file_showable(suffix: str, visibles: Container[str]) -> bool:
    """The canvas takes a loose file when its suffix, in any case, is one it shows (`loose_files.VISIBLES`)."""
    return suffix.lower() in visibles


def addressable(slug: object, is_folder: Callable[[], bool]) -> bool:
    """A name the panel's present and visibility routes accept: a valid slug that names a folder artifact.
    `is_folder` is asked only for a valid slug."""
    return not slug_error(slug) and is_folder()


# ── running a folder artifact: its power mode and the keeper's timing ───────────────────────────────────────
# Moved from runs.py and features/power_modes as they were, the constants and the digest; new, the small rules
# the keeper and the manager decided inline, named: when a mode may start anything, how long a crashed `always`
# artifact waits, when it gives up, when it counts as stable, when an `on_demand` one is idle, who may wake it.

# The run keys an approval covers (power.py), with the name.
POWER_KEYS = ("start", "cwd", "port", "strip_prefix", "mode")


def run_keys_digest(name: str, manifest: dict) -> str:
    """The SHA-256 of `name` and the manifest's POWER_KEYS (an absent key is
    null), canonical JSON: what an approval of its power mode covers."""
    keys = {k: manifest.get(k) for k in POWER_KEYS}
    blob = json.dumps({"name": name, "keys": keys}, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(blob.encode()).hexdigest()


# How often the keeper looks at the apps.
TICK = 5.0
IDLE_STOP = 900.0
BACKOFF_BASE = 2.0
BACKOFF_MAX = 300.0
STABLE_UP = 120.0
CRASH_LIMIT = 5
# How long an app the keeper started reads "starting" while it is not
# listening yet.
STARTING_MAX = 120.0
VISITOR_COOLDOWN = 60.0
VISITOR_RUNNING_MAX = 2
DIGEST = re.compile(r"[0-9a-f]{64}")


def power_refusal(vetted: bool, name, manifest, approved) -> str | None:
    """Why the power mode of `name` (its manifest, already read) may not start it, or None: the run keys not
    vetted, no app, no explicit `start` (a start deduced from its files never qualifies, ech0#101), no
    mode, or run keys that are not the approved ones (`approved`, the digest the owner's approvals hold, or None)."""
    if not vetted:
        return "not vetted"
    if manifest is None:
        return "no app"
    if "start" not in manifest:
        return "no start"
    if manifest.get("mode") not in MODES:
        return "no mode"
    if not isinstance(approved, str) or not hmac.compare_digest(approved, run_keys_digest(name, manifest)):
        return "not approved"
    return None


def backoff(base: float, crashes: int) -> float:
    """The wait before restarting an `always` artifact after its `crashes`-th end in a row: `base` doubling, up to BACKOFF_MAX."""
    return min(base * 2 ** (crashes - 1), BACKOFF_MAX)


def gave_up(crashes: int) -> bool:
    """Whether one more end in a row makes it failed: past CRASH_LIMIT."""
    return crashes > CRASH_LIMIT


def is_stable(now: float, up_since: float) -> bool:
    """Whether it has been up long enough (STABLE_UP) for its count of ends in a row to go back to zero."""
    return now - up_since >= STABLE_UP


def is_idle(open_connections: int, now: float, last: float, idle_stop: float) -> bool:
    """Whether an `on_demand` artifact is idle: no connection open and nothing seen for `idle_stop` seconds."""
    return not (open_connections > 0 or now - last < idle_stop)


def is_waiting(now: float, due: float | None, delay: Callable[[], float]) -> bool:
    """Whether a crashed `always` artifact still waits: it ended at `due` and its `delay()` has not passed (asked only once it ended)."""
    return due is not None and now < due + delay()


def may_wake(mode: str | None, visitor: bool) -> bool:
    """Whether an open may start it: some approved mode; a visitor only an `on_demand` one."""
    return not (mode is None or (visitor and mode != "on_demand"))


def in_cooldown(now: float, last_visitor_start: float) -> bool:
    """Whether a visitor started it less than VISITOR_COOLDOWN seconds ago."""
    return now - last_visitor_start < VISITOR_COOLDOWN


def visitors_full(running: int) -> bool:
    """Whether VISITOR_RUNNING_MAX artifacts a visitor started are running already."""
    return running >= VISITOR_RUNNING_MAX


def is_starting(clock: Callable[[], float], launched: float | None) -> bool:
    """Whether the keeper launched it less than STARTING_MAX seconds ago (it reads "starting" while it does not listen);
    the clock is read only once it launched it."""
    return launched is not None and clock() - launched < STARTING_MAX


# The environment a running artifact is given: what the system needs, never the panel's own (a key, a token, the
# variables of a Claude Code session). The values come from the panel's environment; ECH0's own (`PORT`, `HOST`,
# `BASE_PATH`) are added over them (`child_environment`). Nothing an artifact names is here: an artifact's own settings
# belong to its configuration (the code-vs-data work), not to this list.
CHILD_ENV = frozenset({
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "TMPDIR", "TERM", "TZ",
    # Windows: a child does not start without its system folders, and npm and node look for these
    "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "USERPROFILE", "USERNAME",
    "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
    "COMMONPROGRAMFILES", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS",
    # the network as the Mac reaches it: a proxy and its exceptions (CHILD_PROXY_ENV), and a custom CA. Without them an
    # artifact on a proxied network, or behind a company CA, loses the network with no error saying why.
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS",
    # toolchains that are found by these rather than by PATH alone
    "NVM_DIR", "JAVA_HOME",
})
# A proxy URL may carry a user and password before its host: such a value is the owner's secret and stays
# with the panel (`child_environment`); one without them goes, in either case of its name, as tools read both.
CHILD_PROXY_ENV = frozenset({"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
                             "http_proxy", "https_proxy", "all_proxy", "no_proxy"})
CHILD_ENV = CHILD_ENV | CHILD_PROXY_ENV
CHILD_ENV_PREFIXES = ("LC_",)  # the locale's categories
# The ssh-agent's socket. It is a path, not a secret, but whoever holds it signs with every key the agent holds, so it
# goes back only to the owner's own approved artifacts (git and ssh in the `claude` that virtual-space starts), never
# to one the store installed (`child_environment`'s `agent_socket`).
AGENT_SOCKET = "SSH_AUTH_SOCK"


def child_environment(parent: Mapping[str, str], given: Mapping[str, str], *, agent_socket: bool = False) -> dict[str, str]:
    """What a running artifact's process is told: the variables of `parent` that CHILD_ENV names (or that start with
    CHILD_ENV_PREFIXES), and AGENT_SOCKET when `agent_socket` (the owner's own artifact, started by an approved door),
    in `parent`'s order, then `given` (ECH0's own for the child) over them. A proxy whose URL carries a user and
    password stays behind (CHILD_PROXY_ENV). Nothing else of the parent goes: with ECH0
    started from a shell, `ANTHROPIC_API_KEY`, `AWS_SECRET_ACCESS_KEY` or `GITHUB_TOKEN` stayed with the panel."""
    env = {k: v for k, v in parent.items()
           if (k in CHILD_ENV and not (k in CHILD_PROXY_ENV and "@" in v)) or k.startswith(CHILD_ENV_PREFIXES)
           or (agent_socket and k == AGENT_SOCKET)}
    env.update(given)
    return env


# ── the loose files the canvas takes ────────────────────────────────────────
# What is served and with which type. What is not here is not served: a loose binary in the folder is not an
# artifact.
TIPOS = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".pdf": "application/pdf",
}

# The ones the canvas opens by itself. The rest are listed but open in a tab.
VISIBLES = {".html", ".htm", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf"}

# An agent writes an artifact. Served from the panel's origin it could call its API with the viewer's cookie; the
# sandbox takes its origin away (it becomes opaque) and with it the cookie and access to the panel's DOM.
SANDBOX = "sandbox allow-scripts allow-forms allow-popups allow-modals allow-downloads"


# The port the edge (adapters/proxy.py) serves the artifacts on, on this computer: 8767, or what the base gives in
# `ECH0_BRIDGE_PORT` (SEAMS.md 2.5: a set on other ports must never print, serve or reach 8767). Every address this
# plugin prints (`<slug>.localhost:<port>`, the apps' `local_url`, the LAN's) follows it.
EDGE_PORT_DEFAULT = 8767
EDGE_PORT_ENV = "ECH0_BRIDGE_PORT"


def edge_port_from(environ: Mapping[str, str]) -> int:
    """The edge's port named by `environ` (`ECH0_BRIDGE_PORT`, 1-65535), else 8767."""
    raw = str(environ.get(EDGE_PORT_ENV, "") or "").strip()
    return int(raw) if raw.isdigit() and 0 < int(raw) < 65536 else EDGE_PORT_DEFAULT


EDGE_PORT = edge_port_from(os.environ)
_bound_edge_port: int | None = None


def edge_port() -> int:
    """The port every address this plugin prints names: the edge's bound port once it listens (with
    `ECH0_BRIDGE_PORT=0` the system picks one, never 8767), else EDGE_PORT."""
    return _bound_edge_port or EDGE_PORT


def edge_bound(port: int | None) -> None:
    """The edge listens on `port` (None: it stopped)."""
    global _bound_edge_port
    _bound_edge_port = int(port) if port else None

# The Host the router sends a web request with (the tunnel's; `<user>--<slug>.<domain>` travels in `x-ech0-host`).
# `.invalid` is never a real name (RFC 2606), so no browser page has it as its origin. Copied from
# capabilities/network/tunnel.py: Entrada keeps the same constant.
ROUTER_HOST = "router.ech0.invalid"


# ── the owner's sessions across subdomains ──────────────────────────────────
SESSION_SECONDS = 30 * 24 * 3600


# The owner's artifact session cookie on an artifact's own host (features/owner_handoff).
OWNER_COOKIE = "__Host-ech0_owner"
# Where a hand-off lands on the artifact's host: at most this many characters.
HANDOFF_PATH_MAX = 1024
_HANDOFF_PATH = re.compile(r"^/(?![/\\])[\x21-\x5b\x5d-\x7e]*\Z")


def handoff_path(path) -> str:
    """Where the hand-off lands on the artifact's host: one leading `/`
    (never `//` or `/\\`), printable ASCII without a space or a backslash,
    at most HANDOFF_PATH_MAX characters. Anything else lands on `/`."""
    if isinstance(path, str) and len(path) <= HANDOFF_PATH_MAX and _HANDOFF_PATH.match(path):
        return path
    return "/"


def flat_parts(web_zone) -> tuple[str, str] | None:
    """(user, domain) of the web zone `<user>.<domain>` (the account's
    hostname), or None when it has no such two parts."""
    if not isinstance(web_zone, str):
        return None
    user, dot, domain = web_zone.lower().partition(".")
    if not user or not dot or not domain:
        return None
    return user, domain


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()
