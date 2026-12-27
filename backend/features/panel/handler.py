"""panel: what an artifact open beside the chat may see and use (2.6.0), and the person's permissions for it.

The artifact asks in its artifact.json `panel` (domain/panel.py); asking grants nothing. The person answers in the chat
(agent's screen), and only their own click writes a permission (`panel.grant`, `panel.revoke`): the requester the
principal door says is the owner with `click: true`, never through Orbit, never an agent or a plugin
(docs/plugin-api.md, «Whose word is believed»). What applies is the grant ∩ the request of now.

A tab never calls ECH0 itself: the chat page relays its requests (one port per tab, a closed list of methods, the
artifact's name from the port's binding) as `panel.call {name, subject, method, arguments}`. Each call is checked
against what applies now and answered with `{"result": ...}` or `{"kind": "not_granted" | "refused" | "unavailable" |
"invalid"}`. What a call reads, it reads with a requester lowered to the artifact's own
(`{"who": "agent", "via": "artifact", "artifact": name}`), never the owner's: memory and Chat answer it as they
answer any agent.

Acting (2.7.0): a tool is run by its name through nix.mcp@2 `hub.run`, as the agent «Artefacto · <title>» (the hub's
log and Actividad say so; the owner's switches, the plan and the hooks decide it as for any agent). A tool the hub
says only reads runs at once. Any other answers `{"needs_click": {"ticket", "words"}}`: the chat page draws the
question outside the frame, and only the person's click there (`panel.confirm {ticket}`, owner + click, never Orbit,
an agent or a plugin) runs it, once, within TICKET_S seconds, bound to the artifact, the tool and the SHA-256 of its
arguments. `chat.suggest` gives back the text for the message box (the page fills it; nothing here sends).
"""

from __future__ import annotations

import base64
import copy
import json
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ech0_plugin.errors import CallError, Invalid, Refused, Unavailable
from ech0_plugin.platform import door, live

from ...adapters.git import folders
from ...domain import panel as rules

MEMORY = ("nix.memory", 1)
CHAT = ("nix.chat", 1)
MCP = ("nix.mcp", 2)
ARTIFACTS = "nix.artifacts"
CHANGED = "panel.changed"
MESSAGES_MOST = 50
FILES_MOST = 50
STEPS_MOST = 8
FILE_MOST = 4 * 1024 * 1024
CALL_TIMEOUT_S = 20.0
NOT_YOURS = "solo tú das o quitas estos permisos, desde tu pantalla de ECH0"
TICKET_S = 120.0  # a question about a tool that acts holds this long, once
TICKETS_MOST = 32  # questions waiting at once (the oldest gives way)
SEARCH_MOST = 20  # the hub's own most (nix-mcp domain/search.py RESULTS_MOST)
READS_ONLY = "reads only"  # what the hub's search says of a tool whose readOnlyHint holds (nix-mcp hub `_kind`)
SUGGEST_MOST = 4000
RESULT_MOST = 200_000
DETAIL_MOST = 300
AGENT_MOST = 120
# What a suggested text never carries: control characters (but a new line or a tab) and the bidirectional overrides.
_HIDDEN = {chr(c) for c in range(32) if chr(c) not in "\n\t"} | {"\x7f"} | \
    {chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A))}


