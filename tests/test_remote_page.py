"""The remote control's rules (ui/remote.js), run by node outside a browser (remote_harness.mjs): what the fingers mean,
how what the hand does travels, where the picture is, what is typed, and the video's messages as Computer Screen writes
them. The page itself is test_screen_live.py's."""

from __future__ import annotations

import base64
import json
import re
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REMOTE = HERE.parent / "ui" / "remote.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed here")


def run(*steps):
    done = subprocess.run([NODE, str(HERE / "remote_harness.mjs"), str(REMOTE)], input=json.dumps(steps),
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def fingers(mode, *steps):
    """What was told, in order, all the steps together."""
    return [what for said in run({"touches": mode}, *steps) for what in said]


def names(told):
    out = []
    for what in told:
        if not out or out[-1] != what[0]:
            out.append(what[0])
    return out


TAP = [{"down": [1, 100, 100]}, {"pass": 60}, {"up": 1}]


def test_the_module_is_asked_for_by_the_plugins_version():
    """The page asks for this file by its version, so a browser never keeps yesterday's with today's page."""
    version = json.loads((HERE.parent / "ech0.json").read_text(encoding="utf-8"))["version"]
    assert run({"version": True}) == [[version]]
    screen = (HERE.parent / "ui" / "screen.js").read_text(encoding="utf-8")
    assert re.findall(r"remote\.js\?v=([0-9.]+)", screen) == [version]


# ---- the fingers -----------------------------------------------------------------------------------------------------

def test_a_finger_that_slides_moves_the_pointer_and_presses_nothing():
    told = fingers("trackpad", {"down": [1, 100, 100]}, {"pass": 16}, {"move": [1, 103, 100]}, {"pass": 16},
                   {"move": [1, 120, 104]}, {"pass": 16}, {"move": [1, 140, 104]}, {"up": 1}, {"pass": 1000})
    assert names(told) == ["slide"] and told[-1][1:3] == [20, 0]


def test_taps_are_clicks():
    assert fingers("trackpad", *TAP) == [["click", "left", 1]]
    assert fingers("trackpad", *TAP, {"pass": 90}, *TAP) == [["click", "left", 1], ["click", "left", 2]]
    assert fingers("trackpad", *TAP, {"pass": 600}, *TAP) == [["click", "left", 1], ["click", "left", 1]]


def test_a_tap_and_then_a_finger_that_moves_drags():
    told = fingers("trackpad", *TAP, {"pass": 90}, {"down": [1, 102, 100]}, {"pass": 30}, {"move": [1, 130, 100]},
                   {"pass": 16}, {"move": [1, 150, 100]}, {"up": 1})
    assert names(told) == ["click", "down", "slide", "up"]
    # Held still after the tap: the button is down too, before it moves.
    held = fingers("trackpad", *TAP, {"pass": 90}, {"down": [1, 102, 100]}, {"pass": 200}, {"move": [1, 130, 100]},
                   {"up": 1})
    assert names(held) == ["click", "down", "slide", "up"]


def test_a_long_press_is_the_other_button_or_a_drag():
    assert fingers("trackpad", {"down": [1, 100, 100]}, {"pass": 600}, {"up": 1}) == [["buzz"], ["click", "right", 1]]
    moved = fingers("trackpad", {"down": [1, 100, 100]}, {"pass": 600}, {"move": [1, 130, 100]}, {"up": 1})
    assert names(moved) == ["buzz", "down", "slide", "up"]


def two(y1, y2=None, x1=100, x2=180):
    return [{"move": [1, x1, y1]}, {"move": [2, x2, y2 if y2 is not None else y1]}, {"pass": 16}]


def test_two_fingers_scroll_and_go_on_a_little():
    down = [{"down": [1, 100, 300]}, {"down": [2, 180, 300]}, {"pass": 16}]
    told = fingers("trackpad", *down, *two(280), *two(260), *two(240), *two(220), {"up": 1}, {"up": 2}, {"pass": 1500})
    assert names(told) == ["scroll"]
    by_hand = 80 - 20  # the first step only says it is a scroll
    total = -sum(t[2] for t in told)
    assert total > by_hand and sum(t[1] for t in told) == 0
    # A finger that lands stops it.
    stopped = run({"touches": "trackpad"}, *down, *two(280), *two(260), *two(240), *two(220), {"up": 1}, {"up": 2},
                  {"pass": 60}, {"down": [3, 100, 300]}, {"pass": 1000})
    assert stopped[-3] and all(w[0] != "scroll" for w in stopped[-1])


def test_two_fingers_that_part_zoom_and_a_tap_of_two_is_the_other_button():
    down = [{"down": [1, 150, 300]}, {"down": [2, 200, 300]}, {"pass": 16}]
    told = fingers("trackpad", *down, {"move": [1, 120, 300]}, {"move": [2, 230, 300]}, {"move": [1, 100, 300]},
                   {"move": [2, 250, 300]}, {"up": 1}, {"up": 2})
    assert names(told) == ["pinch"] and told[-1][3] > 1
    assert fingers("trackpad", *down, {"up": 1}, {"up": 2}) == [["click", "right", 1]]


def test_three_fingers_move_the_picture_and_a_tap_of_three_is_the_keyboard():
    down = [{"down": [i, 100 * i, 300]} for i in (1, 2, 3)]
    up = [{"up": i} for i in (1, 2, 3)]
    assert fingers("trackpad", *down, {"pass": 50}, *up) == [["keys"]]
    told = fingers("trackpad", *down, {"pass": 50}, *[{"move": [i, 100 * i + 40, 300]} for i in (1, 2, 3)],
                   *[{"move": [i, 100 * i + 70, 300]} for i in (1, 2, 3)], *up)
    assert names(told) == ["pan"]


def test_direct_touch_goes_where_the_finger_is():
    assert fingers("touch", *TAP) == [["point", 100, 100], ["click", "left", 1]]
    slid = fingers("touch", {"down": [1, 100, 100]}, {"pass": 16}, {"move": [1, 100, 130]}, {"up": 1})
    assert names(slid) == ["glide"]
    dragged = fingers("touch", {"down": [1, 100, 100]}, {"pass": 600}, {"move": [1, 140, 100]}, {"up": 1})
    assert names(dragged) == ["point", "buzz", "point", "down", "point", "up"] and dragged[-2][1:] == [140, 100]


def test_only_to_look_presses_nothing():
    told = fingers("look", *TAP, {"pass": 90}, *TAP, {"down": [1, 100, 100]}, {"pass": 900}, {"move": [1, 150, 100]},
                   {"up": 1}, {"down": [1, 100, 300]}, {"down": [2, 180, 300]}, {"up": 1}, {"up": 2})
    assert names(told) == ["glide"]


def test_a_gesture_the_system_takes_lets_go_and_never_clicks():
    dragging = [*TAP, {"pass": 90}, {"down": [1, 102, 100]}, {"pass": 200}, {"cancel": True}, {"pass": 900}]
    assert fingers("trackpad", *dragging)[1:] == [["down", "left"], ["up", "left"]]
    assert fingers("trackpad", {"down": [1, 100, 100]}, {"pass": 50}, {"cancel": True}, {"pass": 900}) == []


def test_the_mouse_counts_its_clicks():
    assert run({"clicks": [[0, 5, 5, 0], [0, 6, 5, 200], [0, 6, 5, 200], [0, 6, 5, 200], [2, 6, 5, 100],
                           [0, 90, 5, 100], [0, 90, 5, 900]]}) == [[1, 2, 3, 1, 1, 1, 1]]


# ---- how it travels --------------------------------------------------------------------------------------------------

def move(x):
    return {"do": "move", "x": x, "y": 0.5}


def test_what_the_hand_does_goes_at_once_and_joins_while_the_road_is_busy():
    said = run({"hands": {"gap": 24, "most": 2}}, {"add": [move(0.1)]}, {"add": [move(0.2)]}, {"add": [move(0.3)]},
               {"pass": 24}, {"add": [move(0.4)]}, {"pass": 100}, {"add": [move(0.5)]},
               {"add": [{"do": "down", "x": 0.5, "y": 0.5}, {"do": "up", "x": 0.5, "y": 0.5}]},
               {"add": [{"do": "scroll", "dx": 1, "dy": 2}]}, {"add": [{"do": "scroll", "dx": 1, "dy": 3}]},
               {"add": [{"do": "text", "text": "ho"}]}, {"add": [{"do": "text", "text": "la"}]}, {"answer": {"ok": True}})
    assert said[1] == [["call", 1, [move(0.1)]]]                       # the first one waits for nothing
    assert said[2] == said[3] == [] and said[4] == [["call", 2, [move(0.3)]]]  # then the last place, 24 ms later
    assert all(not s for s in said[5:13])                              # two on the way: the rest waits
    assert said[13] == [["call", 3, [move(0.5), {"do": "down", "x": 0.5, "y": 0.5}, {"do": "up", "x": 0.5, "y": 0.5},
                                     {"do": "scroll", "dx": 2, "dy": 5}, {"do": "text", "text": "hola"}]]]


def test_a_refusal_and_a_cut_road_are_told_once_each():
    said = run({"hands": {"gap": 0, "most": 1}}, {"add": [move(0.1)]}, {"answer": {"ok": False, "why": "prompt"}},
               {"add": [move(0.2)]}, {"answer": "error"}, {"add": [move(0.3)]}, {"answer": {"ok": True}})
    assert said[2] == [["told", "prompt"]] and said[4] == [["told", "error"]] and said[6] == []


def test_with_an_older_computer_whole_actions_go():
    at = {"x": 0.5, "y": 0.25}
    assert run({"whole": [move(0.1), {"do": "down", **at}, {"do": "up", **at},
                          {"do": "down", "clicks": 2, **at}, {"do": "up", "clicks": 2, **at},
                          {"do": "down", "button": "right", **at}, {"do": "up", "button": "right", **at},
                          {"do": "down", **at}, {"do": "move", "x": 0.8, "y": 0.9}, {"do": "up", "x": 0.8, "y": 0.9},
                          {"do": "scroll", "dx": 0, "dy": 10}, {"do": "scroll", "dx": 0, "dy": 62},
                          {"do": "key", "key": "esc"}, {"do": "key", "key": "c", "mods": ["cmd"]},
                          {"do": "text", "text": "ñ"}, {"do": "release"}]}) == [[
        {"accion": "click", **at}, {"accion": "dclick", **at}, {"accion": "rclick", **at},
        {"accion": "drag", **at, "x2": 0.8, "y2": 0.9}, {"accion": "scroll", "dy": 3, "x": 0.8, "y": 0.9},
        {"accion": "key", "key": "esc"}, {"accion": "hotkey", "keys": "cmd+c"}, {"accion": "type", "text": "ñ"}]]


# ---- the picture, the keys and the video's messages ------------------------------------------------------------------

def test_the_picture_fits_grows_where_the_fingers_are_and_follows_the_pointer():
    said = run({"view": [400, 800, 1600, 900]}, {"at": [200, 400]}, {"at": [200, 100]}, {"pinch": [100, 400, 2]},
               {"at": [100, 400]}, {"pan": [9999, 9999]}, {"follow": [1, 0.5]}, {"follow": [0, 0]},
               {"pinch": [200, 400, 0.01]})
    assert said[0] == [[1, 0, 287.5]]                     # the whole of it, in the middle
    assert said[1] == [{"x": 0.5, "y": 0.5}] and said[2] == [None]  # above the picture there is nothing
    assert said[3][0][0] == 2 and said[4] == [{"x": 0.25, "y": 0.5}]  # what was under the fingers stays there
    assert said[5][0][1:] == [0, 175]                     # never an empty band the picture could fill
    assert said[6] == [[400, 400]] and said[7] == [[0, 175]]
    assert said[8] == [[1, 0, 287.5]]


def test_what_a_phone_types_whatever_way_it_does():
    was = "_" * 8
    pairs = [[was, was + "a"], [was + "holq", was + "hola "], [was, was[:-1]], [was + "né", was + "niño"],
             [was + "👍🏽", was], [was, was + "dictado entero"]]
    assert [s[0] for s in run(*[{"diff": p} for p in pairs])] == [
        {"gone": 0, "text": "a"}, {"gone": 1, "text": "a "}, {"gone": 1, "text": ""}, {"gone": 1, "text": "iño"},
        {"gone": 1, "text": ""}, {"gone": 0, "text": "dictado entero"}]


def test_the_keys_of_a_real_keyboard():
    def one(apple=False, **event):
        return run({"key": event, "apple": apple})[0][0]

    assert one(key="a", code="KeyA") is None and one(key="á", code="KeyA", altKey=True) is None  # the field takes it
    assert one(key="Shift", code="ShiftLeft", shiftKey=True) is None
    assert one(key="Enter", code="Enter") == {"do": "key", "key": "return"}
    assert one(key="Tab", code="Tab", shiftKey=True) == {"do": "key", "key": "tab", "mods": ["shift"]}
    # Ctrl is what ⌘ is on another keyboard: Ctrl+C copies there too.
    assert one(key="c", code="KeyC", ctrlKey=True) == {"do": "key", "key": "c", "mods": ["cmd"]}
    assert one(True, key="c", code="KeyC", ctrlKey=True) == {"do": "key", "key": "c", "mods": ["ctrl"]}
    assert one(True, key="Z", code="KeyZ", metaKey=True, shiftKey=True) == {"do": "key", "key": "z",
                                                                            "mods": ["cmd", "shift"]}
    assert one(key="F5", code="F5") == {"do": "key", "key": "f5"}


def test_the_videos_messages_come_whole_however_they_are_cut():
    def message(kind, body):
        return struct.pack(">IB", len(body) + 1, kind) + body

    sent = message(0, b'{"view":"a"}') + message(5, b"") + message(3, b"\x00\x00\x00\x07" * 90) + message(5, b"")
    whole = [[0, '{"view":"a"}'], [5, ""], [3, "\x00\x00\x00\x07" * 90], [5, ""]]
    for size in (len(sent), 1, 4, 5, 6, 7, 64):
        pieces = [base64.b64encode(sent[i:i + size]).decode() for i in range(0, len(sent), size)]
        assert run({"messages": pieces}) == [whole], size
