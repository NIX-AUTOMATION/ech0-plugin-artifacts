"""Computer Screen's page (Artefactos › Computer Screen, #pantalla), drawn by the real screen script (ui/screen.js) and
its module (ui/remote.js) outside a browser (tests/screen_harness.js), with Computer Screen's contract answered as
`nix.screen@1` says: the live picture comes from where `live_view.get` says, «Controlar» turns the control on and takes
the whole window, what the owner's hands do there goes to the computer, and leaving turns the control off. This small
document decodes no video, so the page draws the stream of pictures, as an old browser does; the rules of the hands are
test_remote_page.py's."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCREEN = HERE.parent / "ui" / "screen.js"
NODE = shutil.which("node")
BLANK = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"
WHERE = {"stream": "/pantalla/stream", "frame": "/pantalla/frame", "lasts": 600, "video": "/pantalla/video",
         "seen": "/pantalla/seen", "hands": "live",
         "displays": [{"id": 1, "main": True, "builtin": True, "width": 1280, "height": 640}]}
# A Computer Screen from before 1.2.0: the pictures, and one whole action at a time.
BEFORE = {"stream": "/pantalla/stream", "frame": "/pantalla/frame", "lasts": 600}
LIVE = "nix.screen@1 live_view.get"
INPUT = "nix.screen@1 remote_control.input"
HANDS = "nix.screen@1 remote_control.live"
SWITCH = "nix.screen remote_control.set"
ON = {"on": True, "disponible": True}
OFF = {"on": False, "disponible": True}
STAGE = 'div[role="img"]'
PICTURE = 'img[draggable="false"]'
CONTROL = {"event": "click", "on": 'gr-button[variant="primary"]', "look": True}
# The picture as laid out: a stage 1000 x 600 whose top is 100, the display 1280 x 640 (so the picture is 1000 x 500,
# its top at 150): the page's (500, 400) is the display's middle.
LAYOUT = [{"layout": STAGE, "rect": {"left": 0, "top": 100, "width": 1000, "height": 600}},
          {"layout": PICTURE, "props": {"naturalWidth": 1280, "naturalHeight": 640}}, {"event": "load", "on": PICTURE}]

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed here")


def draw(tmp_path, *, remote=OFF, where=WHERE, actions=(), lang="es", share=None, answers=None, session=None):
    spec = {"screen": "artifacts", "view": "pantalla", "lang": lang,
            "local": {"remote": remote, "share": share or {"public_url": None}},
            "answers": {LIVE: where, INPUT: {"ok": True, "cursor": None}, HANDS: {"ok": True}, **(answers or {})},
            "actions": list(actions), **({"session": session} if session is not None else {})}
    path = tmp_path / "spec-pantalla.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    run = subprocess.run([NODE, "--experimental-vm-modules", str(HERE / "screen_harness.js"), str(SCREEN), str(path)], capture_output=True,
                         text=True, timeout=60, env={**os.environ, "TZ": "UTC"})
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def walk(node):
    if isinstance(node, str):
        return
    yield node
    for c in node["c"]:
        yield from walk(c)


def words(node):
    if isinstance(node, str):
        return node
    return "".join(words(c) for c in node["c"])


def find(page, tag):
    return [n for n in walk(page) if n["t"] == tag]


def sent(out, name=HANDS):
    """What reached the computer: the events of every remote_control.live call, in order."""
    if name == INPUT:
        return [args for called, args in out["calls"] if called == INPUT]
    return [event for called, args in out["calls"] if called == HANDS for event in args["events"]]


def switched(out):
    return [args["on"] for name, args in out["calls"] if name == SWITCH]


def headings(node):
    return [n["a"]["heading"] for n in walk(node) if "heading" in n["a"]]


def at(kind, x, y, pointer="mouse", ident=1, **more):
    down = {"pointerdown": 1, "pointermove": 1}.get(kind, 0) if pointer == "touch" else 0
    return {"event": kind, "on": STAGE, "init": {"pointerId": ident, "pointerType": pointer, "isTrusted": True,
                                                 "button": -1 if kind == "pointermove" else 0, "buttons": down,
                                                 "clientX": x, "clientY": y, "cancelable": True, **more}}


def press(x, y, **more):
    return [at("pointerdown", x, y, **more), at("pointerup", x, y, **more)]


def key(**init):
    return {"event": "keydown", "on": "textarea", "init": {"isTrusted": True, **init}}


def pictures(node):
    return [n["a"]["src"] for n in find(node, "img") if n["a"].get("draggable") and n["a"].get("src", "").startswith("/")]


def test_the_picture_comes_from_where_computer_screen_says(tmp_path):
    out = draw(tmp_path)
    assert [LIVE, {}] in out["calls"]
    assert len(pictures(out["page"])) == 1 and pictures(out["page"])[0].startswith("/pantalla/stream?v=")
    text = words(out["page"])
    assert "Úsala desde aquí como si la tuvieras delante." in text and "Controlar" in text
    assert "pronto" not in text.lower() and not find(out["page"], "gr-chip")  # no «Pronto» any more
    # Another provider's address is followed as given: the page knows no path of its own.
    other = draw(tmp_path, where={"stream": "/otra/vista?w=1", "frame": None, "lasts": 60})
    assert pictures(other["page"])[0].startswith("/otra/vista?w=1&v=")
    # Only a path on this same address: never another site's.
    for foreign in ("https://elsewhere.example/stream", "//elsewhere.example/stream", None):
        page = draw(tmp_path, where={"stream": foreign, "frame": None, "lasts": 600})["page"]
        assert not pictures(page) and "La imagen en vivo no está disponible ahora" in headings(page)


def test_the_band_keeps_share_and_the_page_controls_only_when_it_can(tmp_path):
    out = draw(tmp_path, share={"public_url": "https://hector.nix.cm/s/abc"},
               actions=[{"screen": "refresh", "look": True}])
    end = out["steps"][0]["end"]
    assert [n["a"].get("label") for n in find(end, "gr-popover")] == ["Compartir Computer Screen"]
    assert "hector.nix.cm/s/abc" in words(end) and not find(end, "gr-menu-item")
    # Without the computer's hands here (no Computadora): the picture is only to look at.
    lone = draw(tmp_path, remote={"on": False, "disponible": False})
    assert "Solo ver." in words(lone["page"]) and "Controlar" not in words(lone["page"])


def test_nothing_reaches_the_computer_before_the_person_controls(tmp_path):
    out = draw(tmp_path, actions=[*LAYOUT, *press(500, 400), {"event": "wheel", "on": STAGE, "init": {
        "deltaY": 72, "deltaX": 0, "deltaMode": 0, "clientX": 500, "clientY": 400, "isTrusted": True}},
        key(key="Enter", code="Enter"),
        {"layout": "textarea", "props": {"value": "hola"}},
        {"event": "input", "on": "textarea", "init": {"isTrusted": True}}])
    assert sent(out) == [] and sent(out, INPUT) == [] and switched(out) == []


def test_control_takes_the_window_and_gives_it_back(tmp_path):
    out = draw(tmp_path, actions=[*LAYOUT, CONTROL, {"screen": "leave", "look": True}, {"wait": 200}])
    on = out["steps"][len(LAYOUT)]
    over = [n for n in walk(on["over"]) if "r-full" in n["a"].get("class", "")]
    assert len(over) == 1 and not pictures(on["page"])     # the picture is over everything, no longer in the page
    said = {n["a"].get("aria-label") for n in walk(over[0])}
    assert {"Dejar de controlar", "Acercar o ver todo", "Teclado", "Ajustes"} <= said
    after = out["steps"][len(LAYOUT) + 1]
    assert not any("r-full" in n["a"].get("class", "") for n in walk(after["over"]))
    assert switched(out) == [True, False]                  # off again by itself, and what was held is let go there


def test_a_hand_on_the_picture_reaches_the_computer_as_it_moves(tmp_path):
    middle = {"x": 0.5, "y": 0.5}
    pause = {"wait": 40}
    out = draw(tmp_path, actions=[
        *LAYOUT, CONTROL, *LAYOUT[:1], {"event": "load", "on": PICTURE},
        at("pointermove", 250, 275), pause,
        at("pointerdown", 500, 400, buttons=1), at("pointerup", 500, 400), pause,       # a click
        at("pointerdown", 750, 525, button=2, buttons=2), at("pointerup", 750, 525, button=2), pause,
        at("pointerdown", 250, 275, buttons=1), pause, at("pointermove", 500, 400, buttons=1), pause,
        at("pointerup", 500, 400), pause,                                               # a drag, live
        {"event": "wheel", "on": STAGE, "init": {"deltaY": 72, "deltaX": 0, "deltaMode": 0, "clientX": 500,
                                                 "clientY": 400, "isTrusted": True}}, pause,
        key(key="Enter", code="Enter"), pause, key(key="Tab", code="Tab", shiftKey=True), pause,
        key(key="a", code="KeyA"),                                                      # a letter: the field takes it
        {"layout": "textarea", "props": {"value": "_" * 40 + "ñu"}},
        {"event": "input", "on": "textarea", "init": {"isTrusted": True}}, pause,
        {**at("pointermove", 900, 400), "init": {**at("pointermove", 900, 400)["init"], "isTrusted": False}}, pause,
    ])
    left, right = {"button": "left", "clicks": 1}, {"button": "right", "clicks": 1}
    corner, other = {"x": 0.25, "y": 0.25}, {"x": 0.75, "y": 0.75}
    assert sent(out) == [
        {"do": "move", **corner},
        {"do": "down", **middle, **left}, {"do": "up", **middle, **left},
        {"do": "down", **other, **right}, {"do": "up", **other, **right},
        {"do": "down", **corner, **left}, {"do": "move", **middle}, {"do": "up", **middle, **left},
        {"do": "scroll", "dx": 0, "dy": -72, **middle},
        {"do": "key", "key": "return"}, {"do": "key", "key": "tab", "mods": ["shift"]}, {"do": "text", "text": "ñu"},
    ]                                                      # and what a program did by itself moved nothing
    numbers = [args["n"] for name, args in out["calls"] if name == HANDS]
    assert numbers == list(range(1, len(numbers) + 1))
    assert len({args["view"] for name, args in out["calls"] if name == HANDS}) == 1
    assert sent(out, INPUT) == []


def test_with_an_older_computer_screen_whole_actions_go(tmp_path):
    out = draw(tmp_path, where=BEFORE, actions=[*LAYOUT, CONTROL, *LAYOUT[:1], *press(500, 400), {"wait": 40},
                                                key(key="Enter", code="Enter"), {"wait": 40}])
    assert sent(out) == [] and [a["accion"] for a in sent(out, INPUT)] == ["click", "key"]


def test_the_stream_stops_when_the_page_is_left(tmp_path):
    out = draw(tmp_path, actions=[
        {"screen": "hide", "view": "", "look": True},        # another view put away: nothing to do here
        {"screen": "hide", "view": "pantalla", "look": True},
        {"screen": "resume", "view": "pantalla", "look": True},
        {"screen": "leave", "look": True},
    ])

    def src(node):
        return next(n["a"]["src"] for n in find(node, "img") if n["a"].get("style") is None or "display" in n["a"]["style"])

    first = src(out["page"])
    seen = [src(step["page"]) for step in out["steps"]]
    assert seen[0] == first and seen[1] == BLANK and seen[3] == BLANK
    assert seen[2].startswith("/pantalla/stream?v=") and seen[2] != first  # opened again, as a new connection
    assert all(step["calls"] == [] for step in out["steps"])


def test_a_live_change_is_patched_in_place(tmp_path):
    out = draw(tmp_path, actions=[*LAYOUT, {"remote": ON}, {"screen": "refresh", "look": True},
                                  {"screen": "refresh", "view": "", "look": True}])
    step = out["steps"][len(LAYOUT) + 1]
    assert step["result"] is True and pictures(step["page"]) == pictures(out["page"])  # the stream goes on
    # The control is on from another screen of theirs: said here, with the way to end it.
    assert "Tu computadora se está controlando a distancia." in words(step["page"])
    assert "Apagar el control" in words(step["page"]) and "Controlar" in words(step["page"])
    assert out["steps"][-1].get("result") is False  # any other view is drawn again, as always


def notes(node):
    return [words(n) for n in walk(node) if n["a"].get("role") == "status"]


# Why the computer did not do it: `why` of remote_control.live's answer, or the door's own refusal, and what is read.
REFUSALS = [
    ({"ok": False, "why": "prompt"},
     "Tu computadora pide una contraseña o tu huella: eso se contesta en ella misma.",
     "Your computer is asking for a password or your fingerprint: answer that on the computer itself."),
    ({"ok": False, "why": "permission"},
     "Falta el permiso de Accesibilidad para ECH0 en los Ajustes de tu computadora.",
     "ECH0 is missing the Accessibility permission in your computer's Settings."),
    ({"ok": False, "why": "display"}, "Esa pantalla ya no está conectada.", "That display is no longer connected."),
    ({"ok": False, "why": "unavailable"},
     "El control de tu computadora no está listo ahora. Vuelve a intentarlo en un momento.",
     "Your computer's control isn't ready now. Try again in a moment."),
    ({"$reject": "the screen tool was moving the mouse or typing a moment ago, so nothing was done: press it again"},
     "Tu IA está usando el ratón ahora. Espera un momento.", "Your AI is using the mouse now. Wait a moment."),
    ({"ok": False, "why": "failed"}, "Eso no se pudo hacer en tu computadora.",
     "That couldn't be done on your computer."),
]


@pytest.mark.parametrize(("refusal", "es", "en"), REFUSALS)
def test_what_was_not_done_says_why(tmp_path, refusal, es, en):
    for lang, said in (("es", es), ("en", en)):
        out = draw(tmp_path, lang=lang, answers={HANDS: refusal},
                   actions=[*LAYOUT, CONTROL, *LAYOUT[:1], *press(500, 400), {"wait": 60, "look": True}])
        assert said in notes(out["steps"][-1]["over"])
        did = [e["do"] for e in sent(out)]
        assert did[0] == "down" and "up" in did and len(did) < 6  # tried once, never in a loop


def test_a_control_that_turned_itself_off_comes_back_with_the_next_click(tmp_path):
    out = draw(tmp_path, answers={HANDS: {"ok": False, "why": "off"}}, remote=ON,
               actions=[*LAYOUT, CONTROL, *LAYOUT[:1], *press(500, 400), {"wait": 60}, {"screen": "leave"}])
    assert switched(out)[:2] == [True, True]


def test_on_the_computer_it_shows_there_is_nothing_to_control(tmp_path):
    """Opened on the very computer it shows, its own mouse and keys are at hand: the picture is only to look at.
    Through the owner's address from elsewhere (the tunnel), or with no session to read, «Controlar» is there."""
    here = draw(tmp_path, session={"remote": False})
    assert "Es esta misma computadora. Contrólala desde tu teléfono o desde otra." in words(here["page"])
    assert not [b for b in find(here["page"], "gr-button") if b["a"].get("variant") == "primary"]
    assert pictures(here["page"])
    for session in ({"remote": True}, None):
        assert "Controlar" in words(draw(tmp_path, session=session)["page"])


