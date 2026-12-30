"""The bridge: one subdomain per artifact, routed by the Host header.

ECH0 answers every artifact at its own address, `<slug>.<zone>`:

- `localhost` on this Mac (`http://<slug>.localhost:8767/`, which macOS
  resolves to loopback), only from a loopback peer;
- `<name>.local` on the local network while the user turned the LAN on
  (lan_names.py answers those names), from any peer;
- on the web, only the flat name `<user>--<slug>.nix-ai.com` of the
  account's hostname `<user>.nix-ai.com` (docs/artifact-subdomains.md): at
  that Host, or through the router, whose request reaches the bridge with
  Host `tunnel.ROUTER_HOST` and the flat name in `x-ech0-host`. A name
  inside the account's hostname (`<slug>.<user>.nix-ai.com`, the two-level
  form) is ECH0's missing page with no owner link, never an artifact.
  That header is trusted only there (`router_host`): from a loopback peer,
  with exactly one `x-ech0-router-hop: 1`, and a value that is exactly this
  account's `<user>--<slug>.<domain>` in one DNS label. Any other request
  at ROUTER_HOST is ECH0's 404 page, never path mode; any other Host
  ignores `x-ech0-host`.

Who is looking (`viewer_of`): on the Mac, the owner; on the LAN, a visitor;
on the web, the owner only with an artifact session (owner_handoff.py),
anyone else a visitor. The Mac and the LAN serve every artifact as before.
On the web, the owner reaches every artifact exactly as on the Mac; a
visitor reaches only a public one whose ECH0 review passes right now
(`visible`, publishing.py), and gets the same "missing" page for an
address that is unknown, private or turned private by the review. The
artifact is told who is looking in `X-ECH0-Viewer`, which the bridge
sets itself after dropping every header of that family the client sent.

Every HTML page the bridge answers to a document request (one
`Sec-Fetch-Dest` of document, iframe or frame; no header, no layer), ECH0's
own included, carries the ECH0 layer (vcp.py), but the 404 page of a router
request `router_host` refused (ROUTER_HOST is no page's origin): the proxy appends its
script tag when it writes the page (`Proxy._with_layer`, `Proxy._relay_response`)
and says the answer varies with `Sec-Fetch-Dest`, so `page()` only lets
that script run (`PAGE_CSP`).

The proxy (proxy_apps.py) asks `parse_host` first. A Host outside every zone
that is no flat name keeps the old path mode (`/app/<name>/`). Inside a zone, `resolve` decides:
a running app is proxied, a static artifact is served from its folder (all
its files), a folder artifact with no entry page and no way to run shows its
main file in ECH0's built-in viewer (`serve_viewer`), and an artifact that is
off, or not answering, gets ECH0's
offline page, or its starting page ("starting", 503 with `Retry-After: 2`
and a refresh every 2 seconds) when the open started it by its power mode
(power.py, which the proxy asks; `resolve` itself starts nothing).

Everything here is pure (no sockets): the proxy writes what it returns.
"""

from __future__ import annotations

import base64
import hashlib
import html
import ipaddress
import re
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import quote, unquote

from ...lib.unconnected import unconnected
from ech0_plugin.platform import assets, plain_page
from ...domain import rules
from ...domain.rules import flat_parts

# What the edge reads through (wiring.py binds them): the folder artifacts (folders.py), the loose files
# (loose_files.py), the tunnel's names (ROUTER_HOST) and the store packages' pages policy (store_pages.py by default).
artifact_store: Any = unconnected("artifacts", "artifact_store", lambda: artifact_store)
artifacts: Any = unconnected("artifacts", "artifacts", lambda: artifacts)
tunnel: Any = unconnected("artifacts", "tunnel", lambda: tunnel)
store_pages: Any = unconnected("artifacts", "store_pages", lambda: store_pages)

MAC_ZONE = "localhost"
# The router's headers (router/src/gateway.ts): the flat host the browser
# asked for, and the hop it sets to 1.
ROUTER_HOST_HEADER = "x-ech0-host"
ROUTER_HOP = "x-ech0-router-hop"
# One DNS label: a flat `<user>--<artifact>` name never goes over it.
LABEL_MAX = 63
CHUNK = 64 * 1024

_PORT = re.compile(r"^([^:]*)(?::\d{1,5})?$")

# The content types the store serves: the loose artifacts' table, widened
# with what a site's assets need. Anything else is application/octet-stream.
TYPES = {
    **rules.TIPOS,
    ".mjs": "application/javascript; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".xml": "application/xml; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".ico": "image/x-icon",
    ".avif": "image/avif",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".wasm": "application/wasm",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
}

