"""The web gate's answer as the edge keeps it (adapters/peers.py `visible`), security PUBLIC-2: an app is asked of
nix-publish on every request (its answers are forwarded as they come, no digest check), as 0.35.0's `check_public`
ran on every request; a folder artifact's True is kept a little (each file it serves is digest-checked)."""

from types import SimpleNamespace

from backend.adapters import peers as peers_module


def _peers(answers):
    asked = []
    peers = peers_module.Peers(SimpleNamespace(log=SimpleNamespace(debug=lambda *a: None)))

    def call(contract, operation, arguments, timeout):
        asked.append((operation, arguments["name"]))
        return {"visible": answers.pop(0)}

    peers._call = call
    return peers, asked


def test_an_app_is_asked_every_time():
    peers, asked = _peers([True, False])
    assert peers.visible("eco", "/f", cache=False) is True
    assert peers.visible("eco", "/f", cache=False) is False
    assert asked == [("gate.visible", "eco")] * 2


def test_a_folder_artifacts_yes_is_kept_its_ttl():
    peers, asked = _peers([True])
    assert peers.visible("site", "/f") is True
    assert peers.visible("site", "/f") is True
    assert asked == [("gate.visible", "site")]


def test_an_apps_yes_never_fills_the_cache_a_folder_would_read():
    peers, asked = _peers([True, False])
    assert peers.visible("eco", "/f", cache=False) is True
    assert peers.visible("eco", "/f") is False
    assert len(asked) == 2