def test_without_a_live_view_the_page_says_so(tmp_path):
    """A Computer Screen from before live_view.get (404), or none here: the shared link still shows the screen."""
    link = "https://hector.nix.cm/s/abc"
    for where in ("missing", {"stream": None, "frame": None, "lasts": None}):
        page = draw(tmp_path, where=where, share={"public_url": link})["page"]
        assert not pictures(page)
        assert "La imagen en vivo no está disponible ahora" in headings(page)
        assert "Abrir la pantalla compartida" in words(page)


@pytest.mark.parametrize("lang", ["es", "en"])
def test_what_the_page_says_has_no_internal_names(tmp_path, lang):
    out = draw(tmp_path, lang=lang, actions=[*LAYOUT, CONTROL])
    whole = [out["page"], out["steps"][-1]["over"], out["steps"][-1]["end"]]
    said = " ".join(words(n) for part in whole for n in walk(part) if n["t"] != "style" and not find(n, "style"))
    said += " ".join(v for part in whole for n in walk(part) for k, v in n["a"].items()
                     if k in ("aria-label", "label", "heading", "title"))
    for name in ("nix.", "live_view", "remote_control", "pantalla/", "Mac"):
        assert name not in said
    if lang == "en":
        assert "Stop controlling" in said and "Keyboard" in said and "Shortcuts" in said