class PanelService:
    """The panel's operations over the artifacts folder (`root()`), the permissions file (`grants`) and the context
    (`ctx`: who asks, the calls to memory and Chat, the live channel)."""

    def __init__(self, ctx: Any, root: Callable[[], Path], grants: Any, log: Callable[[str], None] = lambda m: None,
                 clock: Callable[[], float] = time.time, monotonic: Callable[[], float] = time.monotonic) -> None:
        self.ctx = ctx
        self.root = root
        self.grants = grants
        self.log = log
        self.clock = clock
        self.monotonic = monotonic
        self._tickets: dict[str, dict] = {}
        self._lock = threading.Lock()

    # ── who asks ───────────────────────────────────────────────────────────────────────────────────────────────────
    def _asked(self) -> dict:
        return door.asked_by(self.ctx)

    def _person_clicked(self) -> None:
        """Only the person, by their own click at a screen of theirs (never Orbit, an agent or a plugin)."""
        who = self._asked()
        if who.get("who") != "owner" or who.get("click") is not True or who.get("via") == "orbit":
            raise Refused(NOT_YOURS)

    def _person(self) -> None:
        """The person's screen (the chat page relays every tab's call): never Orbit, an agent or a plugin."""
        who = self._asked()
        if who.get("who") != "owner" or who.get("via") == "orbit":
            raise Refused("solo la pantalla del chat habla por un artefacto abierto junto a él")

    # ── what the artifact asks ─────────────────────────────────────────────────────────────────────────────────────
    def _manifest(self, name: object) -> dict:
        if not isinstance(name, str) or not folders.is_folder(self.root(), name):
            raise LookupError("no existe ese artifact")
        manifest, _error = folders.read_manifest(Path(self.root()) / name)
        return manifest or {}

    def _state(self, name: str) -> tuple[dict, dict, dict | None]:
        """(manifest, the request of now, the record), the artifact being there."""
        manifest = self._manifest(name)
        return manifest, rules.canonical(manifest.get("panel")), self.grants.get(name)

    def applies(self, name: str) -> dict | None:
        """What applies now for `name` (the grant ∩ the request), or None when nothing does: the edge's question
        (a page with any permission is served with the package CSP and its named hosts)."""
        try:
            _manifest, request, record = self._state(name)
        except LookupError:
            return None
        found = rules.effective(record["granted"] if record else None, request)
        return None if rules.is_empty(found) else found

    def describe(self, name: str) -> dict:
        manifest, request, record = self._state(name)
        granted = record["granted"] if record else None
        found = rules.effective(granted, request)
        return {"name": name, "title": str(manifest.get("title") or name),
                "asks": None if rules.is_empty(request) else request,
                "granted": granted, "effective": found, "answered": record is not None,
                "more": rules.missing(granted, request) if rules.wants_more(name, record, request) else None,
                "at": record["at"] if record else None}

    # ── the operations ─────────────────────────────────────────────────────────────────────────────────────────────
    def grants_get(self, name: object = None) -> dict:
        """With `name`: what it asks, what the person granted, what applies and whether it asks more. Without: every
        artifact the person answered, with what applies (the list's «Puede ver este chat»)."""
        if name is not None and name != "":
            return self.describe(str(name))
        rows = {}
        for one in sorted(self.grants.load()):
            try:
                found = self.describe(one)
            except LookupError:
                continue
            rows[one] = {"effective": found["effective"], "more": found["more"] is not None}
        return {"grants": rows}

    def grant(self, name: object = "", granted: object = None) -> dict:
        """The person allows `granted` (within what the artifact asks now): empty is «Abrir sin permisos», kept so
        the same request is not asked again."""
        self._person_clicked()
        _manifest, request, _record = self._state(str(name))
        if rules.is_empty(request):
            raise Invalid("este artefacto no pide permisos")
        if granted is None:
            granted = rules.empty()
        if rules.request_error(granted) is not None or not rules.subset(granted, request):
            raise Invalid("solo se puede permitir lo que el artefacto pide")
        self.grants.put(str(name), rules.digest(str(name), request), rules.canonical(granted), self.clock())
        self._said(str(name), "permissions given" if not rules.is_empty(granted) else "opened without permissions")
        return self.describe(str(name))

    def revoke(self, name: object = "", scope: object = "all") -> dict:
        """The person takes `scope` off (everything, one permission, one tool, one host). The record stays, with the
        request it answered: the same request is not asked again."""
        self._person_clicked()
        scope = "all" if scope in (None, "") else scope
        if not isinstance(scope, str) or not rules.SCOPE.match(scope):
            raise Invalid("scope is all, one permission, tool:<name>, host:<name> or suggest")
        _manifest, _request, record = self._state(str(name))
        if record is not None:
            self.grants.put(str(name), record["digest"], rules.revoked(record["granted"], scope), self.clock())
            self._said(str(name), f"permission taken off ({scope[:40]})")
        return self.describe(str(name))

    def call(self, name: object = "", method: object = "", arguments: object = None, subject: object = None) -> dict:
        """A tab's request, relayed by the chat page: answered only within what applies now."""
        self._person()
        if method not in rules.METHODS:
            raise Invalid("method is one of " + ", ".join(rules.METHODS))
        if arguments is not None and not isinstance(arguments, dict):
            raise Invalid("arguments is an object")
        if subject is not None and not isinstance(subject, str):
            raise Invalid("subject is text")
        arguments = arguments or {}
        try:
            found = self.describe(str(name))
        except LookupError:
            return {"kind": "invalid", "message": "no existe ese artifact"}
        if not rules.covers(found["effective"], method, arguments):
            return {"kind": "not_granted"}
        lowered = {"who": "agent", "via": "artifact", "artifact": str(name)}
        try:
            return self._answer(str(name), found, method, arguments, subject or None, lowered)
        except Refused:
            return {"kind": "refused"}
        except Invalid:
            return {"kind": "invalid"}
        except (Unavailable, CallError):
            return {"kind": "unavailable"}

    # ── each method ────────────────────────────────────────────────────────────────────────────────────────────────
    def _ask(self, contract: tuple[str, int], operation: str, arguments: dict, lowered: dict) -> Any:
        return self.ctx.call(*contract, operation, arguments, requester=lowered, timeout=CALL_TIMEOUT_S)

    def _answer(self, name: str, found: dict, method: str, arguments: dict, subject: str | None,
                lowered: dict) -> dict:
        if method == "conversation.messages":
            return {"result": self._messages(arguments, subject, lowered)}
        if method == "topic.get":
            return {"result": self._topic(subject, lowered)}
        if method == "agent.status":
            return {"result": self._agent(lowered)}
        if method == "files.list":
            return {"result": self._files(lowered)}
        if method == "files.get":
            return self._file(arguments, lowered)
        return self._more(name, found, method, arguments, lowered)

    def _more(self, name: str, found: dict, method: str, arguments: dict, lowered: dict) -> dict:
        """The methods that act: a tool (`tools.run`) and the message box (`chat.suggest`)."""
        if method == "chat.suggest":
            return {"result": {"text": _suggested(arguments.get("text"))}}
        if method == "tools.run":
            return self._tool(name, found, arguments)
        return {"kind": "invalid"}

    # ── tools: run when they only read, asked when they act ────────────────────────────────────────────────────────
    @staticmethod
    def _as_agent(name: str, title: str) -> dict:
        """Who a tool runs for: the artifact, as the agent «Artefacto · <title>» (never the owner)."""
        return {"who": "agent", "via": "artifact", "artifact": name,
                "agent": " ".join(f"Artefacto · {title}".split())[:AGENT_MOST]}

    def _tool(self, name: str, found: dict, arguments: dict) -> dict:
        tool = arguments.get("name")
        given = arguments.get("arguments")
        given = {} if given is None else given
        if not isinstance(tool, str) or not isinstance(given, dict):
            raise Invalid("tools.run takes {name, arguments}")
        agent = self._as_agent(name, found["title"])
        card = self._card(tool, agent)
        if card is None:
            return {"kind": "unavailable"}
        if card.get("kind") == READS_ONLY:
            return self._run(tool, given, agent)
        return {"needs_click": {"ticket": self._ticket(name, tool, given),
                                "words": _words(found["title"], tool, card, given)}}

    def _card(self, tool: str, agent: dict) -> dict | None:
        """The hub's card of `tool` as this artifact's agent finds it (its name, title and whether it only reads), or
        None when the hub does not offer it to it (switched off, gone, or no hub)."""
        found = self.ctx.call(*MCP, "hub.search", {"query": tool.replace("__", " ").replace("_", " "),
                                                   "limit": SEARCH_MOST}, requester=agent, timeout=CALL_TIMEOUT_S)
        rows = found.get("tools") if isinstance(found, dict) else None
        return next((t for t in rows if isinstance(t, dict) and t.get("name") == tool), None) \
            if isinstance(rows, list) else None

    def _run(self, tool: str, given: dict, agent: dict) -> dict:
        answer = self.ctx.call(*MCP, "hub.run", {"name": tool, "arguments": given}, requester=agent,
                               timeout=CALL_TIMEOUT_S)
        if not isinstance(answer, dict):
            return {"kind": "unavailable"}
        if answer.get("refused"):
            return {"kind": "refused"}
        return {"result": {"text": str(answer.get("text") or "")[:RESULT_MOST], "is_error": answer.get("is_error") is True}}

    def _ticket(self, name: str, tool: str, given: dict) -> str:
        now = self.monotonic()
        ticket = secrets.token_urlsafe(24)
        with self._lock:
            self._tickets = {k: v for k, v in self._tickets.items() if v["until"] > now}
            while len(self._tickets) >= TICKETS_MOST:
                self._tickets.pop(min(self._tickets, key=lambda k: self._tickets[k]["until"]))
            self._tickets[ticket] = {"name": name, "tool": tool, "arguments": copy.deepcopy(given),
                                     "sha": rules.arguments_digest(given), "until": now + TICKET_S}
        return ticket

    def confirm(self, ticket: object = "") -> dict:
        """The person's click on the question the chat page drew outside the frame: the tool runs, once, as it was
        asked (the same artifact, tool and arguments), if what applies still lets the artifact use it."""
        self._person_clicked()
        with self._lock:
            held = self._tickets.pop(ticket, None) if isinstance(ticket, str) else None
        if held is None or held["until"] <= self.monotonic() or rules.arguments_digest(held["arguments"]) != held["sha"]:
            return {"kind": "refused", "message": "expired"}
        try:
            found = self.describe(held["name"])
        except LookupError:
            return {"kind": "invalid"}
        if not rules.covers(found["effective"], "tools.run", {"name": held["tool"]}):
            return {"kind": "not_granted"}
        self.log(f"{held['name'][:80]}: {held['tool'][:80]} runs after the person's click")
        try:
            return self._run(held["tool"], held["arguments"], self._as_agent(held["name"], found["title"]))
        except Refused:
            return {"kind": "refused"}
        except Invalid:
            return {"kind": "invalid"}
        except (Unavailable, CallError):
            return {"kind": "unavailable"}

    def _messages(self, arguments: dict, subject: str | None, lowered: dict) -> list[dict]:
        limit = arguments.get("limit", 20)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MESSAGES_MOST:
            raise Invalid(f"limit is 1 to {MESSAGES_MOST}")
        page = self._ask(MEMORY, "events.list", {"subject": subject, "limit": limit}, lowered)
        events = page.get("events") if isinstance(page, dict) else None
        out = []
        for e in events if isinstance(events, list) else []:
            if not isinstance(e, dict) or e.get("kind") != "message" or e.get("actor") not in ("user", "agent"):
                continue
            out.append({"who": "person" if e["actor"] == "user" else "agent", "text": str(e.get("text") or ""),
                        "at": e.get("at")})
        return out[-limit:]

    def _topic(self, subject: str | None, lowered: dict) -> dict:
        if not subject:
            return {"title": None, "chapters": []}
        rows = self._ask(MEMORY, "subjects.list", {"limit": 500}, lowered)
        title = next((str(s.get("title") or subject) for s in rows if isinstance(s, dict) and s.get("slug") == subject),
                     None) if isinstance(rows, list) else None
        chapters = self._ask(MEMORY, "chapters.list", {"subject": subject, "limit": 200}, lowered)
        return {"title": title, "chapters": [{"title": str(c.get("title") or ""), "at": c.get("started_at")}
                                             for c in chapters if isinstance(c, dict)]
                if isinstance(chapters, list) else []}

    def _agent(self, lowered: dict) -> dict:
        settings = self._ask(CHAT, "settings.get", {}, lowered)
        running = settings.get("running") if isinstance(settings, dict) else None
        if not isinstance(running, dict) or not isinstance(running.get("id"), str):
            return {"working": False, "steps": []}
        turn = self._ask(CHAT, "turn.get", {"id": running["id"]}, lowered)
        steps = turn.get("steps") if isinstance(turn, dict) else None
        return {"working": not (isinstance(turn, dict) and turn.get("done") is True),
                "steps": [{"kind": str(s.get("kind") or ""), "detail": str(s.get("detail") or "")}
                          for s in (steps if isinstance(steps, list) else [])[-STEPS_MOST:] if isinstance(s, dict)]}

    def _files(self, lowered: dict) -> list[dict]:
        page = self._ask(CHAT, "files.list", {"limit": FILES_MOST}, lowered)
        rows = page.get("files") if isinstance(page, dict) else None
        return [{"id": str(f.get("id") or ""), "name": str(f.get("name") or ""),
                 "type": str(f.get("media_type") or ""), "size": f.get("size"), "at": f.get("sent_at"),
                 "readable": f.get("readable") is not False}
                for f in (rows if isinstance(rows, list) else []) if isinstance(f, dict)]

    def _file(self, arguments: dict, lowered: dict) -> dict:
        fid = arguments.get("id")
        if not isinstance(fid, str) or not fid or len(fid) > 120:
            raise Invalid("id is a file's id")
        got = self._ask(CHAT, "file.get", {"id": fid}, lowered)
        data, kind, file_name = _file_parts(got)
        if data is None:
            return {"kind": "unavailable"}
        if len(data) > FILE_MOST:
            return {"kind": "refused", "message": "too_large"}
        return {"result": {"name": file_name, "type": kind, "base64": base64.b64encode(data).decode("ascii")}}

    # ── what is said ───────────────────────────────────────────────────────────────────────────────────────────────
    def _said(self, name: str, what: str) -> None:
        self.log(f"{name[:80]}: {what}")
        live.push(self.ctx, ARTIFACTS, CHANGED, name)

    def forget(self, name: str) -> None:
        """ArtifactDeleted: its permissions go with it."""
        self.grants.drop([name])

    def table(self) -> dict:
        return {"panel.grants.get": self.grants_get, "panel.grant": self.grant, "panel.revoke": self.revoke,
                "panel.call": self.call, "panel.confirm": self.confirm}