# ECH0's own pages: nothing but their inline style, and the ECH0 layer's
# script from their own origin, which reports back to it (vcp.py).
PAGE_CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; connect-src 'self'"


class Reply(NamedTuple):
    """A whole answer: status line text, headers, body, and a file to
    stream after the body (a static artifact's file on GET), or None.
    `span`: (start, length), the only bytes of `file` streamed (the
    viewer's raw file); None streams the whole file. `ident`: the
    (st_dev, st_ino) of the file that was checked (the viewer's raw file):
    `file` is streamed only when the file opened at send time is that very
    one. None (a static site's file) is not compared."""

    status: str
    headers: list[tuple[str, str]]
    body: bytes = b""
    file: Path | None = None
    span: tuple[int, int] | None = None
    ident: tuple[int, int] | None = None


# ── which artifact, and from where ──────────────────────────────────────────


def parse_host(host: str, zones: dict[str, str]) -> tuple[str | None, str] | None:
    """(label, zone kind) when `host` is inside one of `zones` ({zone: kind}),
    else None (path mode). Lowercased, one trailing dot dropped, an optional
    `:port`. The label is None unless exactly one label sits before the zone,
    and always None inside a "web" zone: the two-level form
    `<label>.<user>.<domain>` is gone, so every name there is missing.

    A flat name is web too: `<user>--<artifact>.<domain>`, where the web
    zone is `<user>.<domain>` (`flat_parts`), gives (artifact, "web") when
    the artifact is an artifact_store.SLUG and the label fits LABEL_MAX;
    any other single label holding `--` under that domain (another user's,
    three parts, too long) gives (None, "web"): missing, never path mode."""
    m = _PORT.match(host.lower())
    if not m:
        return None
    name = m.group(1)
    if name.endswith("."):
        name = name[:-1]
    for zone in sorted((z for z in zones if z), key=len, reverse=True):
        if name.endswith("." + zone):
            label = name[: -len(zone) - 1]
            if zones[zone] == "web":
                return None, "web"
            return (label if label and "." not in label else None), zones[zone]
    web = flat_parts(next((z for z, kind in zones.items() if kind == "web"), None))
    if web is None or not name.endswith("." + web[1]):
        return None
    label = name[: -len(web[1]) - 1]
    if "." in label or "--" not in label:
        return None
    return _flat_artifact(label, web[0]), "web"


def _flat_artifact(label: str, user: str) -> str | None:
    """The artifact of the flat label `<user>--<artifact>`, or None: another
    user, an artifact that is no artifact_store.SLUG, or over LABEL_MAX."""
    if len(label) > LABEL_MAX or not label.startswith(user + "--"):
        return None
    artifact = label[len(user) + 2:]
    return artifact if rules.SLUG.match(artifact) else None


def is_router_host(host: str) -> bool:
    """Whether `host` (lowercased, an optional `:port` dropped) is
    tunnel.ROUTER_HOST, the Host of every request the router forwards."""
    m = _PORT.match(host.lower())
    return m is not None and m.group(1) == tunnel.ROUTER_HOST


def router_host(host: str, headers, peer, zones: dict[str, str]) -> str | None:
    """The flat host a router request names, or None. Only when `host` is
    ROUTER_HOST (`is_router_host`), the peer is loopback (cloudflared on
    this Mac), there is exactly one ROUTER_HOP equal to `1` and exactly one
    ROUTER_HOST_HEADER, and its value, lowercased, is exactly
    `<user>--<artifact>.<domain>` of the web zone in `zones`: this account,
    an artifact_store.SLUG artifact, one label of at most LABEL_MAX, no
    port and no trailing dot."""
    if not is_router_host(host) or not is_loopback(peer):
        return None
    if [v for n, v in headers if n.lower() == ROUTER_HOP] != ["1"]:
        return None
    values = [v for n, v in headers if n.lower() == ROUTER_HOST_HEADER]
    web = flat_parts(next((z for z, kind in zones.items() if kind == "web"), None))
    if len(values) != 1 or web is None:
        return None
    value = values[0].lower()
    if not value.endswith("." + web[1]):
        return None
    label = value[: -len(web[1]) - 1]
    if "." in label or _flat_artifact(label, web[0]) is None:
        return None
    return value


