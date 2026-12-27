"""How the layer reads and amends an answer's headers and body: the MIME type and its charset (parse_mime), the
encoding tag and where the layer goes in (inject), which requests are documents, Vary, and the Content-Security-Policy
amendment. handler.py keeps exporting every name.
"""

from __future__ import annotations

import html
import re


# The byte order marks, which win over any label (WHATWG "decode").
BOMS = (
    (b"\xef\xbb\xbf", "ascii"),
    (b"\xff\xfe", "utf-16-le"),
    (b"\xfe\xff", "utf-16-be"),
)
# The WHATWG labels of the encodings that are not ASCII-compatible. Every
# other label (or none) is read as ASCII-compatible: the tag is plain ASCII.
LABELS = {
    "csunicode": "utf-16-le",
    "iso-10646-ucs-2": "utf-16-le",
    "ucs-2": "utf-16-le",
    "unicode": "utf-16-le",
    "unicodefeff": "utf-16-le",
    "utf-16": "utf-16-le",
    "utf-16le": "utf-16-le",
    "unicodefffe": "utf-16-be",
    "utf-16be": "utf-16-be",
    "csiso2022jp": "iso-2022-jp",
    "iso-2022-jp": "iso-2022-jp",
}
# ISO-2022-JP: back to its ASCII state first (ESC ( B), wherever the page left it.
ISO_2022_JP_ASCII = b"\x1b(B"
# The whitespace HTTP allows around a parameter (OWS: space and tab).
OWS = " \t"


# HTTP whitespace (tab, LF, CR, space), what the MIME type parser trims.
HTTP_SPACE = "\t\n\r "
# ASCII whitespace (tab, LF, form feed, CR, space), what an encoding label
# is trimmed of before it is looked up.
ASCII_SPACE = "\t\n\f\r "
_HTTP_TOKEN = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
_QUOTED_TOKEN = re.compile(r"[\t\x20-\x7e\x80-\xff]*")


def _quoted_string(value: str, position: int) -> tuple[str, int]:
    """Fetch's "collect an HTTP quoted string" with extract-value, from the
    opening quote at `position`: (the unescaped value, the position after
    it). An unterminated quote runs to the end; a trailing backslash is
    kept."""
    out = []
    position += 1
    while True:
        start = position
        while position < len(value) and value[position] not in '"\\':
            position += 1
        out.append(value[start:position])
        if position >= len(value):
            break
        mark = value[position]
        position += 1
        if mark == "\\":
            if position >= len(value):
                out.append("\\")
                break
            out.append(value[position])
            position += 1
        else:
            break
    return "".join(out), position


def _ascii_lower(text: str) -> str:
    """`text` with only A to Z lowercased (WHATWG "ASCII lowercase"); any
    other code point, U+212A KELVIN SIGN included, stays as it is."""
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in text)


def parse_mime(value: str | None) -> tuple[str, dict[str, str]] | None:
    """A Content-Type value read by WHATWG "parse a MIME type": (the
    lowercased essence `type/subtype`, {parameter name: value}), or None
    (failure).

    HTTP whitespace (tab, LF, CR, space) is trimmed around the value and
    after the subtype; type and subtype are HTTP tokens. Parameter names
    are ASCII-lowercased and not trimmed on the right; a quoted value is
    unescaped (backslash escapes, a trailing backslash kept) and the text
    after its closing quote up to the next `;` is dropped; an unquoted
    value is trimmed on the right and skipped when empty. A parameter is
    kept when its name is a token and its value holds only quoted-string
    token characters, and the first of a name wins. One more rule, closed:
    a comma outside quotes is a failure (a browser splits the header on it
    first)."""
    if value is None:
        return None
    text = value.strip(HTTP_SPACE)
    slash = text.find("/")
    if slash < 0 or not _HTTP_TOKEN.fullmatch(text[:slash]):
        return None
    position = slash + 1
    end = text.find(";", position)
    end = len(text) if end < 0 else end
    subtype = text[position:end].rstrip(HTTP_SPACE)
    if not _HTTP_TOKEN.fullmatch(subtype):
        return None
    params: dict[str, str] = {}
    unquoted: list[str] = []
    position = end
    while position < len(text):
        position += 1
        while position < len(text) and text[position] in HTTP_SPACE:
            position += 1
        start = position
        while position < len(text) and text[position] not in ";=":
            position += 1
        name = _ascii_lower(text[start:position])
        unquoted.append(name)
        if position < len(text):
            if text[position] == ";":
                continue
            position += 1
        if position >= len(text):
            break
        start = position
        if text[position] == '"':
            param, position = _quoted_string(text, position)
            start = position
            while position < len(text) and text[position] != ";":
                position += 1
            unquoted.append(text[start:position])
        else:
            while position < len(text) and text[position] != ";":
                position += 1
            param = text[start:position].rstrip(HTTP_SPACE)
            unquoted.append(param)
            if not param:
                continue
        if _HTTP_TOKEN.fullmatch(name) and _QUOTED_TOKEN.fullmatch(param) and name not in params:
            params[name] = param
    if any("," in part for part in unquoted):
        return None
    return f"{text[:slash].lower()}/{subtype.lower()}", params


