"""Every peer answer that opens or closes something is believed only from the provider the directory NAMES for the
contract while it is ready (`ctx.principal`, SEAMS.md 16:37, 16:38). With nobody named (the carried provider starting,
stopped or held, or a home provider the directory does not name) nothing is asked and the closed side is taken."""

from types import SimpleNamespace

from backend.adapters import peers as peers_module


class _Unavailable(Exception):
    pass


def _ctx(named):
    asked = []

    def call(contract, version, operation, arguments, plugin=None, timeout=None, requester=None):
        asked.append((contract, operation, plugin))
        if operation == "gate.visible":
            return {"visible": True}
        if operation == "owner_session.check":
            return True
        if operation == "identity.get":
            return {"signed_in": True, "owner": {"slug": "o", "hostname": "o.nix-ai.com"}}
        if operation == "plan.get":
            return {"locked": False}
        return None

    ctx = SimpleNamespace(log=SimpleNamespace(debug=lambda *a: None), Unavailable=_Unavailable, call=call,
                          principal=lambda contract, version: named.get(contract))
    return ctx, asked


def test_with_nobody_named_nothing_is_asked_and_everything_is_closed(monkeypatch):
    monkeypatch.delenv(peers_module.DEV_FLAG, raising=False)
    ctx, asked = _ctx({})
    peers = peers_module.Peers(ctx)
    assert peers.visible("site", "/f") is False
    assert peers.owner("site", "token") is False
    assert peers.refresh_account() is None
    assert peers.apps_allowed() is False
    assert peers.holds_entry("site") is True
    assert asked == []


def test_only_the_named_provider_is_asked(monkeypatch):
    monkeypatch.delenv(peers_module.DEV_FLAG, raising=False)
    named = {"nix.publish": "nix-publish", "nix.entry": "nix-tunnel", "nix.account": "nix-sign-in"}
    ctx, asked = _ctx(named)
    peers = peers_module.Peers(ctx)
    assert peers.visible("site", "/f") is True
    assert peers.owner("site", "token") is True
    assert peers.refresh_account()["hostname"] == "o.nix-ai.com"
    assert peers.apps_allowed() is True
    assert asked and all(plugin == named[contract] for contract, _op, plugin in asked)