def is_loopback(peer) -> bool:
    """Whether `peer` (an IP text) is this machine: 127/8, ::1 or 127/8
    mapped into IPv6."""
    try:
        address = ipaddress.ip_address(peer)
    except (TypeError, ValueError):
        return False
    if address.version == 6 and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_loopback


def tier(peer_ip, headers, zone: str) -> str | None:
    """Who is asking: "web" (through the tunnel, or at the web zone),
    "mac" (the mac zone from a loopback peer), "lan" (the LAN zone, which
    exists only while the LAN is on), or None (nothing is served)."""
    if zone == "web" or any(n.lower() == "cf-connecting-ip" for n, _ in headers):
        return "web"
    if zone == "mac":
        return "mac" if is_loopback(peer_ip) else None
    if zone == "lan":
        return "lan"
    return None


def viewer_of(tier: str, owner_ok) -> str:
    """"owner" or "visitor": the Mac is the owner, the LAN a visitor, and
    the web the owner only when `owner_ok()` (a valid artifact session)."""
    if tier == "mac":
        return "owner"
    if tier == "web" and owner_ok():
        return "owner"
    return "visitor"


def _pointer(entry, root: Path, label: str) -> bool:
    """Whether a registered app's cwd lies outside its own folder artifact."""
    cwd = entry.get("cwd") if isinstance(entry, dict) else None
    if not isinstance(cwd, str) or not cwd:
        return False
    own = Path(root) / label
    path = Path(cwd)
    return path != own and own not in path.parents


def resolve(label: str, tier: str, root: Path, gestor, viewer: str, visible) -> dict:
    """What answers `label` for `tier`, in order: a reserved label; a name
    that is neither a folder artifact nor, on the web and the Mac, a
    registered app (an app `serve start` runs in a plain folder: no LAN name,
    the narrower exposure); on the web, for a visitor, an artifact that is
    not `visible(label)` (private, or turned private by its review) is
    missing too; then a running app of that name; a static artifact; the
    offline page of a registered app (titled with its label when it has no
    folder artifact) or of a server artifact; else missing. The owner on the
    web reaches every artifact as on the Mac.

    A pointer (a folder artifact whose app's cwd is outside its folder,
    artifact_store.create_bare) answers as a registered app with no folder
    artifact: no LAN name, its offline page titled with its label.

    A folder artifact that would be missing (neither static nor able to
    run) answers the built-in viewer when artifact_store.viewer_file picks
    a main file in it (`serve_viewer`), after the same visitor gate.

    {"kind": "reserved" | "missing"} | {"kind": "proxy", "port", "strip"} |
    {"kind": "static", "folder", "entry"} | {"kind": "offline", "title"} |
    {"kind": "viewer", "folder", "main", "type", "title"}."""
    if label in rules.RESERVED:
        return {"kind": "reserved"}
    folder_artifact = artifact_store.is_folder(root, label) and not _pointer(gestor.registered(label), root, label)
    if not folder_artifact and (tier not in ("web", "mac") or gestor.registered(label) is None):
        return {"kind": "missing"}
    if tier == "web" and viewer != "owner" and not visible(label):
        return {"kind": "missing"}
    # A store-installed artifact the kill switch holds back (revoked, stopped, a stale list with egress) is neither
    # served nor proxied: its offline page (docs/marketplace/package-format.md, «Revocation list»).
    if folder_artifact and store_pages.page_refusal(label) is not None:
        return {"kind": "offline", "title": label}
    # A store package's running process is never proxied in this release: ECH0's proxy does not put the package CSP on
    # an app's answers yet (package-format.md, «An artifact package»), so only its static pages are served, with the CSP. That
    # holds however its run keys were set (the manager's privileged write may set them; artifacts/adapters/git/store.py).
    target = None if store_pages.is_store_installed(label) else gestor.target(label)
    if target is not None:
        return {"kind": "proxy", "port": target[0], "strip": target[1]}
    if not folder_artifact:
        return {"kind": "offline", "title": label}
    folder = Path(root) / label
    manifest, _error = artifact_store.read_manifest(folder)
    runtime = artifact_store.deduce_runtime(folder, manifest)
    title = manifest["title"] if manifest else label
    if runtime["runtime"] == "static" and not rules.path_error(runtime["entry"]):
        return {"kind": "static", "folder": folder, "entry": runtime["entry"]}
    if store_pages.is_store_installed(label):
        # A store package is pages (served with its CSP, `serve_static`) or a process it runs; never the built-in
        # viewer, which has no package CSP.
        return {"kind": "offline", "title": title}
    if gestor.registered(label) is not None or runtime["runtime"] in ("node", "python"):
        return {"kind": "offline", "title": title}
    main = artifact_store.viewer_file(root, label)
    if main is not None:
        return {"kind": "viewer", "folder": folder, "main": main[0], "type": main[1], "title": title}
    return {"kind": "missing"}


