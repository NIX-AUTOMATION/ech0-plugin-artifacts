"""The ECH0 layer's endpoints on the edge: the script, the owner's report, the next command and its result, and the
presenter's follow, each behind the same gate. A part of `Proxy` (proxy.py).
"""

from __future__ import annotations

import asyncio
import os
import time

from ..domain import rules as artifact_rules
from ..features.address import handler as bridge
from ..features.layer import handler as vcp
from .proxy_http import AUTHORITY, UNFRAMED, _plain_response


class LayerEndpoints:
    """The layer's endpoints, mixed into `Proxy` (proxy.py)."""

    # ── the ECH0 layer (vcp.py) ────────────────────────────────────────────
    def _layer(self, proto: str, host: str) -> str | None:
        """The layer's script address on the page's own host, or None (no
        layer) for a Host that is no plain authority. Whether the request
        gets it is `vcp.document_request`, passed along as `document`."""
        if not AUTHORITY.fullmatch(host):
            return None
        return f"{proto}://{host}{vcp.SCRIPT_PATH}"

    def _panels(self) -> list[str]:
        """The panel's origins, for a framed page's relay. None readable is
        an empty list, told once per distinct error."""
        try:
            origins = list(self.panel_origins())
        except (OSError, ValueError, TypeError) as err:  # a broken account: the page still goes
            if self._panel_error != str(err):
                self._panel_error = str(err)
                self.warn(f"the ECH0 layer has no panel origins: {err}")
            return []
        self._panel_error = None
        return origins

    def _skip(self, name, reason: str) -> None:
        """Tell once per app and reason that a page went without the layer."""
        if (name, reason) in self._layer_skips:
            return
        self._layer_skips.add((name, reason))
        self.warn(f"the ECH0 layer was not added to {name}: {reason}; the page went as it came")

    def _with_layer(self, reply: bridge.Reply, layer: str | None, name, *, document: bool = False,
                    method: str = "GET") -> bridge.Reply:
        """`reply` as the client gets it when it is a candidate: an HTML page
        (`vcp.media_type`) of at most vcp.INJECT_MAX bytes (its
        Content-Length), with `layer` set. Anything else is `reply` itself.

        A document request (`document`, see `vcp.document_request`) gets the
        tag: a body gets it appended; a file (a static page) is read whole
        first (a file that grew over the cap goes as it came), and
        Content-Length follows the new body. Any other request gets the
        page as it is. Both get `Vary: Sec-Fetch-Dest` (`vcp.vary`). A HEAD
        gets GET's head and no body; a document HEAD's head has no
        Content-Length (nor Transfer-Encoding or Trailer), since GET's
        would be the injected page's."""
        types = [v for n, v in reply.headers if n.lower() == "content-type"]
        if layer is None or len(types) != 1 or vcp.media_type(types[0]) != "text/html":
            return reply
        lengths = [v for n, v in reply.headers if n.lower() == "content-length"]
        known = len(lengths) == 1 and lengths[0].isascii() and lengths[0].isdecimal()
        size = int(lengths[0]) if known else len(reply.body)
        if size > vcp.INJECT_MAX:
            if document and method != "HEAD":
                self._skip(name, "a page over the size cap")
            return reply
        if method == "HEAD":
            headers = reply.headers
            if document:
                headers = [(n, v) for n, v in headers if n.lower() not in UNFRAMED]
            return bridge.Reply(reply.status, vcp.vary(headers), b"")
        if not document:
            return bridge.Reply(reply.status, vcp.vary(reply.headers), reply.body, reply.file)
        body = reply.body
        if reply.file is not None:
            try:
                fd = os.open(reply.file, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                with os.fdopen(fd, "rb") as handle:
                    body = handle.read(vcp.INJECT_MAX + 1)
            except OSError as err:
                self.warn(f"the ECH0 layer could not read a page of {name}: {err}")
                return reply
            if len(body) > vcp.INJECT_MAX:
                self._skip(name, "a page over the size cap")
                return reply
        body = vcp.inject(body, types[0], layer, self._panels())
        headers = [(n, str(len(body)) if n.lower() == "content-length" else v) for n, v in reply.headers]
        return bridge.Reply(reply.status, vcp.vary(headers), body)

    async def _script(self, writer, method: str) -> None:
        """The layer's script, in every tier and both modes (GET or HEAD)."""
        if method not in ("GET", "HEAD"):
            writer.write(_plain_response("405 Method Not Allowed", "Only GET and HEAD.", "Allow: GET, HEAD\r\n"))
            await writer.drain()
            return
        body = vcp.script()
        await self._reply(writer, bridge.Reply("200 OK", vcp.script_headers(len(body)),
                                               body if method == "GET" else b""))

    async def _layer_post(self, reader, writer, method, headers, host, tier, viewer, cap: int,
                          what: str) -> bytes | None:
        """The gate of the layer's posts (`what`: a report, a poll, an
        answer): the body, or None when it answered 403 (nothing read) or
        the body was cut (told). Only a POST from the page's own origin
        (`Sec-Fetch-Site: same-origin`, `Origin` exactly `<scheme>://<Host>`),
        by the owner on the Mac or the web, with one Content-Length of at
        most `cap` and no Transfer-Encoding, and only with a `presence`."""
        scheme = "https" if tier == "web" else "http"
        lengths = [v for n, v in headers if n.lower() == "content-length"]
        length = lengths[0] if len(lengths) == 1 else ""
        allowed = (
            method == "POST" and self.presence is not None and tier in ("mac", "web") and viewer == "owner"
            and vcp.same_origin(headers, scheme, host)
            and not any(n.lower() == "transfer-encoding" for n, _ in headers)
            and length.isascii() and length.isdecimal() and int(length) <= cap
        )
        if not allowed:
            await self._reply(writer, bridge.Reply("403 Forbidden", [("Content-Length", "0")]))
            return None
        return await self._post_body(reader, int(length), what)

    async def _post_body(self, reader, length: int, what: str) -> bytes | None:
        """A gated post's body of `length` bytes, or None when it was cut
        (told)."""
        try:
            return await asyncio.wait_for(reader.readexactly(length), 30)
        except (asyncio.IncompleteReadError, TimeoutError) as err:
            self.warn(f"the ECH0 layer got a cut {what}: {type(err).__name__}")
            return None

    async def _report(self, reader, writer, method, headers, host, tier, viewer, label) -> None:
        """`POST /.ech0/vcp/report`: the owner's page says what it shows.
        Refused (403, nothing stored) by `_layer_post` (a body of at most
        vcp.REPORT_MAX). A body outside the report's schema is a 400, and
        204 stores it with its artifact's `label` (None in path mode and
        for a reserved label)."""
        body = await self._layer_post(reader, writer, method, headers, host, tier, viewer, vcp.REPORT_MAX, "report")
        if body is None:
            return
        data = vcp.parse_report(body, self.warn)
        if data is None:
            await self._reply(writer, bridge.Reply("400 Bad Request", [("Content-Length", "0")]))
            return
        if label in artifact_rules.RESERVED:
            label = None
        self.presence.report(host, tier, viewer, data, label=label)
        await self._reply(writer, bridge.Reply("204 No Content", [("Cache-Control", "no-store")]))

    async def _next(self, reader, writer, method, headers, host, tier, viewer, label) -> None:
        """`POST /.ech0/vcp/next`: the owner's view polls for a command
        (`_layer_post`, a body of at most vcp.NEXT_MAX; `vcp.parse_next`,
        else 400). It looks every vcp.NEXT_TICK_S seconds, on the loop
        (never a thread), for at most vcp.NEXT_WAIT_S: 200
        `{"command": {...}}` once one is bound to this view, 204 when this
        view is not the active one (this poll ends; the view polls again
        after its next report), else 200
        `{"command": null}` (poll again)."""
        body = await self._layer_post(reader, writer, method, headers, host, tier, viewer, vcp.NEXT_MAX, "poll")
        if body is None:
            return
        view = vcp.parse_next(body, self.warn)
        if view is None:
            await self._reply(writer, bridge.Reply("400 Bad Request", [("Content-Length", "0")]))
            return
        deadline = time.monotonic() + vcp.NEXT_WAIT_S
        while True:
            state, command = self.presence.take(host, view)
            if state == "stop":
                await self._reply(writer, bridge.Reply("204 No Content", [("Cache-Control", "no-store")]))
                return
            if state == "command" or time.monotonic() >= deadline:
                await self._json(writer, {"command": command})
                return
            await asyncio.sleep(vcp.NEXT_TICK_S)

    async def _result(self, reader, writer, method, headers, host, tier, viewer, label) -> None:
        """`POST /.ech0/vcp/result`: the owner's view answers a command
        (`_layer_post`, a body of at most vcp.RESULT_MAX; `vcp.parse_result`,
        else 400). 204 when `Presence.result` takes it, 409 for an unknown,
        undelivered, stale or already answered id."""
        body = await self._layer_post(reader, writer, method, headers, host, tier, viewer, vcp.RESULT_MAX, "answer")
        if body is None:
            return
        data = vcp.parse_result(body, self.warn)
        if data is None:
            await self._reply(writer, bridge.Reply("400 Bad Request", [("Content-Length", "0")]))
            return
        if not self.presence.result(host, data["view"], data):
            await self._reply(writer, bridge.Reply("409 Conflict", [("Content-Length", "0")]))
            return
        await self._reply(writer, bridge.Reply("204 No Content", [("Cache-Control", "no-store")]))

    async def _follow(self, reader, writer, method, headers, host, tier, viewer, label) -> None:
        """`POST /.ech0/vcp/follow` (presenter mode, host mode only): a view
        of the artifact `label` asks for the owner's view of it.

        403 (nothing read) unless: a POST from the page's own origin
        (`vcp.same_origin`), on this Mac or the web (never the LAN), for a
        label that is not reserved, with one Content-Length of at most
        vcp.NEXT_MAX and no Transfer-Encoding, with a `presence`, and
        `_may_follow` (the owner check, and `visible(label)` off the loop for
        anyone but the owner). A body `vcp.parse_follow` refuses is a 400.
        Past vcp.FOLLOW_MAX held follows, 503. Then 200 `{"present": null}`
        at once while `label` is not presented, else `{"present": {"seq",
        "path", "scroll", "lead"}}` once its seq differs from the body's
        `since`, or at vcp.FOLLOW_WAIT_S; it looks every vcp.NEXT_TICK_S
        seconds, on the loop. `_may_follow` is checked when a follow comes in
        and again right before each answer, with the viewer it finds then:
        a follow whose check fails by then gets 403. Nothing a follow brings
        is stored."""
        scheme = "https" if tier == "web" else "http"
        lengths = [v for n, v in headers if n.lower() == "content-length"]
        length = lengths[0] if len(lengths) == 1 else ""
        allowed = (
            method == "POST" and self.presence is not None and tier in ("mac", "web")
            and label is not None and label not in artifact_rules.RESERVED
            and vcp.same_origin(headers, scheme, host)
            and not any(n.lower() == "transfer-encoding" for n, _ in headers)
            and length.isascii() and length.isdecimal() and int(length) <= vcp.NEXT_MAX
        )
        if allowed:
            allowed = await self._may_follow(tier, label, headers) is not None
        if not allowed:
            await self._reply(writer, bridge.Reply("403 Forbidden", [("Content-Length", "0")]))
            return
        body = await self._post_body(reader, int(length), "follow")
        if body is None:
            return
        asked = vcp.parse_follow(body, self.warn)
        if asked is None:
            await self._reply(writer, bridge.Reply("400 Bad Request", [("Content-Length", "0")]))
            return
        view, since = asked
        if self._follows >= vcp.FOLLOW_MAX:
            await self._reply(writer, bridge.Reply("503 Service Unavailable", [("Content-Length", "0")]))
            return
        self._follows += 1
        try:
            deadline = time.monotonic() + vcp.FOLLOW_WAIT_S
            while True:
                seq, state = self.presence.follow(label, viewer, host, view)
                if state is None or seq != since or time.monotonic() >= deadline:
                    viewer = await self._may_follow(tier, label, headers)
                    if viewer is None:
                        await self._reply(writer, bridge.Reply("403 Forbidden", [("Content-Length", "0")]))
                        return
                    seq, state = self.presence.follow(label, viewer, host, view)
                    await self._json(writer, {"present": state})
                    return
                await asyncio.sleep(vcp.NEXT_TICK_S)
        finally:
            self._follows -= 1

    async def _may_follow(self, tier, label, headers) -> str | None:
        """The viewer of a follow on `label` as its gate finds it now
        (`bridge.viewer_of` over the owner check), or None when it may not
        follow: anyone but the owner only when `visible(label)` holds now
        (the review runs off the loop)."""
        viewer = bridge.viewer_of(tier, lambda: self.owner(label, headers))
        if viewer != "owner" and not await self._off_loop(self.visible, label):
            return None
        return viewer