def _suggested(text: object) -> str:
    """The text a tab suggests for the message box: words only, without control characters, at most SUGGEST_MOST."""
    if not isinstance(text, str) or not text.strip():
        raise Invalid("chat.suggest takes {text}")
    return "".join(c for c in text if c not in _HIDDEN)[:SUGGEST_MOST]


def _detail(given: dict) -> str:
    """A tool's arguments as one short line the person reads before the click («to: ana@… · amount: 640»)."""
    parts = []
    for key, value in given.items():
        shown = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        parts.append(f"{key}: {' '.join(str(shown).split())}")
    line = " · ".join(parts)
    line = "".join(c for c in line if c not in _HIDDEN)
    return line if len(line) <= DETAIL_MOST else line[: DETAIL_MOST - 1] + "…"


def _words(title: str, tool: str, card: dict, given: dict) -> dict:
    """What the question says: ECH0's own words (the artifact's name and the tool's), what it is asked with, and what
    the hub says the tool does. Nothing the artifact wrote heads it."""
    shown = " ".join(str(card.get("title") or tool).split())[:80]
    deletes = card.get("kind") == "may change or delete something"
    return {"es": f"«{title}» quiere usar «{shown}»", "en": f"«{title}» wants to use «{shown}»",
            "tool": tool, "detail": _detail(given),
            "may": {"es": "Puede cambiar o borrar algo" if deletes else "Cambia algo",
                    "en": "It may change or delete something" if deletes else "It changes something"}}


def _file_parts(got: Any) -> tuple[bytes | None, str, str]:
    """(bytes, type, name) of a file answer between plugins: the SDK's File, or its `$file` form."""
    if hasattr(got, "data") and isinstance(getattr(got, "data"), (bytes, bytearray)):
        return bytes(got.data), str(getattr(got, "type", "") or "application/octet-stream"), \
            str(getattr(got, "name", "") or "file")
    inner = got.get("$file") if isinstance(got, dict) else None
    if isinstance(inner, dict) and isinstance(inner.get("base64"), str):
        try:
            data = base64.b64decode(inner["base64"], validate=True)
        except ValueError:
            return None, "", ""
        return data, str(inner.get("type") or inner.get("mime") or "application/octet-stream"), \
            str(inner.get("name") or "file")
    return None, "", ""