# ── a static artifact's files ───────────────────────────────────────────────


def _plain(status: str, text: str, extra: list[tuple[str, str]] | None = None) -> Reply:
    body = text.encode()
    return Reply(status, [("Content-Type", "text/plain; charset=utf-8"),
                          ("Content-Length", str(len(body))), *(extra or [])], body)


def _redirect(status: str, location: str) -> Reply:
    return Reply(status, [("Location", location), ("Content-Length", "0"), ("Cache-Control", "no-cache")])


def _is_file(folder: Path, rel: str) -> bool:
    """Whether `rel` is a regular file inside `folder`, reached through no
    symlink (a path `_inside` refuses is no file to serve)."""
    try:
        return artifact_store.inside_is_file(folder, rel)
    except ValueError:
        return False


def serve_static(folder: Path, entry: str, method: str, path: str) -> Reply:
    """The file `path` (the request path, no query) names in `folder`.

    GET and HEAD only. The path is decoded strictly (not UTF-8, NUL or a
    backslash: 400) and must be a store path (no dot part, so `.git` and
    `..` never reach the disk; no empty part); no symlink is followed and
    nothing outside the folder is served. `dir/` serves `dir/index.html`,
    and `/` serves the entry (`index.html`). A redirect is only sent to a
    target that exists: `dir` redirects to `dir/` only when `dir/index.html`
    is a file in the folder, and `/` redirects to another entry only when
    that entry is; else both are 404."""
    if method not in ("GET", "HEAD"):
        return _plain("405 Method Not Allowed", "Only GET and HEAD.", [("Allow", "GET, HEAD")])
    try:
        decoded = unquote(path, errors="strict")
    except UnicodeDecodeError:
        return _plain("400 Bad Request", "Bad path.")
    if "\x00" in decoded or "\\" in decoded or not decoded.startswith("/"):
        return _plain("400 Bad Request", "Bad path.")
    rel = decoded[1:]
    missing = _plain("404 Not Found", "Not found.")
    folder = Path(folder)
    if not rel:
        if entry != "index.html":
            if not _is_file(folder, entry):
                return missing
            return _redirect("302 Found", "/" + quote(entry))
        rel = "index.html"
    elif rel.endswith("/"):
        rel += "index.html"
    if rules.path_error(rel):
        return missing
    if artifact_store.is_dir(folder / rel):
        if not _is_file(folder, rel + "/index.html"):
            return missing
        return _redirect("301 Moved Permanently", "/" + quote(rel) + "/")
    try:
        target, size = artifact_store.inside_size(folder, rel)
    except (ValueError, OSError):
        return missing
    if not artifact_store.is_file(target):
        return missing
    headers = [
        ("Content-Type", TYPES.get(target.suffix.lower(), "application/octet-stream")),
        ("Content-Length", str(size)),
        ("X-Content-Type-Options", "nosniff"),
        ("Cache-Control", "no-cache"),
    ]
    # A store-installed artifact's pages are third-party: every answer carries the package CSP (package-format.md, «An
    # artifact package»), its granted domains and nothing else outside 'self'.
    csp = store_pages.page_csp(folder.name)
    if csp is not None:
        headers.append(("Content-Security-Policy", csp))
    return Reply("200 OK", headers, b"", target if method == "GET" else None)


# ── the built-in viewer ─────────────────────────────────────────────────────

# The most text the viewer page shows inline (a Markdown or text file); a
# longer one gets the "too large" words and a link to the raw file.
VIEW_TEXT_MAX = 512 * 1024


def _viewer_script() -> str:
    """The Markdown page's one inline script: ui/markdown.js, then ui/viewer.js (beside this module)."""
    return assets.text(__file__, "ui", "markdown.js") + "\n" + assets.text(__file__, "ui", "viewer.js")


VIEWER_SCRIPT = _viewer_script()
# Every viewer page's script in <head>: ui/look.js, the page clear in a frame and in ECH0's theme.
VIEWER_LOOK_SCRIPT = assets.text(__file__, "ui", "look.js")


