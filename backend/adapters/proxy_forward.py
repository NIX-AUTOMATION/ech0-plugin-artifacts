"""How the edge answers and forwards: a reply from ECH0 itself, and the bytes to and from an app with the headers
rewritten (and the layer put in a page that takes it). A part of `Proxy` (proxy.py).
"""

from __future__ import annotations

import asyncio
import os
import secrets
import stat

from ..features.address import handler as bridge
from ..features.layer import handler as vcp
from .proxy_http import NEVER_DOWN, NEVER_UP, STATUS_LINE, package_csp, sandbox, _parse_head, _pipe, _injected_head, _open_app, _plain_response


class Forwarding:
    """Replying and forwarding, mixed into `Proxy` (proxy.py)."""

    async def _reply(self, writer, reply: bridge.Reply, layer: str | None = None, name=None, *,
                     document: bool = False, method: str = "GET") -> None:
        """Write one whole answer of the bridge, streaming its file if any
        (only its `span` when it has one). `layer`: the layer's script
        address, added to an HTML page when `document` is true
        (`_with_layer`). A file swapped after the check for a symlink or
        anything but a regular file raises before the head is written, and
        the connection closes; so does, for a reply with an `ident` (the
        viewer's raw file), any file but the one checked: another
        (st_dev, st_ino), as when a folder on its path was swapped for a
        symlink after `serve_viewer` opened it."""
        reply = self._with_layer(reply, layer, name, document=document, method=method)
        handle = None
        if reply.file is not None:
            # O_NOFOLLOW: a file swapped for a symlink after the check is not
            # read; O_NONBLOCK: a FIFO never holds the loop, and is refused.
            fd = os.open(reply.file, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
            handle = os.fdopen(fd, "rb")
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                handle.close()
                raise OSError(f"{reply.file} is no regular file")
            if reply.ident is not None and (info.st_dev, info.st_ino) != reply.ident:
                handle.close()
                raise OSError(f"{reply.file} is not the file that was checked")
        head = [f"HTTP/1.1 {reply.status}", *(f"{n}: {v}" for n, v in reply.headers), "Connection: close"]
        writer.write(("\r\n".join(head) + "\r\n\r\n").encode("latin-1") + reply.body)
        await writer.drain()
        if handle is None:
            return
        with handle:
            left = None
            if reply.span is not None:
                handle.seek(reply.span[0])
                left = reply.span[1]
            while left is None or left > 0:
                chunk = handle.read(bridge.CHUNK if left is None else min(bridge.CHUNK, left))
                if not chunk:
                    break
                writer.write(chunk)
                await writer.drain()
                if left is not None:
                    left -= len(chunk)

    async def _forward(self, reader, writer, method, target_path, query, version, headers, host, port,
                     name, *, proto: str, local: bool = False, offline: bridge.Reply | None = None,
                     viewer: str = "visitor", layer: str | None = None, document: bool = False,
                     starting: bridge.Reply | None = None, csp_hosts: tuple | None = None) -> None:
        """Forward to the app on `port` and copy both ways. `offline` set
        means host mode: credentials pass, the artifact keeps its origin, and
        a failure answers that page instead of a 502. The app is told
        `viewer` in the one `X-ECH0-Viewer` the proxy sets, and never gets
        the owner cookie. On an upgrade nothing more of the client's goes
        up until the app answered 101; any other answer half-closes the
        app's side, so bytes pipelined after the upgrade never reach it.
        A document request (`document`, `vcp.document_request`) with a
        `layer` (the layer's script address) asks the app for
        `Accept-Encoding: identity`, so its page can carry the layer
        (`_relay_response`); any other request's Accept-Encoding goes as it came.

        First of all, before any connection to the app, a closed control
        address (`bridge.control_route`) answers 403: an exec address for
        every viewer, a command address for anyone but the owner. Then the
        connection counts as open for `name` (`activity`) until it ends,
        however it ends. In host mode, a connection the app refuses while
        the keeper is starting it (`starting(name)`) answers `starting`. `csp_hosts` set (2.6.0): an app with panel
        permissions, whose answers but a 101 carry the package CSP with those internet names, as a store package's."""
        route = bridge.control_route(target_path)
        if route == "exec" or (route == "command" and viewer != "owner"):
            writer.write(_plain_response("403 Forbidden", "ECH0 closed this address."))
            await writer.drain()
            return
        self.activity(name, 1)
        try:
            await self._forward_open(reader, writer, method, target_path, query, version, headers, host, port,
                                     name, proto=proto, local=local, offline=offline, viewer=viewer, layer=layer,
                                     document=document, starting=starting, csp_hosts=csp_hosts)
        finally:
            self.activity(name, -1)

    async def _forward_open(self, reader, writer, method, target_path, query, version, headers, host, port,
                            name, *, proto: str, local: bool, offline: bridge.Reply | None, viewer: str,
                            layer: str | None, document: bool, starting: bridge.Reply | None,
                            csp_hosts: tuple | None = None) -> None:
        """`_forward` past its control check: the forward itself."""
        host_mode = offline is not None
        upgrade = any(n.lower() == "upgrade" for n, _ in headers) and any(
            n.lower() == "connection" and "upgrade" in v.lower() for n, v in headers
        )
        up_blocked = NEVER_UP - {"cookie", "authorization"} if host_mode else NEVER_UP
        passed = []
        for n, v in bridge.strip_viewer_headers(headers):
            if n.lower() in up_blocked:
                continue
            if n.lower() == "cookie":
                v = bridge.strip_owner_cookie(v)
                if v is None:
                    continue
            passed.append((n, v))
        if document and layer is not None:
            passed = [(n, v) for n, v in passed if n.lower() != "accept-encoding"] + [("Accept-Encoding", "identity")]
        upstream_host = f"127.0.0.1:{port}" if isinstance(port, int) else "localhost"
        up_head = [f"{method} {target_path}{query} {version}", f"Host: {upstream_host}"]
        up_head += [f"{n}: {v}" for n, v in passed]
        up_head.append(f"{bridge.VIEWER_HEADER}: {viewer}")
        if upgrade:
            up_head += ["Connection: Upgrade"] + [f"Upgrade: {v}" for n, v in headers if n.lower() == "upgrade"]
        else:
            up_head.append("Connection: close")
        up_head += [
            f"X-Forwarded-Host: {host}",
            f"X-Forwarded-Proto: {proto}",
            f"X-Forwarded-Prefix: /app/{name}",
        ]
        try:
            app_reader, app_writer = await asyncio.wait_for(_open_app(port), 10)
        except (OSError, asyncio.TimeoutError):
            if host_mode and starting is not None and await self._off_loop(self.starting, name) == "starting":
                await self._reply(writer, starting)
                return
            if host_mode:
                await self._reply(writer, offline)
                return
            writer.write(_plain_response("502 Bad Gateway", "La app no responde. Mira sus logs en el panel."))
            await writer.drain()
            return
        app_writer.write(("\r\n".join(up_head) + "\r\n\r\n").encode("latin-1"))
        await app_writer.drain()

        up = None if upgrade else asyncio.ensure_future(_pipe(reader, app_writer))
        try:
            switched = await self._relay_response(app_reader, writer, local, offline, method=method, layer=layer, name=name,
                                         document=document, package=not isinstance(port, int) or csp_hosts is not None,
                                         hosts=tuple(csp_hosts or ()))
            if switched is None:
                return
            if upgrade and switched:
                # WebSocket: until one of the two sides closes.
                up = asyncio.ensure_future(_pipe(reader, app_writer))
                down = asyncio.ensure_future(_pipe(app_reader, writer))
                await asyncio.wait({up, down}, return_when=asyncio.FIRST_COMPLETED)
                down.cancel()
            else:
                if upgrade and app_writer.can_write_eof():
                    app_writer.write_eof()
                await _pipe(app_reader, writer)
        finally:
            if up is not None:
                up.cancel()
            try:
                app_writer.close()
            except OSError as err:
                self.warn(f"the bridge could not close its link to {name}: {err}")

    async def _relay_response(self, app_reader, writer, local: bool = False,
                     offline: bridge.Reply | None = None, *, method: str = "GET", layer: str | None = None,
                     name=None, document: bool = False, package: bool = False, hosts: tuple = ()) -> bool | None:
        """The head of the app's answer, rewritten. `local`: asked for on
        this Mac, and then with an origin of its own (see the module docstring).
        `offline`: host mode (see `_forward`). Whether the app switched
        protocols (101), or None when the client already has a whole answer
        and nothing more is copied: the app's head was cut or broke the
        allowlist (`_parse_head`), and the client got a 502, or the offline
        page in host mode, and nothing of the app's; or the app's page
        carries the layer.

        `layer` set, an HTML page `vcp.framing` accepts is a candidate. For
        a document request (`document`, `vcp.document_request`) it is read
        whole before its first byte goes out (`vcp.read_body`, each read
        within vcp.BODY_WAIT, at most vcp.INJECT_MAX), gets the tag
        (`vcp.inject`) and its Content-Security-Policy amended
        (`vcp.amend_csp`, with a fresh nonce), and goes with one new
        Content-Length and no Transfer-Encoding or Trailer. A document HEAD
        gets the same head with no Content-Length, and nothing is read. Any
        other request gets the candidate as it came. Both carry
        `Vary: Sec-Fetch-Dest` (`vcp.vary`). A page it cannot read goes
        byte for byte as it would without the layer (no Vary), the raw
        bytes read so far first, and the reason is told once per app
        (`_skip`). `package`: a store package's app (host mode only), whose
        answers but a 101 also carry `package_csp`."""
        try:
            head = await asyncio.wait_for(app_reader.readuntil(b"\r\n\r\n"), 120)
            first_line, pairs = _parse_head(head[:-4], STATUS_LINE)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, ConnectionError,
                ValueError):
            if offline is not None:
                await self._reply(writer, offline)
                return None
            writer.write(_plain_response("502 Bad Gateway", "La app cortó la respuesta."))
            await writer.drain()
            return None
        upgraded = first_line.split(" ")[1:2] == ["101"]
        how = None if upgraded or layer is None else vcp.framing(method, int(first_line.split(" ")[1]), pairs)
        body, raw, whole = None, b"", False
        if how is None:
            pass
        elif how[0] == "skip":
            if document:
                self._skip(name, how[1])
        elif not document:
            pairs = vcp.vary(pairs)
        elif method == "HEAD":
            pairs = vcp.vary(_injected_head(pairs, secrets.token_urlsafe(16)))
            whole = True
        else:
            try:
                body = await vcp.read_body(app_reader, how[0], how[1])
            except vcp.Unread as err:
                self._skip(name, err.reason)
                raw = err.raw
        if body is not None:
            nonce = secrets.token_urlsafe(16)
            content_type = next(v for n, v in pairs if n.lower() == "content-type")
            pairs = _injected_head(pairs, nonce)
            body = vcp.inject(body, content_type, layer, self._panels(), nonce)
            pairs = vcp.vary(pairs + [("Content-Length", str(len(body)))])
            whole = True
        if offline is not None:
            # Host mode: its own origin, so its cookies pass, except one
            # scoped to a Domain (every artifact of the user would get it).
            # Nor may it set or clear the owner's cookie.
            pairs = [(n, v) for n, v in pairs if n.lower() != "set-cookie"
                     or not (bridge.has_domain(v) or bridge.names_owner_cookie(v))]
            if upgraded:
                down_head = [first_line] + [f"{n}: {v}" for n, v in pairs]
            else:
                down_head = [first_line] + [f"{n}: {v}" for n, v in pairs if n.lower() not in NEVER_DOWN - {"set-cookie"}]
                down_head += ["Connection: close", "X-Content-Type-Options: nosniff", "Referrer-Policy: no-referrer"]
                if package:
                    down_head.append(f"Content-Security-Policy: {package_csp(self._panels(), (), hosts)}")
        elif upgraded:
            # The WebSocket: its Connection/Upgrade must arrive as they are.
            down_head = [first_line] + [f"{n}: {v}" for n, v in pairs if n.lower() != "set-cookie"]
        else:
            down_head = [first_line] + [f"{n}: {v}" for n, v in pairs if n.lower() not in NEVER_DOWN]
            down_head += [
                "Connection: close",
                f"Content-Security-Policy: {sandbox(local)}",
                "Access-Control-Allow-Origin: *",
                "X-Content-Type-Options: nosniff",
                "Referrer-Policy: no-referrer",
            ]
        writer.write(("\r\n".join(down_head) + "\r\n\r\n").encode("latin-1") + (raw if body is None else body))
        await writer.drain()
        return None if whole else upgraded
