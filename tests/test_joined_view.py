"""Artefactos' joined view (Orbit E6): the list with a filter per computer, drawn by the real screen script
(ui/screen.js) outside a browser (tests/screen_harness.js), with a stand-in for `nix.orbit@1` that answers
`view.items` exactly as the contract says. Without Orbit, or with this computer alone, the list must be exactly what it
was before the joined view (tests/screen_today/, drawn by the script before it)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
PLUGIN = HERE.parent
SCREEN = PLUGIN / "ui" / "screen.js"
CASES = json.loads((HERE / "screen_cases.json").read_text(encoding="utf-8"))
DEVICES = CASES["devices"]
SET = "artifacts"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed here")


def draw(scenario, *, lang="es", clicks=(), operations=("devices.list", "view.items"), answer=None, twice=None,
         tmp_path):
    """The screen as drawn: {calls, page, after}. `scenario` is a case of screen_cases.json, "missing" (no Orbit) or
    "error" (Orbit refuses). `twice`: drawn twice at once (screen_harness.js), {"order", "after"}; `page` is the
    drawing left on screen and `first` the other."""
    if scenario == "missing":
        orbit = None
    else:
        got = answer if answer is not None else CASES[SET]["answers"].get(scenario, "error")
        orbit = {"operations": list(operations), "answers": {SET: got}}
    spec = {"screen": "artifacts", "view": "", "lang": lang, "orbit": orbit, "local": CASES[SET]["local"],
            "clicks": [DEVICES.get(c, c) for c in clicks], **({"twice": twice} if twice else {})}
    path = tmp_path / f"spec-{scenario}-{lang}.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    run = subprocess.run([NODE, str(HERE / "screen_harness.js"), str(SCREEN), str(path)], capture_output=True, text=True,
                         timeout=60, env={**os.environ, "TZ": "UTC"})
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def today(lang):
    return json.loads((HERE / "screen_today" / f"{SET}-{lang}.json").read_text(encoding="utf-8"))["page"]


def walk(node):
    if isinstance(node, str):
        return
    yield node
    for c in node["c"]:
        yield from walk(c)


def texts(node):
    if isinstance(node, str):
        return [node] if node.strip() else []
    return [t for c in node["c"] for t in texts(c)]


def words(node):
    return "".join(texts(node)).strip()


def find(page, tag, **attrs):
    return [n for n in walk(page) if n["t"] == tag and all(n["a"].get(k) == v for k, v in attrs.items())]


def chips(page):
    group = find(page, "gr-stack", role="group")
    assert len(group) == 1
    return [(words(c), c["a"].get("value"), c["a"].get("dot"), "pressed" in c["a"]) for c in group[0]["c"]]


def section(page, heading):
    found = [s for s in find(page, "gr-stack") if s["c"] and not isinstance(s["c"][0], str)
             and s["c"][0]["t"] == "gr-section-title" and words(s["c"][0]) == heading]
    assert len(found) == 1, heading
    return found[0]


def label_of(page, title):
    row = find(page, "gr-preview-row", heading=title)
    assert row, title
    spans = [c for c in row[0]["c"] if not isinstance(c, str) and c["a"].get("slot") == "sub"
             and any(not isinstance(x, str) and x["t"] == "gr-chip" for x in c["c"])]
    return [words(x) for s in spans for x in s["c"] if not isinstance(x, str)]


def all_text(page):
    out = list(texts(page))
    for n in walk(page):
        out += [v for k, v in n["a"].items() if k in ("heading", "label", "aria-label", "description", "note", "content")]
    return out


# ── exactly as before ──────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("lang", ["es", "en"])
def test_without_orbit_the_list_is_exactly_as_before(tmp_path, lang):
    drawn = draw("missing", lang=lang, tmp_path=tmp_path)
    assert drawn["page"] == today(lang)
    assert not [c for c in drawn["calls"] if c[0].startswith("nix.orbit")]


@pytest.mark.parametrize("lang", ["es", "en"])
def test_with_this_computer_alone_and_nothing_shared_the_list_is_exactly_as_before(tmp_path, lang):
    drawn = draw("one", lang=lang, tmp_path=tmp_path)
    assert drawn["page"] == today(lang)
    assert ["nix.orbit@1 view.items", {"set": SET}] in drawn["calls"]


def test_an_older_orbit_without_view_items_or_one_that_refuses_changes_nothing(tmp_path):
    older = draw("three", operations=("devices.list",), tmp_path=tmp_path)
    assert older["page"] == today("es")
    assert not [c for c in older["calls"] if c[0] == "nix.orbit@1 view.items"]
    assert draw("error", tmp_path=tmp_path)["page"] == today("es")
    broken = {"devices": [{"device": DEVICES["office"], "name": "Oficina", "relation": "own", "here": False, "on": True,
                           "state": "live", "as_of": None, "items": []}]}  # no device is this one
    assert draw("broken", answer=broken, tmp_path=tmp_path)["page"] == today("es")


# ── drawn twice at once ────────────────────────────────────────────────────────────────────────────────────────────
# nix-ui's shell draws a screen again, off screen, when a live change comes while it still loads (shell.js
# `revalidate`), and swaps that second drawing in: the page left on screen is the second one. Both drawings share the
# one joined view; whichever's answer from Orbit comes first, the page on screen must end up joined.
@pytest.mark.parametrize("order", [[0, 1], [1, 0]], ids=["first-answered-first", "second-answered-first"])
def test_two_drawings_with_both_loads_in_flight_the_page_left_shows_the_joined_view(tmp_path, order):
    once = draw("three", clicks=("laptop",), tmp_path=tmp_path)
    twice = draw("three", clicks=("laptop",), twice={"order": order, "after": False}, tmp_path=tmp_path)
    assert len([c for c in twice["calls"] if c[0] == "nix.orbit@1 view.items"]) == 2
    assert twice["page"] == once["page"]
    assert chips(twice["page"])[0] == ("Todas", "", None, True)
    assert twice["first"] == once["page"]  # the drawing put away is whole too, never half joined
    assert twice["after"] == once["after"]  # and the filter on the page left works


def test_a_second_drawing_once_the_first_one_s_answer_came_shows_the_joined_view(tmp_path):
    once = draw("three", tmp_path=tmp_path)
    twice = draw("three", twice={"order": [0, 1], "after": True}, tmp_path=tmp_path)
    assert twice["page"] == once["page"] and twice["first"] == once["page"]


# ── three computers, one of them off ───────────────────────────────────────────────────────────────────────────────
def test_three_computers_one_off_a_filter_per_computer_this_one_first_the_off_one_grey(tmp_path):
    page = draw("three", tmp_path=tmp_path)["page"]
    assert chips(page) == [("Todas", "", None, True), ("Estudio", DEVICES["here"], "live", False),
                           ("Oficina", DEVICES["office"], "live", False), ("Portátil", DEVICES["laptop"], "idle", False)]
    group = find(page, "gr-stack", role="group")[0]
    assert group["a"]["aria-label"] == "Computadoras"
    # the filter heads the list; the rest is today's list, each artifact saying where it lives
    assert page["c"][0]["c"][0]["c"][0]["c"][0] is group
    assert label_of(page, "Notas") == ["Estudio", "Oficina"]
    assert label_of(page, "Informe") == ["Estudio"]
    assert label_of(page, "foto.png") == ["Estudio"]  # a loose file never travels: it lives here only
    # what only the other computers have, read-only, under a plain title
    away = section(page, "En tus otras computadoras")
    rows = find(away, "gr-row")
    assert [(r["c"][0], [words(c) for c in r["c"][1:]]) for r in rows] == [("Presupuesto 2027", ["Oficina"]), ("Viaje a Ponce", ["Portátil"])]


def test_an_item_from_another_computer_is_drawn_read_only_with_no_arrow_and_no_action(tmp_path):
    page = draw("three", tmp_path=tmp_path)["page"]
    row = find(page, "gr-row")[0]
    # pinned: the whole drawing of an item that lives elsewhere (Graphite's gr-preview-row `disabled` replaces it)
    assert row == {"t": "gr-row", "a": {"disabled": ""}, "c": ["Presupuesto 2027",
                   {"t": "gr-chip", "a": {"slot": "meta", "static": ""}, "c": ["Oficina"]}]}
    # and of the label of an item of this computer
    notas = find(page, "gr-preview-row", heading="Notas")[0]
    assert {"t": "span", "a": {"slot": "sub"}, "c": [{"t": "gr-chip", "a": {"static": ""}, "c": ["Estudio"]},
                                                     {"t": "gr-chip", "a": {"static": ""}, "c": ["Oficina"]}]} in notas["c"]


def test_choosing_a_computer_shows_only_what_it_has_without_leaving_the_screen(tmp_path):
    drawn = draw("three", clicks=("laptop", "here", ""), tmp_path=tmp_path)
    laptop, here, every = (a["page"] for a in drawn["after"])
    assert chips(laptop)[3] == ("Portátil", DEVICES["laptop"], "idle", True) and not chips(laptop)[0][3]
    assert [h["a"]["heading"] for h in find(laptop, "gr-preview-row")] == ["Plan del trimestre"]
    assert label_of(laptop, "Plan del trimestre") == ["En todas"]
    rows = find(section(laptop, "Portátil"), "gr-row")
    assert [r["c"][0] for r in rows] == ["Viaje a Ponce"]
    assert not find(laptop, "gr-section-title") or "Fijados" not in [words(t) for t in find(laptop, "gr-section-title")]
    # this computer: today's list with its labels, and nothing from the others
    assert chips(here)[1][3] and not find(here, "gr-row")
    assert {h["a"]["heading"] for h in find(here, "gr-preview-row")} >= {"Computer Screen", "Notas", "Informe"}
    # «Todas» again: everything
    assert chips(every)[0][3] and len(find(every, "gr-row")) == 2
    assert not [c for c in drawn["calls"] if c[0] == "go"]  # never left the screen


def test_a_computer_that_cannot_be_seen_shows_only_a_centred_title(tmp_path):
    drawn = draw("unavailable", clicks=("laptop",), tmp_path=tmp_path)
    page = drawn["after"][0]["page"]
    stack = page["c"][0]["c"][0]["c"][0]
    assert [c["t"] for c in stack["c"]] == ["gr-stack", "gr-state"]
    state = stack["c"][1]
    assert state["a"] == {"heading": "No se puede ver Portátil ahora", "kind": "empty"} and words(state) == ""


# ── shared by another person ───────────────────────────────────────────────────────────────────────────────────────
def test_a_shared_computer_says_it_is_shared_and_its_items_say_whose_they_are(tmp_path):
    page = draw("shared", tmp_path=tmp_path)["page"]
    assert chips(page) == [("Todas", "", None, True), ("Estudio", DEVICES["here"], "live", False),
                           ("Casa · compartida", DEVICES["ana"], "live", False)]
    rows = find(section(page, "Casa · Ana Prueba"), "gr-row")
    assert [(r["c"][0], [words(c) for c in r["c"][1:]]) for r in rows] == [("Recetas de la abuela", ["Casa · Ana Prueba"])]
    assert label_of(page, "Notas") == ["Estudio"]  # one own computer: never «En todas»
    shown = all_text(page)
    assert not any("ana" == t or "@ana" in t for t in shown)  # the owner's handle is an identifier: never shown


def test_a_shared_computer_without_its_owners_name_says_shared_and_a_name_is_only_text(tmp_path):
    answer = json.loads(json.dumps(CASES[SET]["answers"]["shared"]))
    answer["devices"][1]["owner_name"] = ""
    page = draw("shared", answer=answer, tmp_path=tmp_path)["page"]
    assert [r["c"][1]["c"] for r in find(page, "gr-row")] == [["Casa · compartida"]]
    answer["devices"][1]["owner_name"] = "<b>Ana</b>"
    answer["devices"][1]["items"][0]["title"] = "<img src=x onerror=alert(1)>"
    page = draw("shared", answer=answer, tmp_path=tmp_path)["page"]
    assert not find(page, "b") and not find(page, "img", src="x")
    assert find(page, "gr-row")[0]["c"][0] == "<img src=x onerror=alert(1)>"


# ── words ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_in_english_and_never_an_internal_name(tmp_path):
    drawn = draw("three", lang="en", clicks=("laptop",), tmp_path=tmp_path)
    page = drawn["page"]
    assert [c[0] for c in chips(page)] == ["All", "Estudio", "Oficina", "Portátil"]
    assert find(page, "gr-stack", role="group")[0]["a"]["aria-label"] == "Computers"
    section(page, "On your other computers")
    assert label_of(drawn["after"][0]["page"], "Plan del trimestre") == ["On all"]
    for lang in ("es", "en"):
        for scenario in ("three", "shared", "unavailable"):
            shown = " ".join(all_text(draw(scenario, lang=lang, clicks=("laptop", "ana"), tmp_path=tmp_path)["page"]))
            assert "Mac" not in shown
            assert not any(d in shown for d in DEVICES.values())


def test_the_joined_view_block_is_the_same_in_both_screens():
    """The block is copied in artifacts/ui/screen.js and nix-marketplace/ui/tienda.js (two plugins, no shared code)."""
    other = PLUGIN.parent / "nix-marketplace" / "ui" / "tienda.js"
    if not other.is_file():
        pytest.skip("the Marketplace plugin is not beside this one")

    def block(path):
        s = path.read_text(encoding="utf-8")
        a = s.index("  // ── the joined view: one list, a filter per computer")
        return s[a:s.index("\n", s.index("  // ── end of the joined view")) + 1]
    assert hashlib.sha256(block(SCREEN).encode()).hexdigest() == hashlib.sha256(block(other).encode()).hexdigest()