def _script_hash(script: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode() + "'"


# The viewer page runs only VIEWER_LOOK_SCRIPT and VIEWER_SCRIPT (by their
# hashes) and the ECH0 layer's script from its own origin (vcp.py); it loads
# its main file from its own origin and nothing else.
VIEWER_CSP = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'self' "
              + _script_hash(VIEWER_LOOK_SCRIPT) + " " + _script_hash(VIEWER_SCRIPT)
              + "; connect-src 'self'; img-src 'self'; media-src 'self'")
_VIEWER_WORDS = {
    "es": ("Este archivo es demasiado grande para mostrarlo aquí.", "Abrir {name} tal cual"),
    "en": ("This file is too large to show here.", "Open {name} as it is"),
}
_VIEWER_PAGE = assets.text(__file__, "ui", "viewer_page.html")
# The viewer's look: Graphite's tokens (kernel/plain_page.py) and the page's own measures; no brand around the file.
# Framed (ui/look.js sets data-clear) it has no fill and the frame's colour scheme, so ECH0's background shows
# through (Hector, 30-dec: the artifact beside the chat on ECH0's gradient, like the other screens).
_VIEWER_STYLE = plain_page.TOKENS + """
html { background: var(--paper); }
html[data-clear] { background: transparent; color-scheme: normal; }
body { margin: 0; min-height: 100vh; color: var(--text); font: 300 16px/1.6 var(--font-sans); -webkit-font-smoothing: antialiased; }
main { box-sizing: border-box; max-width: 48rem; margin: 0 auto; padding: 24px 16px; overflow-wrap: anywhere; }
main.image, main.video { max-width: none; min-height: 100vh; display: grid; place-items: center; }
img, video { display: block; max-width: 100%; max-height: calc(100vh - 48px); height: auto; }
pre { white-space: pre-wrap; margin: 0; font: 13px/1.6 var(--font-mono); }
code { font: 13px var(--font-mono); }
h1, h2, h3, h4 { font-weight: 400; line-height: 1.25; }
a { color: var(--text); }
"""
_TEXT_KINDS = ("markdown", "text")
_RANGE = re.compile(r"bytes=([0-9]{0,18})-([0-9]{0,18})", re.ASCII)


def byte_range(headers, size: int) -> tuple[str, tuple[int, int] | None]:
    """(status, span) for the Range of a request over `size` bytes: one
    `Range: bytes=first-last`, `first-` or `-suffix` header gives
    ("206 Partial Content", (start, length)), the end clamped to the size;
    a start at or past the end, an empty suffix or an empty file gives
    ("416 Range Not Satisfiable", None). Anything else (no header, two, a
    list, another unit, last before first, a digit that is not ASCII, a
    number of more than 18 digits) is the whole file: ("200 OK", None)."""
    values = [v for n, v in headers if n.lower() == "range"]
    match = _RANGE.fullmatch(values[0]) if len(values) == 1 else None
    if match is None or not (match.group(1) or match.group(2)):
        return "200 OK", None
    first, last = match.group(1), match.group(2)
    if not first:
        suffix = int(last)
        if suffix == 0 or size == 0:
            return "416 Range Not Satisfiable", None
        start = max(0, size - suffix)
        return "206 Partial Content", (start, size - start)
    start = int(first)
    if last and int(last) < start:
        return "200 OK", None
    if start >= size:
        return "416 Range Not Satisfiable", None
    end = min(int(last), size - 1) if last else size - 1
    return "206 Partial Content", (start, end - start + 1)


def _raw_reply(content_type: str, sandboxed: bool, size: int, method: str, headers, *,
               data: bytes | None = None, target: Path | None = None,
               ident: tuple[int, int] | None = None) -> Reply:
    """The viewer's raw file, `size` bytes: its allowlisted type, `nosniff`,
    `no-cache`, ranges (`byte_range`) and, unless `sandboxed` is false (a
    PDF), `Content-Security-Policy: sandbox`. From `data` (the bytes a web
    visitor's review saw, sliced here) or streamed from `target`, exactly
    the span, and only while `target` is still the file `ident` names
    (`Reply.ident`); HEAD gets the head only."""
    status, span = byte_range(headers, size)
    if span is None and status != "200 OK":
        return Reply(status, [("Content-Range", f"bytes */{size}"), ("Content-Length", "0"),
                              ("X-Content-Type-Options", "nosniff"), ("Cache-Control", "no-cache")])
    start, length = span or (0, size)
    out = [("Content-Type", content_type), ("Content-Length", str(length)), ("X-Content-Type-Options", "nosniff"),
           ("Cache-Control", "no-cache"), ("Accept-Ranges", "bytes")]
    if span is not None:
        out.append(("Content-Range", f"bytes {start}-{start + length - 1}/{size}"))
    if sandboxed:
        out.append(("Content-Security-Policy", "sandbox"))
    if method != "GET":
        return Reply(status, out)
    if data is not None:
        return Reply(status, out, data[start:start + length])
    return Reply(status, out, b"", target, (start, length), ident)