def charset_of(content_type: str | None) -> str | None:
    """The `charset` parameter of a Content-Type value as `parse_mime`
    reads it (the first one wins, a quoted value unescaped), trimmed of
    ASCII whitespace (tab, LF, form feed, CR, space) and lowercased; None
    when there is none or the parser refuses the value."""
    parsed = parse_mime(content_type)
    if parsed is None or "charset" not in parsed[1]:
        return None
    return parsed[1]["charset"].strip(ASCII_SPACE).lower()


def tag_encoding(body: bytes, content_type: str | None) -> str:
    """How the tag is encoded for `body`: "utf-16-le", "utf-16-be",
    "iso-2022-jp" or "ascii". The BOM wins, then the Content-Type charset."""
    for bom, encoding in BOMS:
        if body.startswith(bom):
            return encoding
    return LABELS.get(charset_of(content_type) or "", "ascii")


def tag(script_url: str, panel_origins, nonce: str | None = None, role: str | None = None) -> str:
    """The one tag, every value escaped for an attribute."""
    attrs = [f'src="{html.escape(script_url, quote=True)}"']
    if nonce is not None:
        attrs.append(f'nonce="{html.escape(nonce, quote=True)}"')
    attrs.append(f'data-ech0-panel="{html.escape(" ".join(panel_origins), quote=True)}"')
    if role is not None:
        attrs.append(f'data-ech0-role="{html.escape(role, quote=True)}"')
    return f"<script {' '.join(attrs)} defer></script>"


def inject(body: bytes, content_type: str | None, script_url: str, panel_origins, nonce: str | None = None,
           role: str | None = None) -> bytes:
    """`body` with the layer's tag appended, and nothing else changed. The
    tag's encoding follows `tag_encoding`, so its charset is read as
    `parse_mime` reads it. The caller decides whether the page gets the
    layer at all (`document_request`, `media_type`)."""
    text = tag(script_url, panel_origins, nonce, role)
    encoding = tag_encoding(body, content_type)
    if encoding == "iso-2022-jp":
        return body + ISO_2022_JP_ASCII + text.encode("ascii", "xmlcharrefreplace")
    return body + text.encode(encoding, "xmlcharrefreplace")


def media_type(content_type: str | None) -> str:
    """The lowercased essence of a Content-Type value (`parse_mime`), or ""
    when the parser refuses it: then it is no HTML page and gets no layer."""
    parsed = parse_mime(content_type)
    return "" if parsed is None else parsed[0]


# ── which requests get the layer ────────────────────────────────────────────

# The `Sec-Fetch-Dest` values of a request for a document: a navigation, an
# iframe or a frame. Anything else (fetch and XHR "empty", object, embed,
# image, script...) never gets the layer.
LAYER_DESTS = ("document", "iframe", "frame")
VARY_ON = "Sec-Fetch-Dest"


def document_request(headers) -> bool:
    """Whether a request is for a document: exactly one `Sec-Fetch-Dest`
    header (its name in any case) whose value, trimmed of space and tab,
    is exactly one of LAYER_DESTS. No header, two headers, `Document` or a
    list mean no layer."""
    dests = [v for n, v in headers if n.lower() == "sec-fetch-dest"]
    return len(dests) == 1 and dests[0].strip(OWS) in LAYER_DESTS


