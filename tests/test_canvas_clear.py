"""artifacts 2.10.0 (Hector, 30-dec): the Canvas's artifact sits on ECH0's gradient, like the other screens.

The frame is clear (no fill around or under its page, the frame's colour scheme plain) and is told ECH0's theme in a
word on its load and on every change; the viewer pages' side is in features/address/test_viewer.py."""

from pathlib import Path

SCREEN = (Path(__file__).resolve().parents[1] / "ui" / "screen.js").read_text(encoding="utf-8")


def test_the_canvas_frame_has_no_fill_and_a_plain_colour_scheme():
    assert '".s-canvas>gr-frame{--frame-fill:transparent}"' in SCREEN
    assert '".s-canvas>gr-frame::part(iframe){background:transparent;color-scheme:normal}"' in SCREEN
    assert 'holder.replaceChildren(el("style", {}, CLEAR_FRAME), shown);' in SCREEN


def test_the_canvas_frame_is_told_the_theme_on_load_and_on_every_change():
    assert 'shown.addEventListener("gr-load", () => tellTheme(shown));' in SCREEN
    assert '{ ech0: "theme", v: 1, theme: themeWord() }' in SCREEN
    assert 'attributeFilter: ["data-theme"]' in SCREEN