def _open_main(folder: Path, main: str):
    """(the path, its size, an open handle, its (st_dev, st_ino)) of the
    main file, or None: a regular file inside `folder` reached through no
    symlink, walked from the artifacts root (`artifact_store.open_inside`:
    the artifact folder, each folder of `main` and the file itself opened
    with O_NOFOLLOW, never blocking on a FIFO). The page's text is read
    from that handle; the ident goes with the raw file's Reply, so `_reply`
    streams only this very file (no descriptor crosses threads)."""
    try:
        fd = artifact_store.open_inside(folder.parent, folder.name, main)
    except (ValueError, OSError):
        return None
    handle = artifact_store.fdopen(fd)
    try:
        info = artifact_store.fstat(fd)
    except OSError:
        handle.close()
        return None
    return folder / main, info.st_size, handle, (info.st_dev, info.st_ino)


def _viewer_page(what: dict, method: str, lang: str, content: str, script: str = "") -> Reply:
    body = _VIEWER_PAGE.format(lang=lang, title=html.escape(what["title"]), kind=what["type"], content=content,
                               script=script, style=_VIEWER_STYLE, look=VIEWER_LOOK_SCRIPT).encode("utf-8")
    headers = [
        ("Content-Type", "text/html; charset=utf-8"),
        ("Content-Length", str(len(body))),
        ("Cache-Control", "no-cache"),
        ("X-Content-Type-Options", "nosniff"),
        ("Content-Security-Policy", VIEWER_CSP),
    ]
    return Reply("200 OK", headers, body if method == "GET" else b"")


def serve_viewer(what: dict, method: str, path: str, headers, reviewed=None) -> Reply | None:
    """The built-in viewer of `what` (resolve's {"kind": "viewer", folder,
    main, type, title}) at the request path `path` (no query), or None for
    ECH0's missing page.

    GET and HEAD only (else 405). Exactly two paths answer: `/`, ECH0's
    viewer page (an `<img>` for an image, SVG included, so its script never
    runs; a `<video controls playsinline>`; the text of a text file or of
    a Markdown file escaped in a `<pre>`, the Markdown one rendered by
    VIEWER_SCRIPT; a text over VIEW_TEXT_MAX gets the "too large" words and
    a link to the raw file; a PDF's `/` is a 302 to its raw file), with
    `nosniff` and VIEWER_CSP; and `/<main file, quoted>`, the raw file
    (`_raw_reply`). Any other path, and a main file that is not a regular
    file inside the folder reached through no symlink or cannot be opened,
    is None; so is a folder on the way swapped for a symlink, at any
    step, and the raw file streams only while it is the file opened here
    (`Reply.ident`). `reviewed`: for a web visitor, `reviewed(path)` gives the bytes
    the ECH0 review saw clean (or None: missing), and every byte that goes
    out, the page's text and the raw file's, comes from them. A hard link
    to a file outside the folder is read as the folder's own file, as on
    the static path; on Windows the viewer refuses a file with a second
    name (`open_inside`)."""
    if method not in ("GET", "HEAD"):
        return _plain("405 Method Not Allowed", "Only GET and HEAD.", [("Allow", "GET, HEAD")])
    folder, main, kind = Path(what["folder"]), what["main"], what["type"]
    raw = "/" + quote(main)
    if path not in ("/", raw):
        return None
    opened = _open_main(folder, main)
    if opened is None:
        return None
    target, size, handle, ident = opened
    with handle:
        text = handle.read(VIEW_TEXT_MAX + 1) if path == "/" and kind in _TEXT_KINDS and reviewed is None else None
    data = None
    if reviewed is not None and (path == raw or kind in _TEXT_KINDS):
        data = reviewed(target)
        if data is None:
            return None
        size, text = len(data), data
    if path == raw:
        content_type = rules.VIEWER_TYPES[Path(main).suffix.lower()][1]
        return _raw_reply(content_type, kind != "pdf", size, method, headers, data=data, target=target,
                          ident=ident)
    if kind == "pdf":
        return _redirect("302 Found", raw)
    lang = language(headers)
    src = html.escape(raw, quote=True)
    name = html.escape(main)
    if kind == "image":
        return _viewer_page(what, method, lang, f'<img src="{src}" alt="{name}">')
    if kind == "video":
        return _viewer_page(what, method, lang, f'<video src="{src}" controls playsinline></video>')
    if len(text) > VIEW_TEXT_MAX:
        words, link = _VIEWER_WORDS[lang]
        return _viewer_page(what, method, lang,
                            f'<p>{words}</p>\n<p><a href="{src}">{html.escape(link.format(name=main))}</a></p>')
    shown = html.escape(text.decode("utf-8", "replace"))
    if kind == "markdown":
        content = f'<pre id="ech0-source">{shown}</pre>\n<article id="ech0-doc"></article>'
        return _viewer_page(what, method, lang, content, f"\n<script>{VIEWER_SCRIPT}</script>")
    return _viewer_page(what, method, lang, f"<pre>{shown}</pre>")


