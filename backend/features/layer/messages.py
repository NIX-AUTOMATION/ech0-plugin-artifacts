"""What a page sends the layer, parsed and bounded: its report, the next command it asks for, a follow, the presenter,
a command's result and an ask. Anything malformed is refused, never guessed. handler.py keeps exporting every name.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata

from .headers import tag


# A report's body cap, in bytes.
REPORT_MAX = 8192


URL_MAX = 2048
TITLE_MAX = 300
VIEW_ID = re.compile(r"[A-Za-z0-9_-]{22}")


# A poll's body cap and an answer's body cap, in bytes.
NEXT_MAX = 1024
RESULT_MAX = 262144
# The caps of a snapshot: its text, a label (and a kind, a field or an
# action name), a field's value, and the items of each list.
TEXT_MAX = 4000
LABEL_MAX = 100
VALUE_MAX = 200
ITEMS_MAX = 50
# A page's error text, in an answer.
ERROR_MAX = 300
COMMAND_ID = re.compile(r"[A-Za-z0-9_-]{22}")
# The closed list of commands a view runs.
KINDS = ("see", "do")
# "do": the closed list of what it does, the lists its refs name, where a
# scroll goes, the field kinds that take text, and the cap of that text.
OPS = ("click", "type", "scroll", "go", "action")


DIRECTIONS = ("up", "down", "top", "bottom")


TYPE_MAX = 1000
# An element's ref: `s<see tag>.[canvas.]<list>.<index>` (a tag of 1 to 9
# ASCII digits, an index of 1 or 2, no leading zero); the page in the
# canvas as a whole is `s<see tag>.canvas` (scroll only).
REF = re.compile(r"s([1-9][0-9]{0,8})\.(canvas\.)?(button|field|link|action)\.(0|[1-9][0-9]?)")
CANVAS_REF = re.compile(r"s([1-9][0-9]{0,8})\.canvas")
TAG_MAX = 999999999


SCROLL_DIGITS = 4


def same_origin(headers, scheme: str, host: str) -> bool:
    """Whether a report comes from the page's own origin: exactly one
    `Sec-Fetch-Site: same-origin` and one `Origin` equal to
    `<scheme>://<host>`."""
    sites = [v for n, v in headers if n.lower() == "sec-fetch-site"]
    origins = [v for n, v in headers if n.lower() == "origin"]
    return sites == ["same-origin"] and origins == [f"{scheme}://{host}"]


def parse_report(body: bytes, log=lambda m: None) -> dict | None:
    """A report in the closed schema, or None (a body that is not JSON is
    told to `log`):

    {"v": 1, "view": 22 base64url characters, "url": text up to 2048,
    "title": text up to 300, "visible": bool, "focused": bool,
    "frame": null or {"url", "title", "visible"} (optional),
    "leave": true (optional), "scroll": a finite number from 0 to 1, never
    a bool nor negative zero, rounded to SCROLL_DIGITS (optional)}. No other
    key, and no other type."""
    if len(body) > REPORT_MAX:
        return None
    try:
        data = json.loads(body)
    except (ValueError, RecursionError) as err:
        log(f"the ECH0 layer refused a report that is not JSON: {err}")
        return None
    if not isinstance(data, dict):
        return None
    required = {"v", "view", "url", "title", "visible", "focused"}
    if not required <= data.keys() <= required | {"frame", "leave", "scroll"}:
        return None
    if type(data["v"]) is not int or data["v"] != 1:
        return None
    if not isinstance(data["view"], str) or not VIEW_ID.fullmatch(data["view"]):
        return None
    if not _page(data, focused=True):
        return None
    frame = data.get("frame")
    if frame is not None and not (isinstance(frame, dict) and frame.keys() == {"url", "title", "visible"}
                                  and _page(frame, focused=False)):
        return None
    if "leave" in data and data["leave"] is not True:
        return None
    if "scroll" in data:
        if not _share(data["scroll"]):
            return None
        data["scroll"] = round(data["scroll"], SCROLL_DIGITS)
    return data


def _share(value: object) -> bool:
    """A scroll share: an int or a float (never a bool) from 0 to 1 (so
    never NaN nor infinite), and not negative zero."""
    if type(value) not in (int, float):
        return False
    return 0 <= value <= 1 and math.copysign(1.0, value) > 0


def _page(data: dict, focused: bool) -> bool:
    if not (isinstance(data["url"], str) and len(data["url"]) <= URL_MAX):
        return False
    if not (isinstance(data["title"], str) and len(data["title"]) <= TITLE_MAX):
        return False
    flags = ("visible", "focused") if focused else ("visible",)
    return all(data[flag] is True or data[flag] is False for flag in flags)


# ── the down channel: a poll, an answer, and what the agent reads ──────────


def _json(body: bytes, cap: int, what: str, log) -> object | None:
    """`body` read as JSON, or None: over `cap` bytes, or not JSON (told to
    `log`)."""
    if len(body) > cap:
        return None
    try:
        return json.loads(body)
    except (ValueError, RecursionError) as err:
        log(f"the ECH0 layer refused {what} that is not JSON: {err}")
        return None


def parse_next(body: bytes, log=lambda m: None) -> str | None:
    """A poll's view id, or None: the body must be exactly {"v": 1,
    "view": 22 base64url characters}, at most NEXT_MAX bytes."""
    data = _json(body, NEXT_MAX, "a poll", log)
    if type(data) is not dict or data.keys() != {"v", "view"}:
        return None
    if type(data["v"]) is not int or data["v"] != 1:
        return None
    if type(data["view"]) is not str or not VIEW_ID.fullmatch(data["view"]):
        return None
    return data["view"]


def parse_follow(body: bytes, log=lambda m: None) -> tuple[str, int] | None:
    """A follow's (view id, since), or None: the body must be exactly
    {"v": 1, "view": 22 base64url characters, "since": an int from 0 to
    TAG_MAX (never a bool)}, at most NEXT_MAX bytes."""
    data = _json(body, NEXT_MAX, "a follow", log)
    if type(data) is not dict or data.keys() != {"v", "view", "since"}:
        return None
    if type(data["v"]) is not int or data["v"] != 1:
        return None
    if type(data["view"]) is not str or not VIEW_ID.fullmatch(data["view"]):
        return None
    if type(data["since"]) is not int or not 0 <= data["since"] <= TAG_MAX:
        return None
    return data["view"], data["since"]


def parse_presenter(data: object) -> bool | str:
    """The owner's presenter switch, exactly {"on": true|false}: the bool, or
    the text of why not."""
    if type(data) is not dict or data.keys() != {"on"}:
        return "present takes exactly: on"
    if data["on"] is not True and data["on"] is not False:
        return "on must be true or false"
    return data["on"]


def clean(text: str, keep_lf: bool = False) -> str:
    """`text` without any character whose Unicode category starts with C
    (controls, format characters such as U+202E, U+200B, U+FEFF and U+00AD,
    private use, surrogates, unassigned), LF kept only when `keep_lf`."""
    return "".join(c for c in text if (keep_lf and c == "\n") or unicodedata.category(c)[0] != "C")


class _Cut:
    """Whether a snapshot was cut while it was read."""

    def __init__(self) -> None:
        self.cut = False

    def text(self, value: object, cap: int, keep_lf: bool = False) -> str:
        if type(value) is not str:
            raise _Refused
        value = clean(value, keep_lf)
        if len(value) > cap:
            self.cut = True
            value = value[:cap]
        return value

    def optional(self, value: object, cap: int) -> str | None:
        return None if value is None else self.text(value, cap)

    def items(self, value: object, keys: set[str], read) -> list[dict]:
        if type(value) is not list:
            raise _Refused
        if len(value) > ITEMS_MAX:
            self.cut = True
            value = value[:ITEMS_MAX]
        out = []
        for item in value:
            if type(item) is not dict or item.keys() != keys:
                raise _Refused
            out.append(read(item))
        return out


class _Refused(Exception):
    """A snapshot outside its schema (caught in `parse_result`)."""


def _flag(value: object) -> bool:
    if value is True or value is False:
        return value
    raise _Refused


SNAPSHOT_KEYS = {"title", "url", "text", "buttons", "fields", "links", "actions", "truncated"}


def _snapshot(data: object, top: bool) -> dict:
    """A snapshot in the closed schema, cleaned and cut to the caps; raises
    _Refused. `frame` only at the top level (a snapshot or None)."""
    keys = SNAPSHOT_KEYS | ({"frame"} if top else set())
    if type(data) is not dict or data.keys() != keys:
        raise _Refused
    cut = _Cut()
    out = {
        "title": cut.text(data["title"], TITLE_MAX),
        "url": cut.text(data["url"], URL_MAX),
        "text": cut.text(data["text"], TEXT_MAX, keep_lf=True),
        "buttons": cut.items(data["buttons"], {"label", "disabled"}, lambda i: {
            "label": cut.text(i["label"], LABEL_MAX), "disabled": _flag(i["disabled"])}),
        "fields": cut.items(data["fields"], {"label", "kind", "field", "value"}, lambda i: {
            "label": cut.text(i["label"], LABEL_MAX), "kind": cut.text(i["kind"], LABEL_MAX),
            "field": cut.optional(i["field"], LABEL_MAX), "value": cut.optional(i["value"], VALUE_MAX)}),
        "links": cut.items(data["links"], {"label", "href"}, lambda i: {
            "label": cut.text(i["label"], LABEL_MAX), "href": cut.text(i["href"], URL_MAX)}),
        "actions": cut.items(data["actions"], {"action", "label"}, lambda i: {
            "action": cut.text(i["action"], LABEL_MAX), "label": cut.text(i["label"], LABEL_MAX)}),
    }
    out["truncated"] = _flag(data["truncated"]) or cut.cut
    if top:
        out["frame"] = None if data["frame"] is None else _snapshot(data["frame"], top=False)
    return out


ANSWERS = ("see", "error", "done")


def parse_result(body: bytes, log=lambda m: None) -> dict | None:
    """A view's answer, or None: at most RESULT_MAX bytes, exactly {"v": 1,
    "view", "id"} plus one of "see" (a snapshot), "error" (text, cut to
    ERROR_MAX) or "done" (true, and nothing else: a "do" was done). A
    snapshot's keys and types are exact (a wrong type, a missing or an
    unknown key refuses the whole answer); every text is `clean`ed (LF kept
    only in `text`), and a text or a list over its cap is cut, not refused,
    and sets `truncated`."""
    data = _json(body, RESULT_MAX, "an answer", log)
    if type(data) is not dict or len(data.keys() & set(ANSWERS)) != 1 \
            or data.keys() - set(ANSWERS) != {"v", "view", "id"}:
        return None
    if type(data["v"]) is not int or data["v"] != 1:
        return None
    if type(data["view"]) is not str or not VIEW_ID.fullmatch(data["view"]):
        return None
    if type(data["id"]) is not str or not COMMAND_ID.fullmatch(data["id"]):
        return None
    out = {"v": 1, "view": data["view"], "id": data["id"]}
    if "done" in data:
        if data["done"] is not True:
            return None
        out["done"] = True
        return out
    try:
        if "see" in data:
            out["see"] = _snapshot(data["see"], top=True)
        else:
            out["error"] = _Cut().text(data["error"], ERROR_MAX)
    except _Refused:
        log("the ECH0 layer refused an answer outside its schema")
        return None
    return out


# ── the agent's ask: see, or do from a closed list ─────────────────────────

# Each op's keys besides `kind` and `op`: (required, optional).
ASK_KEYS = {
    "click": ({"ref"}, set()),
    "type": ({"ref", "text"}, {"enter"}),
    "scroll": ({"to"}, {"ref"}),
    "go": ({"url"}, set()),
    "action": ({"name"}, {"canvas"}),
}


def _read_ref(value: object, whole_canvas: bool) -> dict | None:
    """A ref as {"tag", "canvas", "list", "index"}, or None. `whole_canvas`
    also takes `s<tag>.canvas` (the canvas page itself: list and index
    None)."""
    if type(value) is not str:
        return None
    element = REF.fullmatch(value)
    if element:
        return {"tag": int(element.group(1)), "canvas": element.group(2) is not None, "list": element.group(3),
                "index": int(element.group(4))}
    page = CANVAS_REF.fullmatch(value) if whole_canvas else None
    if page:
        return {"tag": int(page.group(1)), "canvas": True, "list": None, "index": None}
    return None


def _is_flag(value: object) -> bool:
    return value is True or value is False


def parse_ask(data: object) -> dict | str:
    """The agent's ask (control.py `POST /vcp/ask`) in its closed schema, or
    the text of why not. Exact key sets and exact types:

    see `{"kind": "see"}`; click `{kind, op, ref}`; type `{kind, op, ref,
    text, enter?}` (a field's ref; `text` `clean`ed, LF kept, at most
    TYPE_MAX characters); scroll `{kind, op, to, ref?}` (`to` one of
    DIRECTIONS; the ref may be `s<tag>.canvas`); go `{kind, op, url}` (text
    of at most URL_MAX); action `{kind, op, name, canvas?}` (`name` `clean`ed,
    1 to LABEL_MAX characters). A ref is `REF` (or `CANVAS_REF` for scroll),
    read whole; `enter` and `canvas` are true or false.

    A do comes back as {"kind": "do", "op", "tag", "canvas", "list",
    "index"} plus its own values (`text` and `enter` for type, `to`, `url`,
    `name`); `tag` is None when it names no ref."""
    if type(data) is not dict:
        return "an ask is a JSON object"
    kind = data.get("kind")
    if type(kind) is not str or kind not in KINDS:
        return "not a command of the ECH0 layer"
    if kind == "see":
        return {"kind": "see"} if data.keys() == {"kind"} else "see takes no other key"
    op = data.get("op")
    if type(op) is not str or op not in OPS:
        return f"op must be one of {', '.join(OPS)}"
    required, optional = ASK_KEYS[op]
    given = data.keys() - {"kind", "op"}
    if not required <= given <= required | optional:
        wanted = sorted(required) + [f"{k} (optional)" for k in sorted(optional)]
        return f"{op} takes exactly: {', '.join(wanted)}"
    out = {"kind": "do", "op": op, "tag": None, "canvas": False, "list": None, "index": None}
    if "ref" in data:
        ref = _read_ref(data["ref"], whole_canvas=op == "scroll")
        if ref is None:
            return "ref must be a ref from the last see"
        if op == "type" and ref["list"] != "field":
            return "type takes a field's ref"
        out.update(ref)
    if op == "type":
        if type(data["text"]) is not str:
            return "text must be text"
        text = clean(data["text"], keep_lf=True)
        if len(text) > TYPE_MAX:
            return f"text is over {TYPE_MAX} characters"
        enter = data.get("enter", False)
        if not _is_flag(enter):
            return "enter must be true or false"
        out.update(text=text, enter=enter)
    elif op == "scroll":
        if type(data["to"]) is not str or data["to"] not in DIRECTIONS:
            return f"to must be one of {', '.join(DIRECTIONS)}"
        out["to"] = data["to"]
    elif op == "go":
        if type(data["url"]) is not str or len(data["url"]) > URL_MAX:
            return f"url must be text of at most {URL_MAX} characters"
        out["url"] = data["url"]
    elif op == "action":
        if type(data["name"]) is not str:
            return "name must be text"
        name = clean(data["name"])
        if not 1 <= len(name) <= LABEL_MAX:
            return f"name must be 1 to {LABEL_MAX} characters"
        canvas = data.get("canvas", False)
        if not _is_flag(canvas):
            return "canvas must be true or false"
        out.update(name=name, canvas=canvas)
    return out