def vary(headers) -> list[tuple[str, str]]:
    """`headers` with `Sec-Fetch-Dest` in their `Vary`: merged into the first
    `Vary` (never a second header), left as they are when a `Vary` already
    names it or is `*`, else a new `Vary` appended."""
    headers = list(headers)
    at = [i for i, (n, _) in enumerate(headers) if n.lower() == "vary"]
    named = [f.strip(OWS).lower() for i in at for f in headers[i][1].split(",")]
    if "*" in named or VARY_ON.lower() in named:
        return headers
    if not at:
        return headers + [("Vary", VARY_ON)]
    name, value = headers[at[0]]
    headers[at[0]] = (name, f"{value}, {VARY_ON}" if value.strip(OWS) else VARY_ON)
    return headers


# ── the page's Content-Security-Policy ──────────────────────────────────────

# CSP's own whitespace (tab, LF, form feed, CR, space), never a wider class:
# a no-break space or a BOM inside a policy is part of a token.
CSP_SPACE = "\t\n\f\r "
_CSP_SPLIT = re.compile("[\t\n\f\r ]+")
_NONCE_OR_HASH = ("'nonce-", "'sha256-", "'sha384-", "'sha512-")


def _tokens(directive: str) -> list[str]:
    return [t for t in _CSP_SPLIT.split(directive) if t]


def _add_source(sources: list[str], source: str) -> list[str]:
    """`sources` without `'none'`, with `source` added unless it is there."""
    kept = [s for s in sources if s.lower() != "'none'"]
    if source.lower() not in (s.lower() for s in kept):
        kept.append(source)
    return kept


def _amend_policy(policy: str, nonce: str) -> str:
    parts = policy.split(";")
    first: dict[str, int] = {}
    for index, part in enumerate(parts):
        tokens = _tokens(part)
        if tokens:
            first.setdefault(tokens[0].lower(), index)
    appended: list[str] = []

    def amend(names: tuple[str, ...], new_name: str, source_for) -> None:
        name = next((n for n in names if n in first), None)
        if name is None:
            return
        index = first[name]
        tokens = _tokens(parts[index])
        sources = tokens[1:]
        wanted = _add_source(sources, source_for(sources))
        if name == "default-src":
            appended.append(" ".join([new_name, *wanted]))
        elif wanted != sources:
            lead = parts[index][: len(parts[index]) - len(parts[index].lstrip(CSP_SPACE))]
            parts[index] = lead + " ".join([tokens[0], *wanted])

    def script_source(sources: list[str]) -> str:
        lowered = [s.lower() for s in sources]
        if any(s == "'strict-dynamic'" or s.startswith(_NONCE_OR_HASH) for s in lowered):
            return f"'nonce-{nonce}'"
        return "'self'"

    amend(("script-src-elem", "script-src", "default-src"), "script-src", script_source)
    amend(("connect-src", "default-src"), "connect-src", lambda sources: "'self'")
    amended = ";".join(parts)
    if not appended:
        return amended
    base = amended.rstrip(CSP_SPACE)
    separator = " " if base.endswith(";") or not base else "; "
    return base + separator + "; ".join(appended)


def amend_csp(value: str, nonce: str) -> str:
    """A Content-Security-Policy value that lets the layer's script (on the
    page's own origin, carrying `nonce`) run and report to its origin.

    Each comma-separated policy on its own. Directives split on `;`, their
    tokens on CSP whitespace only; names and keywords in any case; only the
    first occurrence of a directive counts (as in the browser). Scripts:
    the first of `script-src-elem`, `script-src`, `default-src`; if its
    sources hold `'strict-dynamic'`, a nonce or a hash, `'nonce-N'` is
    added, else `'self'` (and `'none'` goes). When that source is
    `default-src`, a new `script-src` is appended and `default-src` stays
    as it was. Connections the same way from `connect-src` or
    `default-src`, adding `'self'`. `sandbox` and every other directive
    are left as they are."""
    return ",".join(_amend_policy(policy, nonce) for policy in value.split(","))