# ── what the artifact is told, and what it never sees ───────────────────────

VIEWER_HEADER = "X-ECH0-Viewer"


def strip_viewer_headers(headers) -> list[tuple[str, str]]:
    """`headers` without any name of the `X-ECH0-` family, in any case and
    with `_` read as `-` (a server that folds `_` into `-` would see it)."""
    return [(n, v) for n, v in headers if not n.lower().replace("_", "-").startswith("x-ech0-")]


def strip_owner_cookie(value: str) -> str | None:
    """A Cookie header value without the owner cookie (its name in any
    case): the artifact never sees the owner's session. None when nothing
    else is left."""
    kept = [chunk.strip() for chunk in value.split(";")
            if chunk.strip() and chunk.strip().partition("=")[0].strip().lower() != rules.OWNER_COOKIE.lower()]
    return "; ".join(kept) or None


def names_owner_cookie(set_cookie: str) -> bool:
    """Whether a Set-Cookie value sets the owner cookie (any case): an app
    may not fix or clear the owner's session."""
    return set_cookie.partition("=")[0].strip().lower() == rules.OWNER_COOKIE.lower()


def has_dot_segment(path: str) -> bool:
    """Whether the request path, strictly decoded, has a part that starts
    with `.` (`.git`, `.env`, `..`) or a backslash. A path that does not
    decode counts as one."""
    try:
        decoded = unquote(path, errors="strict")
    except UnicodeDecodeError:
        return True
    return "\\" in decoded or any(part.startswith(".") for part in decoded.split("/"))


# ── the closed control addresses ────────────────────────────────────────────

# The old control channels of the retired custom tools (S-021-g). A token
# fence over every artifact, on purpose over-refusing: a request path that
# holds one of these tokens, in any form an app's router could read it as,
# never reaches an app. EXEC_ROUTES carried free-form code a page ran:
# refused for every viewer, the owner included. COMMAND_ROUTES carried
# closed command names: the owner's only.
EXEC_ROUTES = ("__voice",)
COMMAND_ROUTES = ("__cmd", "__reply", "/api/control")


def control_route(path: str) -> str | None:
    """"exec", "command" or None for a request path. It reads the path up
    to the first `?`, percent-decoded (with replacement) until it stops
    changing, every backslash as `/`, casefolded; a token found anywhere in
    that text, or in that text with its `.` and `..` segments resolved and
    runs of `/` as one, is a hit. Exec wins over command."""
    text = path.partition("?")[0]
    while True:
        decoded = unquote(text, errors="replace")
        if decoded == text:
            break
        text = decoded
    text = text.replace(chr(0x5C), "/").casefold()
    parts: list[str] = []
    for part in text.split("/"):
        if part == "..":
            if parts:
                parts.pop()
        elif part not in ("", "."):
            parts.append(part)
    forms = (text, "/" + "/".join(parts))
    for kind, tokens in (("exec", EXEC_ROUTES), ("command", COMMAND_ROUTES)):
        if any(token in form for token in tokens for form in forms):
            return kind
    return None


# ── cookies across subdomains ───────────────────────────────────────────────


def has_domain(set_cookie: str) -> bool:
    """Whether a Set-Cookie value carries a Domain attribute (any case):
    such a cookie would reach every artifact of the user, so it is dropped."""
    for attribute in set_cookie.split(";")[1:]:
        if attribute.split("=", 1)[0].strip().lower() == "domain":
            return True
    return False


# ── ECH0's own pages ────────────────────────────────────────────────────────


def language(headers) -> str:
    """"es" when the first Accept-Language tag is Spanish, else "en"."""
    for name, value in headers:
        if name.lower() == "accept-language":
            first = value.split(",")[0].split(";")[0].strip().lower()
            return "es" if first == "es" or first.startswith("es-") else "en"
    return "en"


_TEXTS = {
    "offline": {
        "es": ("{title} está apagado",
               ("ECH0 sirve este artifact, pero ahora mismo está apagado o no responde. "
                "Enciéndelo desde ECH0 en la computadora donde vive.")),
        "en": ("{title} is off",
               ("ECH0 serves this artifact, but it is off or not answering right now. "
                "Turn it on from ECH0 on the computer it lives on.")),
    },
    "starting": {
        "es": ("{title} está arrancando…",
               "ECH0 lo está encendiendo. Esta página se vuelve a cargar sola en cuanto responda."),
        "en": ("{title} is starting…",
               "ECH0 is turning it on. This page reloads by itself as soon as it answers."),
    },
    "missing": {
        "es": ("Aquí no hay nada", "ECH0 no tiene ningún artifact en esta dirección{named}."),
        "en": ("Nothing here", "ECH0 has no artifact at this address{named}."),
    },
    "reserved": {
        "es": ("Dirección reservada", "ECH0 reserva el nombre {label}: ningún artifact puede usarlo."),
        "en": ("Reserved address", "ECH0 keeps the name {label} for itself: no artifact can use it."),
    },
    "owner": {
        "es": "¿Es tuyo? Ábrelo con ECH0",
        "en": "Owner? Open it with ECH0",
    },
}
_STATUS = {"offline": "503 Service Unavailable", "starting": "503 Service Unavailable", "missing": "404 Not Found",
           "reserved": "404 Not Found"}
# The starting page asks again on its own every few seconds.
RETRY_AFTER = 2

_PAGE = assets.text(__file__, "ui", "bridge_page.html")


def owner_link(main_host: str, label: str, path: str) -> str:
    """The hand-off address on the panel's host for `label`, back to `path`,
    on the flat host (`&form=flat`, control.py): the only web form."""
    return (f"https://{main_host}/ech0/handoff?artifact={quote(label, safe='')}"
            f"&path={quote(rules.handoff_path(path), safe='')}&form=flat")


def page(kind: str, label: str | None, title: str | None, lang: str, owner: str | None = None) -> Reply:
    """ECH0's page for an artifact that is off ("offline", 503), one its
    power mode is starting ("starting", 503, `Retry-After` and a meta
    refresh of RETRY_AFTER seconds), an address with no artifact
    ("missing", 404) or a reserved label ("reserved", 404), in Spanish or
    English. `owner`: the hand-off address, shown as a link
    ("Owner? Open it with ECH0"); the web's missing page carries it for
    every label, so the page says nothing about what exists. Every name in
    it is escaped."""
    lang = "es" if lang == "es" else "en"
    heading, text = _TEXTS[kind][lang]
    safe_label = html.escape(label or "")
    link = (f'\n<div class="actions"><a class="button quiet" href="{html.escape(owner, quote=True)}">'
            f'{html.escape(_TEXTS["owner"][lang])}</a></div>' if owner else "")
    shown = heading.format(title=html.escape(title or label or ""))
    # Graphite's look for a page with no script (kernel/plain_page.py): ECH0 at the top, «by NIX» at the bottom.
    body = plain_page.document(
        lang, f"{shown} · ECH0",
        _PAGE.format(heading=shown, text=text.format(label=safe_label, named=f" ({safe_label})" if label else ""),
                     owner=link),
        head=f'<meta http-equiv="refresh" content="{RETRY_AFTER}">' if kind == "starting" else "",
    ).encode()
    headers = [
        ("Content-Type", "text/html; charset=utf-8"),
        ("Content-Length", str(len(body))),
        ("Cache-Control", "no-store"),
        ("X-Content-Type-Options", "nosniff"),
        ("Content-Security-Policy", PAGE_CSP),
    ]
    if kind == "starting":
        headers.append(("Retry-After", str(RETRY_AFTER)))
    return Reply(_STATUS[kind], headers, body)


# ── new: the flat host the owner's hand-off goes to ─────────────────────────


def flat_host(label: str, hostname: str) -> str | None:
    """`<user>--<label>.<domain>` for the account whose web hostname is `hostname`, or None when that is no
    `<user>.<domain>` or `label` is too long to fit one DNS label with the user (store.flat_cap)."""
    parts = flat_parts(hostname)
    if parts is None or len(label) > rules.flat_cap(parts[0]):
        return None
    return f"{parts[0]}--{label}.{parts[1]}"
