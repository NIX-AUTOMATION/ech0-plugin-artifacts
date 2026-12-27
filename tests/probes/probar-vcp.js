// The ECH0 layer (contexts/artifacts/features/layer/ui/vcp.js), run in a fake page: at top level it
// reports only to its own origin and stops for good after a 403; in a frame
// it only relays to the panel's origins (never to "*"); the panel keeps only
// what its canvas frame says; and it runs no code it is given. The down
// channel: only a visible top-level view polls, one poll at a time; `see`
// answers a snapshot of what is shown, never a secret field's value; the
// panel asks its canvas frame with exactly an id and a size cap.
const assert = require("assert");
// The fake MessageChannel, never node's own (its ports are the page's).
const {page, el, form, shadow, bodies, reports, to, source, CAUSES, MessageChannel, SVG_NS} =
  require("./vcp-fake-page.js");

const settle = () => new Promise((resolve) => setImmediate(resolve));

(async () => {
  // Top level: removes its tag first, then reports to its own origin.
  {
    const {seen} = page();
    assert.deepStrictEqual(seen.events, ["removed", "fetch"]);
    const [[url, options]] = seen.fetches;
    assert.strictEqual(url, "http://site.localhost:8767/.ech0/vcp/report");
    assert.strictEqual(options.method, "POST");
    assert.strictEqual(options.credentials, "same-origin");
    assert.strictEqual(options.keepalive, false);
    const [body] = bodies(seen);
    assert.deepStrictEqual(Object.keys(body).sort(), ["focused", "scroll", "title", "url", "v", "view", "visible"]);
    assert.strictEqual(body.v, 1);
    assert.strictEqual(body.scroll, 0, "its scroll share (S-021-i)");
    assert.match(body.view, /^[A-Za-z0-9_-]{22}$/);
    assert.deepStrictEqual([body.url, body.title, body.visible, body.focused],
                           ["http://site.localhost:8767/deck#2", "Site", true, true]);
    assert.deepStrictEqual(seen.timers, [["function", 5000]]);
    console.log("ok: at top level it removes its tag and reports to its own origin, every 5 s");
  }

  // Each change reports again, with the same view id.
  {
    const {seen, fire, document} = page();
    document.visibilityState = "hidden";
    fire("document", "visibilitychange");
    for (const name of ["focus", "blur", "hashchange", "popstate"]) fire("window", name);
    const sent = bodies(seen);
    assert.strictEqual(sent.length, 6);
    assert.strictEqual(new Set(sent.map((b) => b.view)).size, 1);
    assert.strictEqual(sent[1].visible, false);
    console.log("ok: visibility, focus, blur, hash and history changes report again, one view id");
  }

  // pagehide: leave, with keepalive.
  {
    const {seen, fire} = page();
    fire("window", "pagehide");
    const [, options] = seen.fetches[1];
    assert.strictEqual(options.keepalive, true);
    assert.strictEqual(JSON.parse(options.body).leave, true);
    console.log("ok: leaving the page says so, with keepalive");
  }

  // A 403 stops it for good; any other answer does not.
  {
    const {seen, fire} = page({status: 403});
    await settle();
    fire("window", "focus");
    fire("window", "pagehide");
    assert.strictEqual(seen.fetches.length, 1, "nothing is sent after a 403");
    assert.strictEqual(seen.cleared, 1, "the timer is stopped");
    const other = page({status: 500});
    await settle();
    other.fire("window", "focus");
    assert.strictEqual(to(other.seen, "report").length, 2);
    assert.strictEqual(other.seen.cleared, 0);
    console.log("ok: nothing is sent after a 403; a 500 does not stop it");
  }

  // Its origin comes from its own address, never from the page.
  {
    const {seen} = page({src: "https://site.ana.nix-ai.com/.ech0/vcp.js"});
    assert.strictEqual(seen.fetches[0][0], "https://site.ana.nix-ai.com/.ech0/vcp/report");
    console.log("ok: it reports to the origin of its own script");
  }

  // In a frame it never reports; it relays only to each panel origin.
  {
    const {seen, fire} = page({framed: true, panels: "http://localhost:8766 https://ana.nix-ai.com"});
    fire("window", "focus");
    assert.strictEqual(seen.fetches.length, 0);
    const targets = seen.posts.map(([, target]) => target);
    assert.deepStrictEqual(targets, ["http://localhost:8766", "https://ana.nix-ai.com",
                                     "http://localhost:8766", "https://ana.nix-ai.com"]);
    assert(!targets.includes("*"), "never relayed to *");
    // A plain copy: the message was built in the page's own realm.
    assert.deepStrictEqual(JSON.parse(JSON.stringify(seen.posts[0][0])), {ech0vcp: 1, kind: "frame", url: "http://site.localhost:8767/deck#2",
                                              title: "Site", visible: true, focused: true});
    const none = page({framed: true, panels: ""});
    assert.deepStrictEqual(none.seen.posts, [], "no panel origin: nothing is relayed");
    console.log("ok: in a frame it relays only to the panel's origins, never to *, and never reports");
  }

  // The panel keeps only what its canvas frame says.
  {
    const panel = page({role: "panel", canvas: true});
    const frame = {ech0vcp: 1, kind: "frame", url: "http://site.localhost:8767/", title: "Deck", visible: true,
                   focused: true};
    panel.fire("window", "message", {source: {name: "another window"}, data: frame});
    panel.fire("window", "message", {source: panel.frameWindow, data: {...frame, visible: "yes"}});
    panel.fire("window", "message", {source: panel.frameWindow, data: {...frame, ech0vcp: 2}});
    panel.fire("window", "message", {source: panel.frameWindow, data: null});
    assert.strictEqual(panel.seen.fetches.length, 1, "nothing but the canvas frame's message counts");
    assert.strictEqual(bodies(panel.seen)[0].frame, null);
    panel.fire("window", "message", {source: panel.frameWindow, data: frame});
    const last = bodies(panel.seen).at(-1);
    assert.deepStrictEqual(last.frame, {url: "http://site.localhost:8767/", title: "Deck", visible: true});
    panel.canvasEl.hidden = true;
    panel.fire("window", "focus");
    assert.strictEqual(bodies(panel.seen).at(-1).frame, null, "a hidden canvas has no frame");
    const plain = page({role: "panel", canvas: false});
    plain.fire("window", "message", {source: panel.frameWindow, data: frame});
    assert.strictEqual(plain.seen.fetches.length, 1);
    console.log("ok: the panel keeps only its canvas frame's message, checked by type");
  }

  // Chain rule 4: it runs no code it is given.
  {
    const forbidden = /\beval\s*\(|\bFunction\s*\(|innerHTML|outerHTML|insertAdjacentHTML|document\.write|set(?:Timeout|Interval)\s*\(\s*["'`]/;
    assert(!forbidden.test(source), "no eval, Function, HTML writing or string timers");
    for (const bad of ["eval(x)", "new Function('x')", "a.innerHTML = b", "a.insertAdjacentHTML('x', b)",
                       "document.write(x)", "setTimeout(\"go()\", 1)", "setInterval('go()', 1)", "setTimeout(`x`, 1)"]) {
      assert(forbidden.test(bad), "the scan sees " + bad);
    }
    console.log("ok: no eval, Function, HTML writing or string timers");
  }

  await testTheLayerSaysWhenAReportFails();
  await testTheDownChannel();
  await testTheSnapshot();
  await testNeverReadValuesInOtherLabels();
  await testTheFrameRelay();
  await testTheDo();
  await testTheCanvasDo();
  await testTheLeaveFence();
  await testTheLabelForwarding();
  await testThePingSeparators();
  await testTheFramePortIsKeptOnlyAfterFit();
  await testTheTemplateActions();
  testTheGoAddresses();
  testTheUrlCharsAgreeWithNode();
  await testTheFollower();
  await testTheLeadReportsScroll();
  await testTheFollowNote();
})().catch((err) => { console.error(err); process.exit(1); });

// C5: the layer never drops an error in silence. One row per case.
async function testTheLayerSaysWhenAReportFails() {
  const rows = {
    "a report whose fetch fails is said once on the console, and the layer keeps running": async () => {
      const {seen, fire} = page({status: "reject"});
      await settle();
      assert.strictEqual(seen.warns.length, 1, "one warn per failed report");
      const [warn] = seen.warns;
      assert.strictEqual(warn[0], "ECH0 layer: the report failed:");
      assert.match(warn[1], /network down/, "the warn names the error");
      fire("window", "focus");
      await settle();
      assert.strictEqual(seen.fetches.length, 2, "it still reports after a failure");
      assert.strictEqual(seen.cleared, 0, "a failure does not stop it");
      assert.strictEqual(seen.warns.length, 2);
    },
    "vcp.js holds no empty function body": () => {
      const empty = /\bfunction\b[\s\w$]*\([^)]*\)\s*\{\s*\}|=>\s*\{\s*\}/;
      assert(!empty.test(source), "an empty function body in vcp.js");
      for (const bad of ["function () {}", "function(){}", "function (e) { }", "function named(a, b) {\n}",
                         "(e) => {}", "() => { }"]) {
        assert(empty.test(bad), "the scan sees " + bad);
      }
      assert(!empty.test("function (e) { warn(e); }"), "a body with a statement is not empty");
    },
  };
  for (const [name, row] of Object.entries(rows)) {
    await row();
    console.log("ok: testTheLayerSaysWhenAReportFails: " + name);
  }
}

// Enough turns of the event loop for a fetch's `.then` chain to finish.
async function settled() {
  for (let i = 0; i < 6; i++) await settle();
}

const COMMAND_ID = "cccccccccccccccccccccc";
const MAX = 262144;
const command = (kind, max = MAX) => ({status: 200, json: {command: {id: COMMAND_ID, kind, max}}});
const results = (seen) => to(seen, "result").map(([, options]) => JSON.parse(options.body));

// The down channel: who polls, when it stops, and what a command gets.
async function testTheDownChannel() {
  const rows = {
    "a visible top-level view polls its own origin once, after its report": async () => {
      const p = page();
      assert.strictEqual(to(p.seen, "next").length, 0, "not before the report is answered");
      await settled();
      const polls = to(p.seen, "next");
      assert.strictEqual(polls.length, 1);
      const [url, options] = polls[0];
      assert.strictEqual(url, "http://site.localhost:8767/.ech0/vcp/next");
      assert.strictEqual(options.method, "POST");
      assert.strictEqual(options.credentials, "same-origin");
      assert.deepStrictEqual(JSON.parse(options.body), {v: 1, view: reports(p.seen)[0].view});
    },
    "never more than one poll at a time": async () => {
      const p = page();
      await settled();
      for (let i = 0; i < 3; i++) p.fire("window", "focus");
      await settled();
      assert.strictEqual(to(p.seen, "report").length, 4);
      assert.strictEqual(to(p.seen, "next").length, 1, "a held poll is never doubled");
    },
    "a hidden page never polls": async () => {
      const p = page({visibility: "hidden"});
      await settled();
      p.fire("window", "focus");
      await settled();
      assert.strictEqual(to(p.seen, "report").length, 2);
      assert.strictEqual(to(p.seen, "next").length, 0);
    },
    "a framed page never polls": async () => {
      const p = page({framed: true});
      p.fire("window", "focus");
      await settled();
      assert.strictEqual(p.seen.fetches.length, 0);
    },
    "a 204 ends the poll: no poll without a new report": async () => {
      const p = page({next: [{status: 204}]});
      await settled();
      await settled();
      assert.strictEqual(to(p.seen, "report").length, 1);
      assert.strictEqual(to(p.seen, "next").length, 1);
    },
    "a 403 on the poll stops the layer for good": async () => {
      const p = page({next: [{status: 403}]});
      await settled();
      assert.strictEqual(p.seen.cleared, 1);
      p.fire("window", "focus");
      await settled();
      assert.strictEqual(p.seen.fetches.length, 2, "nothing after the 403");
    },
    "a failed poll is said and waits 5000 ms, still one poll at a time": async () => {
      const p = page({next: ["reject"]});
      await settled();
      assert.deepStrictEqual(p.seen.warns.map((w) => w[0]), ["ECH0 layer: the poll failed:"]);
      assert.match(p.seen.warns[0][1], /network down/);
      assert.deepStrictEqual(p.seen.timeouts.map(([, ms]) => ms), [5000]);
      p.fire("window", "focus");
      await settled();
      assert.strictEqual(to(p.seen, "next").length, 1, "no poll while it waits");
      p.flush();
      await settled();
      assert.strictEqual(to(p.seen, "next").length, 2, "then it polls again");
    },
    "an answer other than 200, 204 or 403 is a failed poll": async () => {
      const p = page({next: [{status: 500}]});
      await settled();
      assert.match(p.seen.warns[0][1], /the poll answered 500/);
      assert.deepStrictEqual(p.seen.timeouts.map(([, ms]) => ms), [5000]);
    },
    "no command polls again at once": async () => {
      const p = page({next: [{status: 200, json: {command: null}}]});
      await settled();
      assert.strictEqual(to(p.seen, "next").length, 2);
      assert.strictEqual(to(p.seen, "result").length, 0);
    },
    "an unknown kind gets an error answer, and it polls again": async () => {
      const p = page({next: [command("click")]});
      await settled();
      const [answer] = results(p.seen);
      assert.deepStrictEqual(answer, {error: "not a command of the ECH0 layer", v: 1,
                                      view: reports(p.seen)[0].view, id: COMMAND_ID});
      assert.strictEqual(to(p.seen, "next").length, 2);
    },
    "a command without its id or max is not run": async () => {
      const p = page({next: [{status: 200, json: {command: {kind: "see", max: MAX}}},
                             {status: 200, json: {command: {id: COMMAND_ID, kind: "see", max: "1"}}}]});
      await settled();
      assert.strictEqual(to(p.seen, "result").length, 0);
    },
    "see answers to its own origin, with credentials": async () => {
      const p = page({next: [command("see")]});
      await settled();
      const [[url, options]] = to(p.seen, "result");
      assert.strictEqual(url, "http://site.localhost:8767/.ech0/vcp/result");
      assert.strictEqual(options.credentials, "same-origin");
      const [answer] = results(p.seen);
      assert.deepStrictEqual(Object.keys(answer).sort(), ["id", "see", "v", "view"]);
    },
    "a failed answer is said on the console": async () => {
      const p = page({next: [command("see")], result: "reject"});
      await settled();
      assert.strictEqual(to(p.seen, "result").length, 1);
      const warns = p.seen.warns.filter((w) => w[0] === "ECH0 layer: the answer failed:");
      assert.strictEqual(warns.length, 1);
      assert.match(warns[0][1], /network down/);
    },
  };
  // S2/parked-active-view: a 204 ends the poll only until the next report,
  // whatever its cause, on a visible page that is not focused; a pagehide
  // report never polls.
  for (const [cause, act] of Object.entries(CAUSES)) {
    rows[`a 204 ends the poll until the next report of any cause: ${cause}`] = async () => {
      const p = page({role: "panel", canvas: true, focused: false, next: [{status: 204}, {status: 204}]});
      await settled();
      assert.strictEqual(to(p.seen, "next").length, 1);
      act(p);
      await settled();
      assert.strictEqual(to(p.seen, "report").length, 2);
      assert.strictEqual(to(p.seen, "next").length, cause === "pagehide" ? 1 : 2);
      if (cause === "pagehide") return;
      p.tick();
      await settled();
      assert.strictEqual(to(p.seen, "next").length, 3, "a second 204 ends only that poll too");
    };
  }
  for (const [name, row] of Object.entries(rows)) {
    await row();
    console.log("ok: testTheDownChannel: " + name);
  }
}

// What `see` returns of a page, and what it never reads.
async function seeOf(elements, extra = {}) {
  const p = page({next: [command("see", extra.max || MAX)], elements, ...extra});
  await settled();
  return results(p.seen)[0];
}

async function testTheSnapshot() {
  const rows = {
    "a snapshot lists only what is rendered, in the closed schema": async () => {
      const {see} = await seeOf([
        el({tag: "button", text: " Añadir mundo "}),
        el({tag: "button", text: "Hidden", rects: 0}),
        el({tag: "button", text: "Invisible", visibility: "hidden"}),
        el({tag: "button", text: "Off", disabled: true}),
        el({tag: "div", attrs: {role: "button", "aria-label": "Menu"}, text: "☰"}),
        el({tag: "input", type: "submit", value: "Send"}),
        el({tag: "input", type: "hidden", value: "token"}),
        el({tag: "input", type: "text", value: "Ana", label: "Name", attrs: {"data-vcp-field": "name"}}),
        el({tag: "select", options: ["One", "Two"], selectedIndex: 1, attrs: {"aria-label": "Pick"}}),
        el({tag: "input", type: "checkbox", checked: true, attrs: {title: "Agree"}}),
        el({tag: "a", attrs: {href: "/next"}, text: "Next"}),
        el({tag: "a", text: "No href"}),
        el({tag: "button", text: "Save", attrs: {"data-vcp-action": "save", "data-vcp-label": "Save it"}}),
      ], {text: "  Deck text  "});
      assert.deepStrictEqual(see, {
        title: "Site", url: "http://site.localhost:8767/deck#2", text: "Deck text",
        buttons: [{label: "Añadir mundo", disabled: false}, {label: "Off", disabled: true},
                  {label: "Menu", disabled: false}, {label: "Send", disabled: false}],
        fields: [{label: "Name", kind: "text", field: "name", value: "Ana"},
                 {label: "Pick", kind: "select", field: null, value: "Two"},
                 {label: "Agree", kind: "checkbox", field: null, value: "on"}],
        links: [{label: "Next", href: "http://site.localhost:8767/next"}],
        actions: [{action: "save", label: "Save it"}],
        truncated: false,
        frame: null,
      });
    },
    "a label is the first of data-vcp-label, aria-label, its label, its text, a button's value, title, placeholder":
      async () => {
        const order = [
          [{attrs: {"data-vcp-label": "A", "aria-label": "B", title: "F"}, label: "C", text: "D"}, "A"],
          [{attrs: {"aria-label": "B", title: "F"}, label: "C", text: "D"}, "B"],
          [{attrs: {title: "F"}, label: "C", text: "D"}, "C"],
          [{attrs: {title: "F"}, text: "D"}, "D"],
          [{attrs: {title: "F"}}, "F"],
          [{attrs: {placeholder: "G"}}, "G"],
        ];
        for (const [spec, want] of order) {
          const {see} = await seeOf([el({tag: "button", ...spec})]);
          assert.strictEqual(see.buttons[0].label, want, JSON.stringify(spec));
        }
        const {see} = await seeOf([el({tag: "input", type: "button", value: "E", attrs: {title: "F"}})]);
        assert.strictEqual(see.buttons[0].label, "E");
      },
    "a long text is cut to 4000 and marked truncated": async () => {
      const {see} = await seeOf([], {text: "x".repeat(4 * 1024 * 1024)});
      assert.strictEqual(see.text.length, 4000);
      assert.strictEqual(see.truncated, true);
    },
    "a list over 50 items is cut to 50 and marked truncated": async () => {
      const many = Array.from({length: 60}, (_, i) => el({tag: "button", text: "b" + i}));
      const {see} = await seeOf(many);
      assert.strictEqual(see.buttons.length, 50);
      assert.strictEqual(see.truncated, true);
    },
    "an answer over the command's max is halved until it fits": async () => {
      const many = Array.from({length: 50}, (_, i) => el({tag: "button", text: "button number " + i}));
      const answer = await seeOf(many, {max: 1500, text: "y".repeat(3000)});
      assert(new TextEncoder().encode(JSON.stringify(answer)).length <= 1500);
      assert.strictEqual(answer.see.truncated, true);
      assert(answer.see.buttons.length > 0 && answer.see.buttons.length < 50);
    },
    "an answer that never fits is an error": async () => {
      const answer = await seeOf([], {max: 10});
      assert.deepStrictEqual(Object.keys(answer).sort(), ["error", "id", "v", "view"]);
      assert.strictEqual(answer.error, "the view is over the size cap");
    },
  };
  // One row per value rule: the kinds read, and every secret never read.
  const READ = {text: "t", search: "t", number: "7", range: "5", url: "http://x/", date: "2026-09-27",
                time: "10:00", "datetime-local": "2026-09-27T10:00", month: "2026-09", week: "2026-W39",
                color: "#ff0000"};
  for (const [type, value] of Object.entries(READ)) {
    rows[`a ${type} field's value is read`] = async () => {
      const {see} = await seeOf([el({tag: "input", type, value})]);
      assert.strictEqual(see.fields[0].value, value);
    };
  }
  rows["a textarea's value is read"] = async () => {
    const {see} = await seeOf([el({tag: "textarea", value: "notes"})]);
    assert.deepStrictEqual(see.fields[0], {label: "", kind: "textarea", field: null, value: "notes"});
  };
  rows["a radio off reads off"] = async () => {
    const {see} = await seeOf([el({tag: "input", type: "radio", checked: false})]);
    assert.strictEqual(see.fields[0].value, "off");
  };
  for (const type of ["password", "email", "tel", "file", "image"]) {
    rows[`a ${type} field's value is never read`] = async () => {
      const {see} = await seeOf([el({tag: "input", type, value: "secret"})]);
      assert.strictEqual(see.fields[0].value, null);
    };
  }
  for (const token of ["cc-number", "cc-csc", "one-time-code", "current-password", "new-password",
                       "section-a CC-NUMBER"]) {
    rows[`autocomplete ${token} is never read`] = async () => {
      const {see} = await seeOf([el({tag: "input", type: "text", value: "secret", attrs: {autocomplete: token}})]);
      assert.strictEqual(see.fields[0].value, null);
    };
  }
  rows["autocomplete name is read"] = async () => {
    const {see} = await seeOf([el({tag: "input", type: "text", value: "Ana", attrs: {autocomplete: "name"}})]);
    assert.strictEqual(see.fields[0].value, "Ana");
  };
  for (const type of ["hidden", "button", "submit", "reset"]) {
    rows[`an input of type ${type} is no field`] = async () => {
      const {see} = await seeOf([el({tag: "input", type, value: "v"})]);
      assert.deepStrictEqual(see.fields, []);
    };
  }
  for (const [name, row] of Object.entries(rows)) {
    await row();
    console.log("ok: testTheSnapshot: " + name);
  }
}

// S2/secret-value-via-label: a label falls back to a value only for an
// input of type button, submit or reset, so a value the fields never read
// never reaches a label, in any list, on the top page or in the canvas
// frame. The cases are the review's Class, verbatim; one row per secret kind
// and token, per list and per place.
const SECRET_CASES = [
  "input type password with role=button (buttons label)",
  "input type email with role=button",
  "input type tel with role=button",
  "input type file with role=button",
  "a text input with autocomplete cc-* with role=button",
  "a text input with autocomplete one-time-code, current-password or new-password with role=button",
  "each of those same inputs with data-vcp-action (actions label)",
  "the same in the canvas frame's snapshot",
  "closed bound: the value fallback in labelOf only for input type button, submit or reset, with one row per secret kind and token under both role=button and data-vcp-action"
];

// The whole answer of a framed layer to its parent's ask.
function framedAnswer(elements) {
  const p = page({framed: true, elements});
  p.fire("window", "message", {source: p.win.parent, origin: "http://localhost:8766",
                               data: {ech0vcp: 1, kind: "see", id: "f", max: MAX}});
  const answers = p.seen.posts.filter(([m]) => m.kind === "seen");
  assert.strictEqual(answers.length, 1);
  return JSON.parse(JSON.stringify(answers[0][0]));
}

async function testNeverReadValuesInOtherLabels() {
  const [PASSWORD, EMAIL, TEL, FILE, CC, TOKENS, ACTIONS_CASE, FRAME_CASE, BOUND] = SECRET_CASES;
  const SECRETS = [
    [PASSWORD, "password", "password", null],
    [EMAIL, "email", "email", null],
    [TEL, "tel", "tel", null],
    [FILE, "file", "file", null],
    [CC, "cc-number", "text", "cc-number"],
    [CC, "cc-csc", "text", "cc-csc"],
    [TOKENS, "one-time-code", "text", "one-time-code"],
    [TOKENS, "current-password", "text", "current-password"],
    [TOKENS, "new-password", "text", "new-password"],
  ];
  // [how the element is marked, the list it lands in, its attributes]
  const LISTS = [["role=button", "buttons", {role: "button"}],
                 ["data-vcp-action", "actions", {"data-vcp-action": "go"}]];
  const PLACES = {
    "top page": async (element) => await seeOf([element]),
    "canvas frame": async (element) => framedAnswer([element]),
  };
  const rows = {};
  for (const [place, answerOf] of Object.entries(PLACES)) {
    for (const [mark, list, attrs] of LISTS) {
      for (const [classCase, secret, type, token] of SECRETS) {
        const name = place === "canvas frame" ? FRAME_CASE : list === "actions" ? ACTIONS_CASE : classCase;
        rows[`${name} :: ${secret} under ${mark}, ${place}`] = async () => {
          const marker = "SECRETVAL-" + secret;
          const all = token === null ? {...attrs} : {...attrs, autocomplete: token};
          const answer = await answerOf(el({tag: "input", type, value: marker, attrs: all}));
          assert.deepStrictEqual(answer.see[list].map((item) => item.label), [""]);
          assert(!JSON.stringify(answer).includes("SECRETVAL"), JSON.stringify(answer));
        };
      }
    }
    for (const [mark, list, attrs] of [["no mark", "buttons", {}], ...LISTS]) {
      for (const type of ["button", "submit", "reset"]) {
        rows[`${BOUND} :: an input of type ${type} keeps its value as its label under ${mark}, ${place}`] =
          async () => {
            const answer = await answerOf(el({tag: "input", type, value: "Caption " + type, attrs: {...attrs}}));
            assert.deepStrictEqual(answer.see[list].map((item) => item.label), ["Caption " + type]);
          };
      }
      rows[`${BOUND} :: a text input with a readable value gets no label under ${mark}, ${place}`] = async () => {
        const answer = await answerOf(el({tag: "input", type: "text", value: "Readable", attrs: {...attrs}}));
        const items = list === "buttons" && mark === "no mark" ? answer.see.fields : answer.see[list];
        assert.deepStrictEqual(items.map((item) => item.label), [""]);
      };
      rows[`${BOUND} :: a button element's value is never its label under ${mark}, ${place}`] = async () => {
        const answer = await answerOf(el({tag: "button", value: "V", attrs: {title: "F", ...attrs}}));
        assert.deepStrictEqual(answer.see[list].map((item) => item.label), ["F"]);
        assert(!JSON.stringify(answer.see).includes("\"V\""), "the value is nowhere");
      };
    }
    rows[`${BOUND} :: a field's label never falls back to its text or its value, ${place}`] = async () => {
      const answer = await answerOf(el({tag: "input", type: "password", value: "hunter2", text: "hunter2"}));
      assert.deepStrictEqual(answer.see.fields, [{label: "", kind: "password", field: null, value: null}]);
    };
  }
  for (const [name, row] of Object.entries(rows)) {
    await row();
    console.log("ok: testNeverReadValuesInOtherLabels: " + name);
  }
}

// The panel asks its canvas frame; the frame answers only its parent.
async function testTheFrameRelay() {
  const FRAME_SEE = {title: "Spec", url: "http://spec.localhost:8767/", text: "Ficha", truncated: false,
                     buttons: [{label: "Descargar PDF", disabled: false}], fields: [], links: [], actions: []};
  const panelAsked = async () => {
    const p = page({role: "panel", canvas: true, next: [command("see")]});
    await settled();
    return p;
  };
  const rows = {
    "the panel asks its canvas frame with exactly an id and the size cap, to *": async () => {
      const p = await panelAsked();
      assert.strictEqual(p.seen.framePosts.length, 1);
      const [[message, target]] = p.seen.framePosts;
      assert.strictEqual(target, "*");
      assert.deepStrictEqual(Object.keys(message).sort(), ["ech0vcp", "id", "kind", "max"]);
      assert.strictEqual(message.ech0vcp, 1);
      assert.strictEqual(message.kind, "see");
      assert.strictEqual(message.max, MAX);
      assert.match(message.id, /^[A-Za-z0-9_-]{22}$/);
      assert.notStrictEqual(message.id, COMMAND_ID, "a fresh id, never the command's");
      assert.deepStrictEqual(p.seen.timeouts.map(([, ms]) => ms), [1500]);
    },
    "the frame's answer joins the panel's snapshot": async () => {
      const p = await panelAsked();
      const id = p.seen.framePosts[0][0].id;
      p.fire("window", "message", {source: p.frameWindow, data: {ech0vcp: 1, kind: "seen", id, see: FRAME_SEE}});
      await settled();
      const [answer] = results(p.seen);
      assert.deepStrictEqual(answer.see.frame, FRAME_SEE);
    },
    "no answer in 1500 ms: the frame is null": async () => {
      const p = await panelAsked();
      p.flush();
      await settled();
      assert.strictEqual(results(p.seen)[0].see.frame, null);
    },
    "an answer from another window, with another id or outside the schema is ignored": async () => {
      const p = await panelAsked();
      const id = p.seen.framePosts[0][0].id;
      // Another id of the same length: its first character always differs.
      const forged = (id[0] === "x" ? "y" : "x") + id.slice(1);
      assert.notStrictEqual(forged, id);
      const bad = [
        {source: {name: "another window"}, data: {ech0vcp: 1, kind: "seen", id, see: FRAME_SEE}},
        {source: p.frameWindow, data: {ech0vcp: 1, kind: "seen", id: forged, see: FRAME_SEE}},
        {source: p.frameWindow, data: {ech0vcp: 1, kind: "seen", id, see: {...FRAME_SEE, extra: 1}}},
        {source: p.frameWindow, data: {ech0vcp: 1, kind: "seen", id, see: {...FRAME_SEE, truncated: "no"}}},
        {source: p.frameWindow, data: {ech0vcp: 1, kind: "seen", id,
                                       see: {...FRAME_SEE, buttons: [{label: 1, disabled: false}]}}},
        {source: p.frameWindow, data: {ech0vcp: 1, kind: "seen", id,
                                       see: {...FRAME_SEE, fields: [{label: "", kind: "text", field: null}]}}},
        {source: p.frameWindow, data: {ech0vcp: 2, kind: "seen", id, see: FRAME_SEE}},
      ];
      for (const e of bad) p.fire("window", "message", e);
      await settled();
      assert.strictEqual(to(p.seen, "result").length, 0, "still waiting for its frame");
      p.flush();
      await settled();
      assert.strictEqual(results(p.seen)[0].see.frame, null);
    },
    "a framed layer answers its parent's ask to each panel origin, never *": async () => {
      const panels = "http://localhost:8766 https://ana.nix-ai.com";
      const p = page({framed: true, panels, elements: [el({tag: "button", text: "Descargar PDF"})]});
      p.fire("window", "message", {source: p.win.parent, origin: "http://localhost:8766",
                                   data: {ech0vcp: 1, kind: "see", id: "f", max: MAX}});
      const answers = p.seen.posts.filter(([m]) => m.kind === "seen");
      assert.deepStrictEqual(answers.map(([, target]) => target), ["http://localhost:8766", "https://ana.nix-ai.com"]);
      const message = JSON.parse(JSON.stringify(answers[0][0]));
      assert.deepStrictEqual(Object.keys(message).sort(), ["ech0vcp", "id", "kind", "see"]);
      assert.strictEqual(message.id, "f");
      assert.deepStrictEqual(message.see.buttons, [{label: "Descargar PDF", disabled: false}]);
      assert(!("frame" in message.see), "a frame's snapshot has no frame");
    },
    "a framed layer ignores an ask from another window or origin": async () => {
      const p = page({framed: true});
      const ask = {ech0vcp: 1, kind: "see", id: "f", max: MAX};
      p.fire("window", "message", {source: {name: "a sibling"}, origin: "http://localhost:8766", data: ask});
      p.fire("window", "message", {source: p.win.parent, origin: "http://evil.test", data: ask});
      p.fire("window", "message", {source: p.win.parent, origin: "null", data: ask});
      p.fire("window", "message", {source: p.win.parent, origin: "http://localhost:8766", data: {...ask, max: "1"}});
      assert.deepStrictEqual(p.seen.posts.filter(([m]) => m.kind === "seen"), []);
    },
    "a framed layer fits its answer under the size cap": async () => {
      const p = page({framed: true, text: "z".repeat(4000)});
      p.fire("window", "message", {source: p.win.parent, origin: "http://localhost:8766",
                                   data: {ech0vcp: 1, kind: "see", id: "f", max: 1000}});
      const [[message]] = p.seen.posts.filter(([m]) => m.kind === "seen");
      assert(new TextEncoder().encode(JSON.stringify({see: message.see})).length <= 1000);
      assert.strictEqual(message.see.truncated, true);
    },
    'the panel\'s ask is the only "*" in vcp.js': () => {
      assert.strictEqual(source.split('"*"').length - 1, 1);
      assert.strictEqual(source.split("'*'").length - 1, 0);
      assert.strictEqual(source.split("`*`").length - 1, 0);
    },
  };
  for (const [name, row] of Object.entries(rows)) {
    await row();
    console.log("ok: testTheFrameRelay: " + name);
  }
}

// ── do (S-021-h) ────────────────────────────────────────────────────────────

const ORIGINS = ["http://localhost:8766", "http://site.localhost:8767", "http://visor-ds.localhost:8767"];
const DO_ID = "dddddddddddddddddddddd";
const doCommand = (keys) => ({status: 200, json: {command: {id: DO_ID, kind: "do", max: MAX, see: COMMAND_ID,
                                                           canvas: false, list: null, index: null,
                                                           origins: ORIGINS, ...keys}}});
const CLICK_ORDER = ['scrollIntoView {"block":"center"}', "pointerdown:PointerEvent", "mousedown:MouseEvent",
                     'focus {"preventScroll":true}', "pointerup:PointerEvent", "mouseup:MouseEvent", "click"];

// A page that answered one see, then gets `keys` as a do (after `between`
// ran): {p, answer: the do's answer, options: its fetch options, early:
// whether it answered before its timers ran (a fenced click or Enter
// answers at its first judged navigation, else at FENCE_MS)}.
async function doOn(elements, keys, between = () => {}, extra = {}) {
  const p = page({elements, next: [command("see")], ...extra});
  await settled();
  assert.strictEqual(results(p.seen).length, 1, "the see was answered");
  between(p);
  p.push(doCommand(keys));
  await settled();
  const early = to(p.seen, "result").length === 2;
  if (!early) {
    p.flush();
    await settled();
  }
  const answers = to(p.seen, "result");
  assert.strictEqual(answers.length, 2, "one answer to the do");
  const [, options] = answers[1];
  return {p, answer: JSON.parse(options.body), options, early};
}

const doneOf = (answer) => ({done: answer.done, error: answer.error});

async function testTheDo() {
  const theme = () => el({tag: "button", text: "Theme"});
  const rows = {
    "a click runs the whole event sequence in order, and is done with keepalive": async () => {
      const b = theme();
      const {answer, options} = await doOn([b], {op: "click", list: "button", index: 0});
      assert.deepStrictEqual(b.events, CLICK_ORDER);
      assert.deepStrictEqual(answer, {done: true, v: 1, view: answer.view, id: DO_ID});
      assert.strictEqual(options.keepalive, true);
    },
    "a click reaches the element at its index in its own list": async () => {
      const a = el({tag: "button", text: "A"});
      const b = el({tag: "button", text: "B"});
      const f = el({tag: "input", type: "checkbox", label: "Agree"});
      await doOn([a, f, b], {op: "click", list: "button", index: 1});
      assert.deepStrictEqual([a.events, b.events.length], [[], CLICK_ORDER.length]);
      await doOn([a, f, b], {op: "click", list: "field", index: 0});
      assert.deepStrictEqual(f.events, CLICK_ORDER);
    },
    "a disabled element is refused, and nothing is dispatched": async () => {
      const b = el({tag: "button", text: "Off", disabled: true});
      const {answer} = await doOn([b], {op: "click", list: "button", index: 0});
      assert.deepStrictEqual(doneOf(answer), {done: undefined, error: "that element is disabled"});
      assert.deepStrictEqual(b.events, []);
    },
    "a do naming another see is stale": async () => {
      const b = theme();
      const {answer} = await doOn([b], {op: "click", list: "button", index: 0, see: "x" + COMMAND_ID.slice(1)});
      assert.strictEqual(answer.error, "stale: see again");
      assert.deepStrictEqual(b.events, []);
    },
    "a do before any see is stale": async () => {
      const b = theme();
      const p = page({elements: [b], next: [doCommand({op: "click", list: "button", index: 0})]});
      await settled();
      assert.strictEqual(results(p.seen)[0].error, "stale: see again");
      assert.deepStrictEqual(b.events, []);
    },
    "a see answered with an error leaves nothing to act on": async () => {
      const b = theme();
      const p = page({elements: [b], text: "x".repeat(4000), next: [command("see", 10)]});
      await settled();
      assert.strictEqual(results(p.seen)[0].error, "the view is over the size cap");
      p.push(doCommand({op: "click", list: "button", index: 0}));
      await settled();
      assert.strictEqual(results(p.seen)[1].error, "stale: see again");
      assert.deepStrictEqual(b.events, []);
    },
    "an index past the list as seen is stale": async () => {
      const {answer} = await doOn([theme()], {op: "click", list: "button", index: 1});
      assert.strictEqual(answer.error, "stale: see again");
    },
  };
  // The element changed since the see: every case is stale and untouched.
  const CHANGES = {
    "detached": (e) => { e.isConnected = false; },
    "hidden (no client rects)": (e) => { e.rects = 0; },
    "invisible": (e) => { e.visibility = "hidden"; },
    "relabelled": (e) => { e.innerText = "Delete everything"; },
    "relabelled by aria-label": (e) => { e.attrs["aria-label"] = "Delete"; },
  };
  for (const [name, change] of Object.entries(CHANGES)) {
    rows[`a stale element is never acted on: ${name}`] = async () => {
      const b = theme();
      const {answer} = await doOn([b], {op: "click", list: "button", index: 0}, () => change(b));
      assert.strictEqual(answer.error, "stale: see again");
      assert.deepStrictEqual(b.events, []);
    };
  }
  rows["a link whose address changed is stale"] = async () => {
    const a = el({tag: "a", attrs: {href: "/next"}, text: "Next"});
    const {answer} = await doOn([a], {op: "click", list: "link", index: 0}, () => {
      a.href = "http://site.localhost:8767/other";
    });
    assert.strictEqual(answer.error, "stale: see again");
    assert.deepStrictEqual(a.events, []);
  };
  Object.assign(rows, {
    "type uses the native setter, so a framework's tracker sees the change": async () => {
      const f = el({tag: "input", type: "search", label: "Search", tracker: true});
      const {answer} = await doOn([f], {op: "type", list: "field", index: 0, text: "accent", enter: false});
      assert.strictEqual(answer.done, true);
      assert.strictEqual(f.value, "accent");
      assert.deepStrictEqual(f.changes, ["onChange:accent"]);
      assert.deepStrictEqual(f.events, ['scrollIntoView {"block":"center"}', 'focus {"preventScroll":true}',
                                        "set value (native)", "input:InputEvent", "change:Event"]);
    },
    "a direct value write would not reach the tracker (the fake's own check)": async () => {
      const f = el({tag: "input", type: "search", tracker: true});
      f.value = "direct";
      f.dispatchEvent(new (class InputEvent { constructor() { this.type = "input"; } })());
      assert.deepStrictEqual(f.changes, []);
    },
    "type into a textarea uses the textarea's setter": async () => {
      const f = el({tag: "textarea", label: "Notes"});
      const {answer} = await doOn([f], {op: "type", list: "field", index: 0, text: "a\nb", enter: false});
      assert.strictEqual(answer.done, true);
      assert.strictEqual(f.value, "a\nb");
    },
    "type picks a select's option by its trimmed text": async () => {
      const s = el({tag: "select", options: [" One ", "Two"], selectedIndex: 0, attrs: {"aria-label": "Pick"}});
      const {answer} = await doOn([s], {op: "type", list: "field", index: 0, text: "Two", enter: false});
      assert.strictEqual(answer.done, true);
      assert.strictEqual(s.selectedIndex, 1);
      assert(s.events.includes("set selectedIndex (native)"));
      assert.deepStrictEqual(s.events.slice(-2), ["input:Event", "change:Event"]);
      const again = await doOn([el({tag: "select", options: ["One"], selectedIndex: 0})],
                               {op: "type", list: "field", index: 0, text: "Three", enter: false});
      assert.strictEqual(again.answer.error, "no option says that");
    },
    "type with enter in a field that has a form is refused before anything is typed": async () => {
      const f = form("/search");
      const q = el({tag: "input", type: "text", label: "Q", form: f, value: "before"});
      const {answer} = await doOn([q], {op: "type", list: "field", index: 0, text: "go", enter: true});
      assert.strictEqual(answer.error, "ECH0 submits no form: type without enter");
      assert.deepStrictEqual([q.value, q.events, f.submitted], ["before", [], 0]);
    },
    "type with enter in a field with no form: keydown and keyup, and no form is submitted": async () => {
      const q = el({tag: "input", type: "text", label: "Q"});
      const {answer} = await doOn([q], {op: "type", list: "field", index: 0, text: "go", enter: true});
      assert.strictEqual(answer.done, true);
      assert.deepStrictEqual(q.events.slice(-4), ["input:InputEvent", "change:Event", "keydown:KeyboardEvent",
                                                  "keyup:KeyboardEvent"]);
    },
    "a cancelled Enter keydown: keyup still goes": async () => {
      const q = el({tag: "input", type: "text", listen: {keydown: (e) => e.preventDefault()}});
      const {answer} = await doOn([q], {op: "type", list: "field", index: 0, text: "go", enter: true});
      assert.strictEqual(answer.done, true);
      assert.deepStrictEqual(q.events.slice(-2), ["keydown:KeyboardEvent", "keyup:KeyboardEvent"]);
    },
    "Enter in a textarea submits nothing": async () => {
      const f = form("/send");
      const t = el({tag: "textarea", form: f});
      const {answer} = await doOn([t], {op: "type", list: "field", index: 0, text: "x", enter: true});
      assert.deepStrictEqual([answer.done, t.value, f.submitted], [true, "x", 0]);
      assert.deepStrictEqual(t.events.slice(-2), ["keydown:KeyboardEvent", "keyup:KeyboardEvent"]);
    },
    "Enter with no form is done": async () => {
      const q = el({tag: "input", type: "text"});
      const {answer} = await doOn([q], {op: "type", list: "field", index: 0, text: "x", enter: true});
      assert.strictEqual(answer.done, true);
    },
    "without enter no key goes": async () => {
      const q = el({tag: "input", type: "text", form: form("/s")});
      await doOn([q], {op: "type", list: "field", index: 0, text: "x", enter: false});
      assert(!q.events.some((e) => e.startsWith("key")));
      assert.strictEqual(q.form.submitted, 0);
    },
  });
  const NO_TEXT = {
    "a read-only field": [el({tag: "input", type: "text", readOnly: true}), "that field is disabled or read-only"],
    "a disabled field": [el({tag: "input", type: "text", disabled: true}), "that field is disabled or read-only"],
    "a checkbox": [el({tag: "input", type: "checkbox"}), "that field does not take text"],
    "a date": [el({tag: "input", type: "date"}), "that field does not take text"],
    "a file": [el({tag: "input", type: "file"}), "that field does not take text"],
  };
  for (const [name, [field, error]] of Object.entries(NO_TEXT)) {
    rows[`type is refused into ${name}, and nothing is set`] = async () => {
      const {answer} = await doOn([field], {op: "type", list: "field", index: 0, text: "x", enter: false});
      assert.strictEqual(answer.error, error);
      assert(!field.events.includes("set value (native)"));
    };
  }
  for (const kind of ["text", "search", "url", "email", "tel", "password", "number"]) {
    rows[`type goes into an input of type ${kind}`] = async () => {
      const f = el({tag: "input", type: kind});
      const {answer} = await doOn([f], {op: "type", list: "field", index: 0, text: "7", enter: false});
      assert.strictEqual(answer.done, true);
      assert.strictEqual(f.value, "7");
    };
  }
  const SCROLLS = {up: ["scrollBy", 0, -800], down: ["scrollBy", 0, 800], top: ["scrollTo", 0, 0],
                   bottom: ["scrollTo", 0, 5000]};
  for (const [to, expected] of Object.entries(SCROLLS)) {
    rows[`scroll ${to} moves the page`] = async () => {
      const {p, answer} = await doOn([], {op: "scroll", to});
      assert.strictEqual(answer.done, true);
      assert.deepStrictEqual(p.seen.scrolls, [expected]);
    };
  }
  for (const [to, block] of [["up", "start"], ["top", "start"], ["down", "end"], ["bottom", "end"]]) {
    rows[`scroll ${to} to an element brings it into view at its ${block}`] = async () => {
      const b = theme();
      const {p, answer} = await doOn([b], {op: "scroll", to, list: "button", index: 0});
      assert.strictEqual(answer.done, true);
      assert.deepStrictEqual(b.events, [`scrollIntoView {"block":"${block}"}`]);
      assert.deepStrictEqual(p.seen.scrolls, []);
    };
  }
  Object.assign(rows, {
    "go leaves only after its answer was posted": async () => {
      const url = "http://visor-ds.localhost:8767/";
      const p = page({next: [command("see")], result: "hold"});
      await settled();
      p.release();
      await settled();
      p.push(doCommand({op: "go", url}));
      await settled();
      assert.deepStrictEqual(results(p.seen)[1].done, true);
      assert.deepStrictEqual(p.seen.assigned, [], "not before the answer resolves");
      p.release();
      await settled();
      assert.deepStrictEqual(p.seen.assigned, [url]);
    },
    "a failed answer to a go never leaves": async () => {
      const {p, answer} = await doOn([], {op: "go", url: "http://visor-ds.localhost:8767/"}, () => {}, {result: "reject"});
      assert.strictEqual(answer.done, true);
      assert.deepStrictEqual(p.seen.assigned, []);
    },
  });
  const BAD_GO = {
    "a foreign origin": "https://example.com/",
    "an address whose href differs": "http://visor-ds.localhost:8767",
    "a javascript: address": "javascript:alert(1)",
    "no address": "not a url",
    "userinfo": "http://evil.com@localhost:8766/",
  };
  for (const [name, url] of Object.entries(BAD_GO)) {
    rows[`go is refused: ${name}`] = async () => {
      const {p, answer} = await doOn([], {op: "go", url});
      assert.strictEqual(answer.error, "that would leave ECH0");
      await settled();
      assert.deepStrictEqual(p.seen.assigned, []);
    };
  }
  Object.assign(rows, {
    "an action name is matched as text, a quote and a bracket included": async () => {
      const name = 'save"] , [data-x="y';
      const a = el({tag: "button", text: "Save", attrs: {"data-vcp-action": name}});
      const other = el({tag: "button", text: "Other", attrs: {"data-vcp-action": "save"}});
      const {answer} = await doOn([other, a], {op: "action", name});
      assert.strictEqual(answer.done, true);
      assert.deepStrictEqual([a.events, other.events], [CLICK_ORDER, []]);
    },
    "two shown actions of one name are refused": async () => {
      const a = el({tag: "button", attrs: {"data-vcp-action": "go"}});
      const b = el({tag: "button", attrs: {"data-vcp-action": "go"}});
      const {answer} = await doOn([a, b], {op: "action", name: "go"});
      assert.strictEqual(answer.error, "more than one marked action has that name");
      assert.deepStrictEqual([a.events, b.events], [[], []]);
    },
    "a hidden action does not count": async () => {
      const a = el({tag: "button", attrs: {"data-vcp-action": "go"}});
      const hidden = el({tag: "button", attrs: {"data-vcp-action": "go"}, rects: 0});
      const {answer} = await doOn([a, hidden], {op: "action", name: "go"});
      assert.strictEqual(answer.done, true);
    },
    "no action of that name is an error": async () => {
      const {answer} = await doOn([el({tag: "button", attrs: {"data-vcp-action": "go"}})], {op: "action", name: "Go"});
      assert.strictEqual(answer.error, "no marked action has that name");
    },
    "a throw while acting is answered and said on the console": async () => {
      const b = el({tag: "button", text: "Boom", onclick: () => { throw new Error("page broke"); }});
      const {p, answer} = await doOn([b], {op: "click", list: "button", index: 0});
      assert.strictEqual(answer.error, "the action failed");
      const warns = p.seen.warns.filter((w) => w[0] === "ECH0 layer: the action failed:");
      assert.strictEqual(warns.length, 1);
      assert.match(warns[0][1], /page broke/);
    },
  });
  // A do outside its shape: an error answer, and nothing is touched.
  const SHAPES = {
    "an unknown op": {op: "eval", list: "button", index: 0},
    "see not a string": {op: "click", list: "button", index: 0, see: 1},
    "canvas not a boolean": {op: "click", list: "button", index: 0, canvas: "no"},
    "an unknown list": {op: "click", list: "buttons", index: 0},
    "an index that is no integer": {op: "click", list: "button", index: 0.5},
    "a negative index": {op: "click", list: "button", index: -1},
    "an index with no list": {op: "click", list: null, index: 0},
    "a list with no index": {op: "click", list: "button", index: null},
    "origins not a list": {op: "click", list: "button", index: 0, origins: "http://localhost:8766"},
    "an origin that is no string": {op: "click", list: "button", index: 0, origins: [1]},
    "a click with no ref": {op: "click"},
    "type into a button": {op: "type", list: "button", index: 0, text: "x", enter: false},
    "type with no text": {op: "type", list: "field", index: 0, enter: false},
    "type with enter not a boolean": {op: "type", list: "field", index: 0, text: "x", enter: "yes"},
    "scroll to left": {op: "scroll", to: "left"},
    "go with no url": {op: "go"},
    "go into the canvas": {op: "go", url: "http://visor-ds.localhost:8767/", canvas: true},
    "action with no name": {op: "action"},
  };
  for (const [name, keys] of Object.entries(SHAPES)) {
    rows[`a do outside its shape is refused: ${name}`] = async () => {
      const b = theme();
      const f = el({tag: "input", type: "text"});
      const {p, answer} = await doOn([b, f], keys);
      assert.strictEqual(answer.error, "not a command of the ECH0 layer");
      assert.deepStrictEqual([b.events, f.events, p.seen.scrolls, p.seen.assigned], [[], [], [], []]);
    };
  }
  rows["the source builds no selector and runs no code it is given"] = () => {
    const calls = [...source.matchAll(/querySelectorAll\(([^)]*)\)/g)].map((m) => m[1]);
    assert.deepStrictEqual(calls, ["selector", "ACTIONS"]);
    assert.deepStrictEqual([...source.matchAll(/\.closest\(/g)], [], "the fence never climbs with closest");
    assert(!source.includes("the.querySelectorAll"), "the fence builds no selector either");
    assert(!/\.value\s*=[^=]/.test(source), "no direct value write");
  };
  for (const [name, row] of Object.entries(rows)) {
    await row();
    console.log("ok: testTheDo: " + name);
  }
}

// The canvas: the frame hands over a port at each see; a canvas do goes only
// over it, never to "*".
async function testTheCanvasDo() {
  const FRAME_SEE = {title: "Spec", url: "http://spec.localhost:8767/", text: "Ficha", truncated: false,
                     buttons: [{label: "Descargar PDF", disabled: false}], fields: [], links: [], actions: []};
  // A panel that asked its canvas to see, and got `ports` with the answer.
  const panelSaw = async (ports) => {
    const p = page({role: "panel", canvas: true, next: [command("see")]});
    await settled();
    const id = p.seen.framePosts[0][0].id;
    p.fire("window", "message", {source: p.frameWindow, data: {ech0vcp: 1, kind: "seen", id, see: FRAME_SEE},
                                 ports});
    await settled();
    assert.strictEqual(results(p.seen).length, 1);
    return {p, id};
  };
  const canvasDo = (keys) => doCommand({canvas: true, op: "click", list: "button", index: 0, ...keys});
  const rows = {
    "a canvas do goes over the port of the last see, never to *": async () => {
      const channel = new MessageChannel();
      const {p, id} = await panelSaw([channel.port2]);
      const got = [];
      channel.port1.onmessage = (e) => got.push(e.data);
      p.push(canvasDo({}));
      await settled();
      assert.strictEqual(p.seen.framePosts.length, 1, "only the see's ask went to the frame's window");
      assert.strictEqual(got.length, 1);
      const message = JSON.parse(JSON.stringify(got[0]));
      assert.deepStrictEqual(Object.keys(message).sort(),
                             ["canvas", "ech0vcp", "id", "index", "kind", "list", "op", "origins", "see"]);
      assert.deepStrictEqual([message.kind, message.see, message.op, message.list, message.index, message.canvas],
                             ["do", id, "click", "button", 0, false]);
      assert.deepStrictEqual(message.origins, ORIGINS);
      assert.notStrictEqual(message.id, DO_ID, "a fresh id, never the command's");
      channel.port1.postMessage({ech0vcp: 1, kind: "did", id: message.id, done: true});
      await settled();
      assert.deepStrictEqual(doneOf(results(p.seen)[1]), {done: true, error: undefined});
    },
    "a canvas do answers only the frame's answer with its id": async () => {
      const channel = new MessageChannel();
      const {p} = await panelSaw([channel.port2]);
      let message = null;
      channel.port1.onmessage = (e) => { message = e.data; };
      p.push(canvasDo({}));
      await settled();
      channel.port1.postMessage({ech0vcp: 1, kind: "did", id: "x", done: true});
      channel.port1.postMessage({ech0vcp: 2, kind: "did", id: message.id, done: true});
      await settled();
      assert.strictEqual(to(p.seen, "result").length, 1, "still waiting");
      channel.port1.postMessage({ech0vcp: 1, kind: "did", id: message.id, error: "stale: see again"});
      channel.port1.postMessage({ech0vcp: 1, kind: "did", id: message.id, done: true});
      await settled();
      assert.strictEqual(to(p.seen, "result").length, 2, "the first answer wins");
      assert.strictEqual(results(p.seen)[1].error, "stale: see again");
      p.flush();
      await settled();
      assert.strictEqual(to(p.seen, "result").length, 2, "the wait that ends later answers nothing more");
    },
    "no answer from the canvas in 1500 ms is an error": async () => {
      const channel = new MessageChannel();
      const {p} = await panelSaw([channel.port2]);
      p.push(canvasDo({}));
      await settled();
      assert.deepStrictEqual(p.seen.timeouts.map(([, ms]) => ms).slice(-1), [1500]);
      p.flush();
      await settled();
      assert.strictEqual(results(p.seen)[1].error, "the canvas did not answer");
    },
    "a seen with no port, or two, keeps no port: a canvas do is stale": async () => {
      for (const ports of [[], undefined, [new MessageChannel().port2, new MessageChannel().port2]]) {
        const {p} = await panelSaw(ports);
        p.push(canvasDo({}));
        await settled();
        assert.strictEqual(results(p.seen)[1].error, "stale: see again");
      }
    },
    "a changed canvas src makes a canvas do stale": async () => {
      const channel = new MessageChannel();
      const got = [];
      channel.port1.onmessage = (e) => got.push(e.data);
      const {p} = await panelSaw([channel.port2]);
      p.canvasEl.srcAttr = "http://evil.localhost:8767/";
      p.push(canvasDo({}));
      await settled();
      assert.strictEqual(results(p.seen)[1].error, "stale: see again");
      assert.deepStrictEqual(got, []);
    },
    "a new see closes the old port: nothing goes over it again": async () => {
      const first = new MessageChannel();
      const got = [];
      first.port1.onmessage = (e) => got.push(e.data);
      const {p} = await panelSaw([first.port2]);
      p.push(command("see"));
      await settled();
      assert(first.port2.closed, "the old port is closed at the next see");
      assert.strictEqual(p.seen.framePosts.length, 2);
      p.flush();
      await settled();
      assert.strictEqual(results(p.seen).length, 2, "the second see answered with no frame");
      p.push(canvasDo({}));
      await settled();
      assert.deepStrictEqual(got, []);
      assert.strictEqual(results(p.seen)[2].error, "stale: see again");
    },
    "a framed layer hands one new port to each panel origin at each see, and closes the old ones": async () => {
      const panels = "http://localhost:8766 https://ana.nix-ai.com";
      const p = page({framed: true, panels, elements: [el({tag: "button", text: "Descargar PDF"})]});
      const ask = (id) => p.fire("window", "message", {source: p.win.parent, origin: "http://localhost:8766",
                                                       data: {ech0vcp: 1, kind: "see", id, max: MAX}});
      ask("f1");
      const first = p.seen.posts.filter(([m]) => m.kind === "seen");
      assert.deepStrictEqual(first.map(([, target, transfer]) => [target, transfer.length]),
                             [["http://localhost:8766", 1], ["https://ana.nix-ai.com", 1]]);
      assert.notStrictEqual(first[0][2][0], first[1][2][0]);
      ask("f2");
      const all = p.seen.posts.filter(([m]) => m.kind === "seen");
      assert.strictEqual(all.length, 4);
      const oldMine = first.map(([, , [port]]) => port.other);
      assert(oldMine.every((port) => port.closed), "the ports of the first see are closed");
      assert(all.slice(2).every(([, , [port]]) => !port.other.closed));
    },
    "a framed layer acts on a do over its port and answers over it": async () => {
      const b = el({tag: "button", text: "Descargar PDF"});
      const p = page({framed: true, elements: [b]});
      p.fire("window", "message", {source: p.win.parent, origin: "http://localhost:8766",
                                   data: {ech0vcp: 1, kind: "see", id: "f1", max: MAX}});
      const [[, , [port]]] = p.seen.posts.filter(([m]) => m.kind === "seen");
      const got = [];
      port.onmessage = (e) => got.push(e.data);
      const base = {ech0vcp: 1, kind: "do", see: "f1", op: "click", canvas: false, list: "button", index: 0,
                    origins: ORIGINS};
      port.postMessage({...base, id: "d1"});
      await settled();
      p.flush();
      await settled();
      assert.deepStrictEqual(b.events, CLICK_ORDER);
      port.postMessage({...base, id: "d2", see: "f0"});
      port.postMessage({...base, id: "d3", op: "go", list: null, index: null, url: "http://visor-ds.localhost:8767/"});
      port.postMessage({...base, id: "d4", canvas: true});
      port.postMessage({...base, id: "d5", kind: "see"});
      await settled();
      assert.deepStrictEqual(got.map((m) => [m.kind, m.id, m.done, m.error]), [
        ["did", "d1", true, undefined],
        ["did", "d2", undefined, "stale: see again"],
        ["did", "d3", undefined, "not a command of the ECH0 layer"],
        ["did", "d4", undefined, "not a command of the ECH0 layer"],
      ]);
      assert.strictEqual(b.events.length, CLICK_ORDER.length, "only d1 acted");
      assert.deepStrictEqual(p.seen.assigned, []);
    },
    "a framed layer's port from an older see acts no more": async () => {
      const b = el({tag: "button", text: "PDF"});
      const p = page({framed: true, elements: [b]});
      const ask = (id) => p.fire("window", "message", {source: p.win.parent, origin: "http://localhost:8766",
                                                       data: {ech0vcp: 1, kind: "see", id, max: MAX}});
      ask("f1");
      const [[, , [old]]] = p.seen.posts.filter(([m]) => m.kind === "seen");
      ask("f2");
      old.postMessage({ech0vcp: 1, kind: "do", id: "d1", see: "f1", op: "click", canvas: false, list: "button",
                       index: 0, origins: ORIGINS});
      await settled();
      assert.deepStrictEqual(b.events, []);
    },
  };
  for (const [name, row] of Object.entries(rows)) {
    await row();
    console.log("ok: testTheCanvasDo: " + name);
  }
}

// S2/do-leave-fence: a click on a link, a label or a form submit, and an
// Enter in a field that has a form, are refused before anything is
// dispatched (Hector's ruling: `go` follows a link, ech0#49); what
// remains (a plain button's or a marked action's page script, an Enter's
// keydown) is judged by the destination of the navigation it starts. The
// cases are the review's Classes, verbatim; one row per case and per
// further shape.
const LEAVE_CASES = [
  "submit-button click in a form holding a control named action (form.action clobbered)",
  "type with enter in such a form (form.action clobbered before requestSubmit)",
  "element inside an SVG a[href] (href is SVGAnimatedString, read as a same-origin relative)",
  "element inside an SVG a with only xlink:href (not matched by a[href])",
  "slotted element inside a shadow-tree a[href] (closest does not cross into the shadow tree)",
  "closed bound: judge the destination of whatever navigation the dispatched click or submit starts (e.g. capture-phase listeners over event.composedPath() reading HTMLAnchorElement/HTMLAreaElement/SVGAElement targets through prototype getters, and the submit event's submitter formAction or the HTMLFormElement.prototype action getter), refusing any link-like element it cannot read, with one probe row per case in real Chrome or a fake that models each shape",
];

const OWN = "http://site.localhost:8767";
const FOREIGN = "https://example.com";
const NO_FENCE = "this page cannot fence its links";
const NO_CLICK = "ECH0 clicks no link, label or form submit; for a link, go to its address";
const NO_SUBMIT = "ECH0 submits no form: type without enter";

// Cancelled at its navigate event: the answer, `preventDefault` called
// once, and nothing left the page.
function cancelled(p, answer, url) {
  assert.strictEqual(answer.error, "that would leave ECH0", JSON.stringify(answer));
  assert.deepStrictEqual(p.seen.navigations.map((n) => [n.url, n.prevented]), [[url, 1]]);
  assert.deepStrictEqual(p.seen.left, []);
}

// Refused before anything is dispatched.
function refusedBefore(p, answer, element, error = NO_CLICK) {
  assert.strictEqual(answer.error, error, JSON.stringify(answer));
  assert.deepStrictEqual(element.events, []);
  assert.deepStrictEqual(p.seen.navigations, []);
}

// A framed layer that answered its parent's see: {p, port, got}.
function framedSaw(elements, extra = {}) {
  const p = page({framed: true, elements, ...extra});
  p.fire("window", "message", {source: p.win.parent, origin: "http://localhost:8766",
                               data: {ech0vcp: 1, kind: "see", id: "f1", max: MAX}});
  const [[, , [port]]] = p.seen.posts.filter(([m]) => m.kind === "seen");
  const got = [];
  port.onmessage = (e) => got.push(e.data);
  return {p, port, got};
}
const portDo = (keys) => ({ech0vcp: 1, kind: "do", id: "d1", see: "f1", canvas: false, list: null, index: null,
                           origins: ORIGINS, ...keys});
const clickOn = (list) => ({op: "click", list, index: 0});
const enterGo = {op: "type", list: "field", index: 0, text: "go", enter: true};
// A plain button (type=button) whose page script starts `navigates`.
const scripted = (navigates, extra = {}) => el({tag: "button", text: "Run", attrs: {type: "button"}, navigates,
                                                ...extra});

async function testTheLeaveFence() {
  const [CLOBBER, ENTER, SVG, XLINK, SLOT, BOUND] = LEAVE_CASES;
  // A form whose `action` is a control named action (the page's DOM
  // clobbering): the layer must never read it.
  const clobbered = (navigates) => {
    const f = form(FOREIGN + "/post", {navigates});
    const reads = [];
    const control = el({tag: "input", type: "text", attrs: {name: "action"}, form: f});
    Object.defineProperty(f, "action", {get() { reads.push("action"); return control; }});
    return {f, reads};
  };
  const rows = {
    [CLOBBER]: async () => {
      const {f, reads} = clobbered({url: FOREIGN + "/post?action=x"});
      const b = el({tag: "button", text: "Send", form: f});
      const {p, answer} = await doOn([b], clickOn("button"));
      refusedBefore(p, answer, b);
      assert.deepStrictEqual([f.submitted, reads], [0, []]);
    },
    [ENTER]: async () => {
      const {f, reads} = clobbered({url: FOREIGN + "/post?action=go"});
      const q = el({tag: "input", type: "text", label: "Q", form: f, value: "before"});
      const {p, answer} = await doOn([q], enterGo);
      refusedBefore(p, answer, q, NO_SUBMIT);
      assert.deepStrictEqual([q.value, f.submitted, reads], ["before", 0, []]);
    },
    [SVG]: async () => {
      const url = FOREIGN + "/svg";
      const link = el({tag: "a", ns: SVG_NS, attrs: {href: url}});
      const inner = el({tag: "foreignObject", ns: SVG_NS, parent: link});
      const b = scripted({url}, {parent: inner});
      const {p, answer} = await doOn([b], clickOn("button"));
      refusedBefore(p, answer, b);
    },
    [XLINK]: async () => {
      const url = FOREIGN + "/xlink";
      const link = el({tag: "a", ns: SVG_NS, attrs: {"xlink:href": url}});
      const inner = el({tag: "foreignObject", ns: SVG_NS, parent: link});
      const b = scripted({url}, {parent: inner});
      const {p, answer} = await doOn([b], clickOn("button"));
      refusedBefore(p, answer, b);
    },
    [SLOT]: async () => {
      const url = FOREIGN + "/slot";
      const host = el({tag: "my-el"});
      const link = el({tag: "a", attrs: {href: url}, parent: shadow(host)});
      const slot = el({tag: "slot", parent: link});
      const b = scripted({url}, {parent: host, slot});
      const {p, answer} = await doOn([b], clickOn("button"));
      refusedBefore(p, answer, b);
    },
  };
  // The closed bound: every other shape. A link, an area, a submit with a
  // form and a link-wrapped element are refused before dispatch, even
  // inside ECH0; a plain button's script is judged by its destination.
  const bound = {
    "an area": async () => {
      const url = FOREIGN + "/area";
      const area = el({tag: "area", attrs: {href: url, role: "button", "aria-label": "Go"}, navigates: {url}});
      const {p, answer} = await doOn([area], clickOn("button"));
      refusedBefore(p, answer, area);
    },
    "a relative link under a foreign base href": async () => {
      const a = el({tag: "a", attrs: {href: "landed"}, text: "Rel", navigates: {url: FOREIGN + "/landed"}});
      const {p, answer} = await doOn([a], clickOn("link"), () => {}, {base: FOREIGN + "/"});
      refusedBefore(p, answer, a);
    },
    "a submit button whose formaction is foreign": async () => {
      const url = FOREIGN + "/formaction?";
      const b = el({tag: "button", text: "Send", form: form("/send"), attrs: {formaction: url}, navigates: {url}});
      const {p, answer} = await doOn([b], clickOn("button"));
      refusedBefore(p, answer, b);
    },
    "a submit button whose form attribute names a foreign form": async () => {
      const url = FOREIGN + "/other?";
      const b = el({tag: "button", text: "Send", attrs: {form: "f2"}, form: form(url, {navigates: {url}})});
      const {p, answer} = await doOn([b], clickOn("button"));
      refusedBefore(p, answer, b);
    },
    "a submit input of a foreign form": async () => {
      const url = FOREIGN + "/post?";
      const b = el({tag: "input", type: "submit", value: "Send", form: form(url, {navigates: {url}})});
      const {p, answer} = await doOn([b], clickOn("button"));
      refusedBefore(p, answer, b);
    },
    "an image input with a form": async () => {
      const f = form("/send", {navigates: {url: OWN + "/send?x=1&y=1"}});
      const b = el({tag: "input", type: "image", attrs: {role: "button", "aria-label": "Send"}, form: f});
      const {p, answer} = await doOn([b], clickOn("button"));
      refusedBefore(p, answer, b);
      assert.strictEqual(f.submitted, 0);
    },
    "a submit button's own form property never hides its form": async () => {
      const f = form("/send", {navigates: {url: OWN + "/send?"}});
      const b = el({tag: "button", text: "Send", form: f});
      Object.defineProperty(b, "form", {value: null});
      const {p, answer} = await doOn([b], clickOn("button"));
      refusedBefore(p, answer, b);
      assert.strictEqual(f.submitted, 0);
    },
    "a span inside a foreign link": async () => {
      const url = FOREIGN + "/inner";
      const s = el({tag: "span", text: "Go", attrs: {role: "button"}, parent: el({tag: "a", attrs: {href: url}}),
                    navigates: {url}});
      const {p, answer} = await doOn([s], clickOn("button"));
      refusedBefore(p, answer, s);
    },
    "a foreign link": async () => {
      const url = FOREIGN + "/";
      const a = el({tag: "a", attrs: {href: url}, text: "Out", navigates: {url}});
      const {p, answer} = await doOn([a], clickOn("link"));
      refusedBefore(p, answer, a);
    },
    "a download link": async () => {
      const url = FOREIGN + "/file.pdf";
      const a = el({tag: "a", attrs: {href: url, download: ""}, text: "PDF", navigates: {url}});
      const {p, answer} = await doOn([a], clickOn("link"));
      refusedBefore(p, answer, a);
    },
    "a javascript: link whose code navigates away": async () => {
      const url = FOREIGN + "/js";
      const a = el({tag: "a", attrs: {href: `javascript:location.href='${url}'`}, text: "Run", navigates: {url}});
      const {p, answer} = await doOn([a], clickOn("link"));
      refusedBefore(p, answer, a);
    },
    "a page listener that stops the click's propagation": async () => {
      const url = FOREIGN + "/stopper";
      const b = scripted({url}, {onclick: (e) => e.events.push("the page stopped the click")});
      const {p, answer} = await doOn([b], clickOn("button"));
      cancelled(p, answer, url);
    },
    "a marked action on a link": async () => {
      const url = FOREIGN + "/out";
      const a = el({tag: "a", attrs: {href: url, "data-vcp-action": "out"}, navigates: {url}});
      const {p, answer} = await doOn([a], {op: "action", name: "out"});
      refusedBefore(p, answer, a);
    },
    "a marked action whose script leaves": async () => {
      const url = FOREIGN + "/out";
      const b = scripted({url}, {attrs: {type: "button", "data-vcp-action": "out"}});
      const {p, answer} = await doOn([b], {op: "action", name: "out"});
      cancelled(p, answer, url);
    },
    "an element slotted into a closed shadow tree's link": async () => {
      const url = FOREIGN + "/closed";
      const host = el({tag: "my-el"});
      const b = scripted({url}, {parent: host});
      const {p, answer} = await doOn([b], clickOn("button"));
      cancelled(p, answer, url);
    },
    "a closed tree's link that targets a same-origin frame": async () => {
      const url = FOREIGN + "/closednamed";
      const b = scripted({url, frame: 0}, {parent: el({tag: "my-el"})});
      const {p, answer} = await doOn([b], clickOn("button"), () => {}, {frames: ["same"]});
      assert.strictEqual(answer.error, "that would leave ECH0");
      assert.deepStrictEqual(p.seen.navigations.map((n) => [n.url, n.frame, n.prevented]), [[url, 0, 1]]);
      assert.deepStrictEqual(p.seen.left, []);
    },
    "a frame is armed by index, whatever the page made window.length say": async () => {
      const url = FOREIGN + "/length";
      const b = scripted({url, frame: 1});
      const {p, answer} = await doOn([b], clickOn("button"), () => {}, {frames: ["cross", "same"], length: 0});
      assert.strictEqual(answer.error, "that would leave ECH0");
      assert.deepStrictEqual(p.seen.left, []);
      const warns = p.seen.warns.filter((w) => w[0] === "ECH0 layer: a frame it cannot fence:");
      assert.strictEqual(warns.length, 1, "the cross-origin frame is said and left out");
    },
    "a frame with no fence (opaque) is left out, the others armed": async () => {
      const url = FOREIGN + "/opaque";
      const b = scripted({url, frame: 1});
      const {p, answer} = await doOn([b], clickOn("button"), () => {}, {frames: ["opaque", "same"]});
      assert.strictEqual(answer.error, "that would leave ECH0");
      assert.deepStrictEqual(p.seen.left, []);
    },
    "a link that targets _blank, even inside ECH0": async () => {
      const a = el({tag: "a", attrs: {href: "/same", target: "_blank"}, text: "Tab", navigates: {url: OWN + "/same"}});
      const {p, answer} = await doOn([a], clickOn("link"));
      refusedBefore(p, answer, a);
    },
    "a link that targets a same-origin frame by name": async () => {
      const a = el({tag: "a", attrs: {href: "/same", target: "fr"}, text: "Fr"});
      const {p, answer} = await doOn([a], clickOn("link"), () => {}, {frames: ["same"]});
      refusedBefore(p, answer, a);
    },
    "a link that targets a cross-origin frame by name": async () => {
      const a = el({tag: "a", attrs: {href: FOREIGN + "/x", target: "fr"}, text: "Fr"});
      const {p, answer} = await doOn([a], clickOn("link"), () => {}, {frames: ["cross"]});
      refusedBefore(p, answer, a);
    },
    "a link with no target under a base target _blank": async () => {
      const a = el({tag: "a", attrs: {href: "/same"}, text: "Tab"});
      const base = el({tag: "base", attrs: {target: "_blank"}});
      const {p, answer} = await doOn([base, a], clickOn("link"));
      refusedBefore(p, answer, a);
    },
    "a page's own target property never hides the link": async () => {
      const a = el({tag: "a", attrs: {href: "/same", target: "_blank"}, text: "Tab"});
      Object.defineProperty(a, "target", {value: ""});
      const {p, answer} = await doOn([a], clickOn("link"));
      refusedBefore(p, answer, a);
    },
    "an SVG link that targets _blank": async () => {
      const link = el({tag: "a", ns: SVG_NS, attrs: {href: "/same", target: "_blank"}});
      const b = scripted(null, {parent: link});
      const {p, answer} = await doOn([b], clickOn("button"));
      refusedBefore(p, answer, b);
    },
    "an element in an open slot of a link that targets _blank": async () => {
      const host = el({tag: "my-el"});
      const link = el({tag: "a", attrs: {href: "/same", target: "_blank"}, parent: shadow(host)});
      const b = scripted(null, {parent: host, slot: el({tag: "slot", parent: link})});
      const {p, answer} = await doOn([b], clickOn("button"));
      refusedBefore(p, answer, b);
    },
    "an element in a shadow tree whose host is inside a link that targets _blank": async () => {
      const host = el({tag: "my-el", parent: el({tag: "a", attrs: {href: "/same", target: "_blank"}})});
      const b = scripted(null, {parent: shadow(host)});
      const {p, answer} = await doOn([b], clickOn("button"));
      refusedBefore(p, answer, b);
    },
    "an area that targets _blank": async () => {
      const area = el({tag: "area", attrs: {href: "/same", target: "_blank", role: "button", "aria-label": "Go"}});
      const {p, answer} = await doOn([area], clickOn("button"));
      refusedBefore(p, answer, area);
    },
    "a submit input whose formtarget is _blank": async () => {
      const b = el({tag: "input", type: "submit", value: "Send", attrs: {formtarget: "_blank"}, form: form("/send")});
      const {p, answer} = await doOn([b], clickOn("button"));
      refusedBefore(p, answer, b);
    },
    "a submit button whose formtarget is _blank": async () => {
      const b = el({tag: "button", text: "Send", attrs: {formtarget: "_blank"}, form: form("/send")});
      const {p, answer} = await doOn([b], clickOn("button"));
      refusedBefore(p, answer, b);
    },
    "a submit button of a form that targets _blank": async () => {
      const b = el({tag: "button", text: "Send", form: form("/send", {attrs: {target: "_blank"}})});
      const {p, answer} = await doOn([b], clickOn("button"));
      refusedBefore(p, answer, b);
    },
    "an Enter in a form that targets _blank, before anything is typed": async () => {
      const f = form("/send", {attrs: {target: "_blank"}});
      const q = el({tag: "input", type: "text", form: f, value: "before"});
      const {p, answer} = await doOn([q], enterGo);
      refusedBefore(p, answer, q, NO_SUBMIT);
      assert.deepStrictEqual([q.value, f.submitted], ["before", 0]);
    },
    "a link that pings a foreign address": async () => {
      const a = el({tag: "a", attrs: {href: "/same", ping: OWN + "/p " + FOREIGN + "/ping"}, text: "Ping"});
      const {p, answer} = await doOn([a], clickOn("link"));
      refusedBefore(p, answer, a);
    },
    "a relative ping under a foreign base href": async () => {
      const a = el({tag: "a", attrs: {href: OWN + "/same", ping: "ping"}, text: "Ping"});
      const {p, answer} = await doOn([a], clickOn("link"), () => {}, {base: FOREIGN + "/"});
      refusedBefore(p, answer, a);
    },
    "an own-origin link, even inside ECH0": async () => {
      const a = el({tag: "a", attrs: {href: "/next"}, text: "Next", navigates: {url: OWN + "/next"}});
      const {p, answer} = await doOn([a], clickOn("link"));
      refusedBefore(p, answer, a);
    },
    "a link to another artifact": async () => {
      const url = "http://visor-ds.localhost:8767/";
      const a = el({tag: "a", attrs: {href: url}, text: "V", navigates: {url}});
      const {p, answer} = await doOn([a], clickOn("link"));
      refusedBefore(p, answer, a);
    },
    "a #hash link": async () => {
      const a = el({tag: "a", attrs: {href: "#x"}, text: "X", navigates: {url: OWN + "/deck#x", sameDocument: true}});
      const {p, answer} = await doOn([a], clickOn("link"));
      refusedBefore(p, answer, a);
    },
    "_top, _self and _parent links at top level": async () => {
      for (const target of ["_top", "_self", "_SELF", "_parent"]) {
        const a = el({tag: "a", attrs: {href: "/same", target}, text: "T", navigates: {url: OWN + "/same"}});
        const {p, answer} = await doOn([a], clickOn("link"));
        refusedBefore(p, answer, a);
      }
    },
    "an own-origin ping": async () => {
      const a = el({tag: "a", attrs: {href: "/same", ping: "/p " + OWN + "/q"}, text: "P"});
      const {p, answer} = await doOn([a], clickOn("link"));
      refusedBefore(p, answer, a);
    },
    "an own-origin form": async () => {
      const f = form("/send", {navigates: {url: OWN + "/send?"}});
      const b = el({tag: "button", text: "Send", form: f});
      const {p, answer} = await doOn([b], clickOn("button"));
      refusedBefore(p, answer, b);
      assert.strictEqual(f.submitted, 0);
    },
    "a method=dialog form's submit button": async () => {
      const f = form("/dialog", {attrs: {method: "dialog"}});
      const b = el({tag: "button", text: "Close", form: f});
      const {p, answer} = await doOn([b], clickOn("button"));
      refusedBefore(p, answer, b);
      assert.strictEqual(f.submitted, 0);
    },
    "an Enter in an own-origin form": async () => {
      const f = form("/search", {navigates: {url: OWN + "/search?q=go"}});
      const q = el({tag: "input", type: "text", label: "Q", form: f, value: "before"});
      const {p, answer} = await doOn([q], enterGo);
      refusedBefore(p, answer, q, NO_SUBMIT);
      assert.deepStrictEqual([q.value, f.submitted], ["before", 0]);
    },
    "an Enter reads its form through the prototype getter, past the page's own form property": async () => {
      const f = form("/search", {navigates: {url: OWN + "/search?q=go"}});
      const q = el({tag: "input", type: "text", label: "Q", form: f, value: "before"});
      Object.defineProperty(q, "form", {value: null});
      const {p, answer} = await doOn([q], enterGo);
      refusedBefore(p, answer, q, NO_SUBMIT);
      assert.deepStrictEqual([q.value, f.submitted], ["before", 0]);
    },
    "a submit button whose form getter throws": async () => {
      const b = el({tag: "button", text: "Odd", broken: "form"});
      const {p, answer} = await doOn([b], clickOn("button"));
      refusedBefore(p, answer, b);
      assert.deepStrictEqual(p.seen.warns.map((w) => w[0]), ["ECH0 layer: an element it cannot read:"]);
    },
    "a destination address it cannot read": async () => {
      const b = scripted({url: "no address"});
      const {p, answer} = await doOn([b], clickOn("button"));
      cancelled(p, answer, "no address");
    },
    "a foreign navigation that cannot be cancelled is answered and said": async () => {
      const url = FOREIGN + "/forced";
      const b = scripted({url, cancelable: false});
      const {p, answer} = await doOn([b], clickOn("button"));
      assert.strictEqual(answer.error, "that would leave ECH0");
      assert.deepStrictEqual(p.seen.warns.map((w) => w[0]),
                             ["ECH0 layer: a navigation out of ECH0 that cannot be cancelled:"]);
    },
    "no Navigation API: nothing is dispatched": async () => {
      const a = el({tag: "a", attrs: {href: "/same"}, text: "Next"});
      const {p, answer} = await doOn([a], clickOn("link"), () => {}, {navigation: "none"});
      refusedBefore(p, answer, a, NO_FENCE);
    },
    "an opaque origin (currentEntry null): nothing is dispatched": async () => {
      const a = el({tag: "a", attrs: {href: "/same"}, text: "Next"});
      const {p, answer} = await doOn([a], clickOn("link"), () => {}, {navigation: "opaque"});
      refusedBefore(p, answer, a, NO_FENCE);
    },
    "a page with no HTMLButtonElement class cannot be fenced": async () => {
      const b = scripted(null);
      const {p, answer} = await doOn([b], clickOn("button"), () => {}, {drop: ["HTMLButtonElement"]});
      refusedBefore(p, answer, b, NO_FENCE);
    },
    "an Enter on a page that cannot be fenced types nothing": async () => {
      const f = form("/send");
      const q = el({tag: "input", type: "text", form: f, value: "before"});
      const {p, answer} = await doOn([q], enterGo, () => {}, {navigation: "opaque"});
      refusedBefore(p, answer, q, NO_FENCE);
      assert.deepStrictEqual([q.value, f.submitted], ["before", 0]);
    },
    "the canvas (an opaque origin) refuses click, action and Enter, and dispatches nothing": async () => {
      const b = el({tag: "button", text: "PDF"});
      const marked = el({tag: "button", text: "Print", attrs: {"data-vcp-action": "pdf"}});
      const q = el({tag: "input", type: "text", form: form("/s")});
      const {p, port, got} = framedSaw([b, marked, q], {navigation: "opaque"});
      port.postMessage(portDo({op: "click", list: "button", index: 0}));
      port.postMessage(portDo({id: "d2", op: "action", name: "pdf"}));
      port.postMessage(portDo({id: "d3", op: "type", list: "field", index: 0, text: "x", enter: true}));
      await settled();
      assert.deepStrictEqual(got.map((m) => [m.id, m.error]), [["d1", NO_FENCE], ["d2", NO_FENCE], ["d3", NO_FENCE]]);
      assert.deepStrictEqual([b.events, marked.events, q.events, p.seen.timeouts], [[], [], [], []]);
    },
    "the canvas still types without enter and scrolls": async () => {
      const q = el({tag: "input", type: "text"});
      const {port, got} = framedSaw([q], {navigation: "opaque"});
      port.postMessage(portDo({op: "type", list: "field", index: 0, text: "x", enter: false}));
      port.postMessage(portDo({id: "d2", op: "scroll", to: "down"}));
      await settled();
      assert.deepStrictEqual(got.map((m) => [m.id, m.done]), [["d1", true], ["d2", true]]);
      assert.strictEqual(q.value, "x");
    },
    "a link in a framed layer is refused over its port": async () => {
      const a = el({tag: "a", attrs: {href: "/same", target: "_top"}, text: "Top"});
      const {port, got} = framedSaw([a]);
      port.postMessage(portDo({op: "click", list: "link", index: 0}));
      await settled();
      assert.deepStrictEqual(got.map((m) => m.error), [NO_CLICK]);
      assert.deepStrictEqual(a.events, []);
    },
  };
  for (const [name, row] of Object.entries(bound)) rows[`${BOUND} :: ${name}`] = row;
  // What stays in ECH0 still works.
  const STAYS = {
    "an own-origin navigation a plain button's script starts is done before unload": async () => {
      const url = OWN + "/next";
      const b = scripted({url});
      const {p, answer, early} = await doOn([b], clickOn("button"));
      assert.deepStrictEqual([answer.done, early, p.seen.left, b.events], [true, true, [url], CLICK_ORDER]);
    },
    "a same-document one is done at the fence's end": async () => {
      const url = OWN + "/deck#x";
      const b = scripted({url, sameDocument: true});
      const {p, answer, early} = await doOn([b], clickOn("button"));
      assert.deepStrictEqual([answer.done, early, p.seen.left], [true, false, [url]]);
    },
    "a submit button with no form owner": async () => {
      const b = el({tag: "button", text: "Theme"});
      const {answer} = await doOn([b], clickOn("button"));
      assert.strictEqual(answer.done, true);
      assert.deepStrictEqual(b.events, CLICK_ORDER);
    },
    "a plain button of a foreign form": async () => {
      const b = el({tag: "button", text: "B", attrs: {type: "button"}, form: form(FOREIGN + "/post")});
      const {answer} = await doOn([b], clickOn("button"));
      assert.strictEqual(answer.done, true);
      assert.deepStrictEqual(b.events, CLICK_ORDER);
    },
    "a click on a checkbox that has a form": async () => {
      const f = form("/send", {navigates: {url: OWN + "/send?"}});
      const c = el({tag: "input", type: "checkbox", label: "Agree", form: f});
      const {answer} = await doOn([c], clickOn("field"));
      assert.deepStrictEqual([answer.done, c.events, f.submitted], [true, CLICK_ORDER, 0]);
    },
    "a click inside an SVG element named button (not an HTML button)": async () => {
      const svgButton = el({tag: "button", ns: SVG_NS});
      const b = scripted(null, {parent: svgButton});
      const {answer} = await doOn([b], clickOn("button"));
      assert.deepStrictEqual([answer.done, b.events], [true, CLICK_ORDER]);
    },
    "type without enter in a form field": async () => {
      const f = form("/search", {navigates: {url: OWN + "/search?q=go"}});
      const q = el({tag: "input", type: "text", label: "Q", form: f});
      const {p, answer} = await doOn([q], {op: "type", list: "field", index: 0, text: "go", enter: false});
      assert.deepStrictEqual([answer.done, q.value, f.submitted, p.seen.navigations], [true, "go", 0, []]);
    },
    "the fence judges for 1000 ms, then lets the page go by itself": async () => {
      const url = OWN + "/deck#x";
      const b = scripted({url, sameDocument: true});
      const p = page({elements: [b], next: [command("see")]});
      await settled();
      p.push(doCommand(clickOn("button")));
      await settled();
      assert.deepStrictEqual(p.seen.timeouts.map(([, ms]) => ms), [1000]);
      const later = FOREIGN + "/later";
      const {navigate} = require("./vcp-fake-page.js").current();
      navigate({url: later});
      assert.deepStrictEqual(p.seen.left, [url], "within the fence a later foreign navigation is cancelled");
      p.flush();
      await settled();
      assert.strictEqual(results(p.seen)[1].error, "that would leave ECH0", "and answered");
      assert.strictEqual(to(p.seen, "result").length, 2, "once: the fence's end answers nothing more");
      navigate({url: later});
      assert.deepStrictEqual(p.seen.left, [url, later], "after it, the page navigates by itself");
    },
    "a fence that ends never disarms the next one": async () => {
      const out = scripted({url: FOREIGN + "/"}, {text: "Out"});
      const hash = scripted({url: OWN + "/deck#x", sameDocument: true}, {text: "X"});
      const p = page({elements: [out, hash], next: [command("see")]});
      await settled();
      p.push(doCommand(clickOn("button")));
      await settled();
      assert.strictEqual(results(p.seen)[1].error, "that would leave ECH0");
      p.push(doCommand({op: "click", list: "button", index: 1}));
      await settled();
      const [[first], [second]] = p.seen.timeouts;
      first();
      const later = FOREIGN + "/later";
      require("./vcp-fake-page.js").current().navigate({url: later});
      assert.deepStrictEqual(p.seen.left, [OWN + "/deck#x"], "the second fence still judges");
      assert.deepStrictEqual(p.seen.navigations.at(-1), {url: later, frame: null, prevented: 1},
                             "judged once: each navigation is listened to once");
      second();
      await settled();
      assert.strictEqual(results(p.seen)[2].error, "that would leave ECH0");
    },
    "an answer whose fetch throws at once is said on the console": async () => {
      const b = scripted(null);
      const p = page({elements: [b], next: [command("see")]});
      await settled();
      p.answerWith("throw");
      p.push(doCommand(clickOn("button")));
      await settled();
      p.flush();
      await settled();
      assert.deepStrictEqual(b.events, CLICK_ORDER);
      const warns = p.seen.warns.filter((w) => w[0] === "ECH0 layer: the answer failed:");
      assert.strictEqual(warns.length, 1);
      assert.match(warns[0][1], /the page broke fetch/);
    },
  };
  for (const [name, row] of Object.entries(STAYS)) rows[`stays in ECH0 :: ${name}`] = row;
  for (const [name, row] of Object.entries(rows)) {
    await row();
    console.log("ok: testTheLeaveFence: " + name);
  }
}

// S2/do-leave-fence, review 2: a label forwards its activation to its
// control, off the clicked element's path; every label on the path (the
// clicked element included) is refused itself, its control never read. The
// cases are the review's Class, verbatim; each is modelled as the reviewer
// built it (a cross-origin named frame, the control's submit navigating
// it), and a dropped label check lets the forwarded submit leave.
const LABEL_CASES = [
  "label[for] to a submit button of a form that targets a cross-origin named iframe",
  "label wrapping the clicked element and a button form=f whose form targets a cross-origin named iframe",
  "label[for] to a submit button whose formtarget names a cross-origin iframe",
  "label[for] to an input type=image of a form that targets a cross-origin named iframe",
  "label[for] to an input type=submit of a form that targets a cross-origin named iframe",
  "label inside an open declarative shadow root (no script) slotting the clicked element, with the button and its form (target a cross-origin iframe) inside that shadow root",
  "closed bound: for every label on the path (the clicked element included), read its control through the HTMLLabelElement.prototype control getter and judge it with submitOf and linkOf like a path node (label is the only element whose activation forwards to another element without script), or judge every click event dispatched during the fence with a window capture listener over composedPath(), with one row per case in real Chrome or a fake that models label activation",
];

async function testTheLabelForwarding() {
  const [FOR_SUBMIT, WRAP_FORM_ATTR, FOR_FORMTARGET, FOR_IMAGE, FOR_INPUT_SUBMIT, DSD, CLOSED] = LABEL_CASES;
  const url = FOREIGN + "/landed?q=typed";
  // A form that targets the cross-origin frame "xo" (frame 0).
  const xoForm = () => form(FOREIGN + "/landed", {attrs: {target: "xo"}, navigates: {url, frame: 0}});
  const labelFor = (control) => el({tag: "label", text: "Send", attrs: {role: "button"}, control});
  // The clicked label (or element) is refused, and neither it nor its
  // control got anything.
  const row = async (clicked, control, extra = {}) => {
    const {p, answer} = await doOn([clicked], clickOn("button"), () => {}, {frames: ["cross"], ...extra});
    refusedBefore(p, answer, clicked, NO_CLICK);
    assert.deepStrictEqual([control.events, p.seen.left], [[], []]);
  };
  const rows = {
    [FOR_SUBMIT]: async () => {
      const b = el({tag: "button", text: "Go", form: xoForm()});
      await row(labelFor(b), b);
    },
    [WRAP_FORM_ATTR]: async () => {
      const b = el({tag: "button", text: "Go", attrs: {form: "f"}, form: xoForm()});
      const label = el({tag: "label", control: b});
      const s = el({tag: "span", text: "Send", attrs: {role: "button"}, parent: label});
      await row(s, b);
    },
    [FOR_FORMTARGET]: async () => {
      const b = el({tag: "button", text: "Go", attrs: {formtarget: "xo"}, form: form("/send"),
                    navigates: {url, frame: 0}});
      await row(labelFor(b), b);
    },
    [FOR_IMAGE]: async () => {
      const b = el({tag: "input", type: "image", form: xoForm()});
      await row(labelFor(b), b);
    },
    [FOR_INPUT_SUBMIT]: async () => {
      const b = el({tag: "input", type: "submit", value: "Go", form: xoForm()});
      await row(labelFor(b), b);
    },
    [DSD]: async () => {
      const host = el({tag: "my-el"});
      const root = shadow(host);
      const b = el({tag: "button", text: "Go", parent: root, form: xoForm()});
      const label = el({tag: "label", parent: root, control: b});
      const slot = el({tag: "slot", parent: label});
      const s = el({tag: "span", text: "Send", attrs: {role: "button"}, parent: host, slot});
      await row(s, b);
    },
  };
  const bound = {
    "a label for a checkbox": async () => {
      const c = el({tag: "input", type: "checkbox"});
      await row(labelFor(c), c);
    },
    "a label for a text input inside a link": async () => {
      const q = el({tag: "input", type: "text", parent: el({tag: "a", attrs: {href: url}})});
      await row(labelFor(q), q);
    },
    "a label chain (a label for c1, c1 inside a label for a submit button)": async () => {
      const b = el({tag: "button", text: "Go", form: xoForm()});
      const outer = el({tag: "label", control: b});
      const c1 = el({tag: "input", type: "checkbox", parent: outer});
      await row(labelFor(c1), b);
      assert.deepStrictEqual(c1.events, []);
    },
    "a label with no control": async () => {
      const label = labelFor(null);
      const {p, answer} = await doOn([label], clickOn("button"));
      refusedBefore(p, answer, label, NO_CLICK);
    },
  };
  for (const [name, fn] of Object.entries(bound)) rows[`${CLOSED} :: ${name}`] = fn;
  // The fake's own check: a label's activation reaches its control, so a
  // dispatched click would send the forwarded submit to the frame.
  rows["the fake forwards a label's activation to its control"] = async () => {
    const p = page({frames: ["cross"]});
    const b = el({tag: "button", text: "Go", form: xoForm()});
    labelFor(b).click();
    await settled();
    assert.deepStrictEqual([b.events, b.form.submitted, p.seen.left], [["click"], 1, [url]]);
  };
  for (const [name, fn] of Object.entries(rows)) {
    await fn();
    console.log("ok: testTheLabelForwarding: " + name);
  }
}

// T6/ping-separators: a ping list is split by a browser on every ASCII
// whitespace; each separator between an own-origin and a foreign ping is
// its own row. A link is refused whatever its ping (`go` follows a link).
const PING_CASES = {
  "tab": String.fromCharCode(9),
  "LF": String.fromCharCode(10),
  "FF": String.fromCharCode(12),
  "CR": String.fromCharCode(13),
  "mixed runs of them between an own-origin and a foreign ping URL": String.fromCharCode(32, 9, 13, 10, 12),
};

async function testThePingSeparators() {
  for (const [name, separator] of Object.entries(PING_CASES)) {
    const a = el({tag: "a", attrs: {href: "/same", ping: OWN + "/p" + separator + FOREIGN + "/ping"}, text: "Ping"});
    const {p, answer} = await doOn([a], clickOn("link"));
    refusedBefore(p, answer, a, NO_CLICK);
    console.log("ok: testThePingSeparators: " + name);
  }
}

// The panel keeps the canvas frame's port only from a see it answered with
// the frame in it (S-021-h suggestion 3).
async function testTheFramePortIsKeptOnlyAfterFit() {
  const FRAME_SEE = {title: "Spec", url: "http://spec.localhost:8767/", text: "Ficha", truncated: false,
                     buttons: [{label: "Descargar PDF", disabled: false}], fields: [], links: [], actions: []};
  // A panel that answered see1 with the frame and `first`'s port, then got a
  // see of `max` bytes whose frame answer carries `second`'s port.
  const twoSees = async (max, frameSee) => {
    const first = new MessageChannel();
    const second = new MessageChannel();
    const got = [];
    second.port1.onmessage = (e) => got.push(e.data);
    const p = page({role: "panel", canvas: true, next: [command("see")]});
    await settled();
    p.fire("window", "message", {source: p.frameWindow, ports: [first.port2],
                                 data: {ech0vcp: 1, kind: "seen", id: p.seen.framePosts[0][0].id, see: FRAME_SEE}});
    await settled();
    p.push(command("see", max));
    await settled();
    p.fire("window", "message", {source: p.frameWindow, ports: [second.port2],
                                 data: {ech0vcp: 1, kind: "seen", id: p.seen.framePosts[1][0].id, see: frameSee}});
    await settled();
    p.push(doCommand({canvas: true, op: "scroll", to: "down"}));
    await settled();
    return {p, second, got};
  };
  const rows = {
    "a see over the size cap keeps no frame port: a canvas do is stale and posts nothing": async () => {
      const {p, second, got} = await twoSees(10, FRAME_SEE);
      assert.strictEqual(results(p.seen)[1].error, "the view is over the size cap");
      assert.strictEqual(results(p.seen)[2].error, "stale: see again");
      assert.deepStrictEqual(got, []);
      assert.strictEqual(second.port2.closed, true, "the port is closed");
    },
    "a see whose frame the cap dropped keeps no frame port": async () => {
      const big = {...FRAME_SEE, title: "t".repeat(2000)};
      const {p, second, got} = await twoSees(1500, big);
      assert.strictEqual(results(p.seen)[1].see.frame, null);
      assert.strictEqual(results(p.seen)[2].error, "stale: see again");
      assert.deepStrictEqual(got, []);
      assert.strictEqual(second.port2.closed, true);
    },
  };
  for (const [name, row] of Object.entries(rows)) {
    await row();
    console.log("ok: testTheFramePortIsKeptOnlyAfterFit: " + name);
  }
}

// ECH0's own artifact template (artifacts/ui/index_template.html), as a fake page: its
// controls are built from the real template HTML (tag, attributes, whether
// they sit inside the form), and its own script runs against them. The
// template is born with its actions marked to be used by voice, so `do`
// must be able to run them.
function templatePage() {
  const page = require("fs").readFileSync(
    require("path").join(__dirname, "../../backend/adapters/files/ui/index_template.html"), "utf8");
  const html = page
    .replace(/\{\{/g, "{").replace(/\}\}/g, "}").replace(/\{title\}/g, "Notes");
  const attrsOf = (text) => {
    const attrs = {};
    // Double-quoted, single-quoted and unquoted values, as a browser reads them.
    for (const [, name, dq, sq, bare] of text.matchAll(/([\w:-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g)) {
      attrs[name.toLowerCase()] = dq ?? sq ?? bare ?? "";
    }
    return attrs;
  };
  const formStart = html.search(/<form\b/i);
  const formEnd = html.search(/<\/form>/i);
  let theForm = null;
  const labels = {};
  for (const [, rawAttrs, text] of html.matchAll(/<label\b([^>]*)>([^<]*)<\/label>/gi)) labels[attrsOf(rawAttrs).for] = text;
  const all = [];
  for (const m of html.matchAll(/<(form|input|button|ul)\b([^>]*)>(?:([^<]*)<\/\1>)?/gi)) {
    const [, rawTag, rawAttrs, text = ""] = m;
    const tag = rawTag.toLowerCase();
    const attrs = attrsOf(rawAttrs);
    const inForm = m.index > formStart && m.index < formEnd;
    const e = el({tag, attrs, text, type: (attrs.type ?? "text").toLowerCase(), label: labels[attrs.id] ?? null,
                  parent: inForm ? theForm : null, form: inForm && tag !== "ul" ? theForm : null,
                  onclick: (target) => ((target._listeners || {}).click || []).forEach(
                    (fn) => fn({type: "click", target, preventDefault() {}}))});
    if (tag === "form") theForm = e;
    if (tag === "ul") {
      e.children = [];
      e.appendChild = (child) => e.children.push(child);
      e.replaceChildren = () => { e.children = []; };
    }
    all.push(e);
  }
  const byId = (id) => all.find((e) => e.attrs.id === id) ?? null;
  const pageDocument = {
    getElementById: byId,
    querySelector(selector) {
      const name = selector.match(/^\[data-vcp-action=([\w-]+)\]$/)[1];
      return all.find((e) => e.attrs["data-vcp-action"] === name) ?? null;
    },
    createElement: (tag) => ({tag, textContent: ""}),
  };
  const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
  require("vm").runInNewContext(script, {document: pageDocument});
  return {controls: all.filter((e) => ["input", "button"].includes(e.tag)), byId, form: theForm};
}

async function testTheTemplateActions() {
  const rows = {
    "do action add-note is done on the template page and adds the note": async () => {
      const t = templatePage();
      const note = t.byId("note");
      const {answer} = await doOn(t.controls, {op: "action", name: "add-note"}, () => { note.value = "Buy milk"; });
      assert.deepStrictEqual(doneOf(answer), {done: true, error: undefined}, JSON.stringify(answer));
      assert.deepStrictEqual(t.byId("notes").children.map((li) => li.textContent), ["Buy milk"]);
      assert.strictEqual(note.value, "", "the field is cleared");
      assert.strictEqual(t.form.submitted, 0, "no form is submitted");
    },
    "do action clear-notes empties the list": async () => {
      const t = templatePage();
      t.byId("notes").appendChild({tag: "li", textContent: "old"});
      const {answer} = await doOn(t.controls, {op: "action", name: "clear-notes"});
      assert.strictEqual(answer.done, true, JSON.stringify(answer));
      assert.deepStrictEqual(t.byId("notes").children, []);
    },
    "Enter in #note is still refused (its input has a form)": async () => {
      const t = templatePage();
      const note = t.byId("note");
      const {answer} = await doOn(t.controls, {op: "type", list: "field", index: 0, text: "Buy milk", enter: true});
      assert.strictEqual(answer.error, NO_SUBMIT, JSON.stringify(answer));
      assert.deepStrictEqual([note.value, note.events, t.byId("notes").children], ["", [], []]);
    },
  };
  for (const [name, row] of Object.entries(rows)) {
    await row();
    console.log("ok: testTheTemplateActions: " + name);
  }
}

// The go addresses both readers share (vcp-go-urls.json): each address the
// Mac takes, the browser's URL parser reads with the same origin and the
// same href; the rows marked so make it throw.
function testTheGoAddresses() {
  const rows = JSON.parse(require("fs").readFileSync(require("path").join(__dirname, "vcp-go-urls.json"), "utf8"));
  let taken = 0;
  for (const row of rows) {
    let parsed = null;
    try {
      parsed = new URL(row.url);
    } catch (error) {
      parsed = null;
    }
    if (row.node === "throws") assert.strictEqual(parsed, null, JSON.stringify(row.url));
    else assert.notStrictEqual(parsed, null, JSON.stringify(row.url));
    if (row.origin !== null) {
      taken++;
      assert.strictEqual(parsed.origin, row.origin, JSON.stringify(row.url));
      assert.strictEqual(parsed.href, row.url, JSON.stringify(row.url));
    }
  }
  assert(taken >= 5 && rows.length >= 60);
  console.log(`ok: testTheGoAddresses: ${rows.length} addresses, ${taken} taken, each read alike by WHATWG URL`);
}

// The characters each component of a go address may hold
// (vcp-url-chars.json, Chrome 154's raw sets): Node's WHATWG URL keeps each
// one raw, and encodes every other printable byte, except `chrome_encodes`,
// the bytes Node keeps raw but Chrome encodes (so the Mac refuses them). A
// byte a component delimits is left out of that component.
function testTheUrlCharsAgreeWithNode() {
  const chars = JSON.parse(require("fs").readFileSync(require("path").join(__dirname, "vcp-url-chars.json"), "utf8"));
  assert.deepStrictEqual(chars.chrome_encodes, {path: "^|"});
  const shapes = {path: (c) => "/a" + c + "b", query: (c) => "/a?x" + c + "y", fragment: (c) => "/a#x" + c + "y"};
  const delimiters = {path: "?#", query: "#", fragment: ""};
  const wrong = [];
  let checked = 0;
  for (const [component, shape] of Object.entries(shapes)) {
    const encodes = chars.chrome_encodes[component] || "";
    for (let byte = 0x21; byte <= 0x7e; byte++) {
      const c = String.fromCharCode(byte);
      if (delimiters[component].includes(c)) continue;
      const url = "http://site.localhost:8767" + shape(c);
      let href = null;
      try {
        href = new URL(url).href;
      } catch (error) {
        href = null;
      }
      checked++;
      if ((href === url) !== (chars[component].includes(c) || encodes.includes(c))) {
        wrong.push(component + " 0x" + byte.toString(16).toUpperCase());
      }
    }
  }
  assert.deepStrictEqual(wrong, [], "the allowlist against Node's raw set");
  console.log(`ok: testTheUrlCharsAgreeWithNode: ${checked} bytes, each read as the allowlist says`);
}

// ── presenter mode (S-021-i) ──────────────────────────────────────────────

const FOLLOW_URL = "http://site.localhost:8767/.ech0/vcp/follow";
const BACKSLASH = String.fromCharCode(92);
const NOTE_EN = "ECH0 · Following the presenter";
const NOTE_ES = "ECH0 · Siguiendo al presentador";
// One answer of the follow route with a presentation on.
const presenting = (keys = {}) => ({status: 200, json: {present: {seq: 3, path: null, scroll: null, lead: false,
                                                                   ...keys}}});
const presentNull = {status: 200, json: {present: null}};
const followBodies = (seen) => seen.follows.map(([, options]) => JSON.parse(options.body));
const follows = (seen) => seen.follows.length;
const scrollTos = (seen) => seen.scrolls.filter(([kind]) => kind === "scrollTo");
const notes = (seen) => seen.created.filter((made) => made.tag === "ech0-note");
const followWarns = (seen) => seen.warns.filter((w) => w[0] === "ECH0 layer: the follow failed:");
const timeoutsOf = (seen, ms) => seen.timeouts.filter(([, t]) => t === ms).length;

async function followed(keys, extra = {}) {
  const p = page({follow: [presenting(keys)], ...extra});
  await settled();
  return p;
}

// A follower applies only a same-origin path and a scroll share, and never
// runs anything an answer carries.
async function testTheFollower() {
  const rows = {
    "a top-level page follows its own origin with {v, view, since: 0}, apart from its report": async () => {
      const p = page();
      await settled();
      assert.strictEqual(follows(p.seen), 1);
      const [[url, options]] = p.seen.follows;
      assert.strictEqual(url, FOLLOW_URL);
      assert.strictEqual(options.method, "POST");
      assert.strictEqual(options.credentials, "same-origin");
      assert.deepStrictEqual(JSON.parse(options.body), {v: 1, view: reports(p.seen)[0].view, since: 0});
    },
    "a same-origin path is assigned, and it asks again at once with the new since": async () => {
      const p = await followed({path: "/other?x=1#h", seq: 7, scroll: 0.5});
      assert.deepStrictEqual(p.seen.assigned, ["http://site.localhost:8767/other?x=1#h"]);
      assert.deepStrictEqual(followBodies(p.seen).map((b) => b.since), [0, 7]);
      assert.deepStrictEqual(scrollTos(p.seen), [], "a page it leaves is not scrolled");
    },
    "the current address is not assigned again, and the scroll applies": async () => {
      const p = await followed({path: "/deck#2", scroll: 0.5});
      assert.deepStrictEqual(p.seen.assigned, []);
      assert.deepStrictEqual(scrollTos(p.seen), [["scrollTo", 0, 2000]]);
    },
    "a hash-only change is assigned and still scrolls": async () => {
      const p = await followed({path: "/deck#3", scroll: 0.25});
      assert.deepStrictEqual(p.seen.assigned, ["http://site.localhost:8767/deck#3"]);
      assert.deepStrictEqual(scrollTos(p.seen), [["scrollTo", 0, 1000]]);
    },
    "scroll 0 and 1 land on the ends of the range": async () => {
      assert.deepStrictEqual(scrollTos((await followed({scroll: 0})).seen), [["scrollTo", 0, 0]]);
      assert.deepStrictEqual(scrollTos((await followed({scroll: 1})).seen), [["scrollTo", 0, 4000]]);
      const short = await followed({scroll: 1}, {scrollHeight: 500});
      assert.deepStrictEqual(scrollTos(short.seen), [["scrollTo", 0, 0]], "a page shorter than its window");
    },
    "a lead: true answer applies nothing": async () => {
      const p = await followed({lead: true, path: "/elsewhere", scroll: 0.5});
      assert.deepStrictEqual([p.seen.assigned, scrollTos(p.seen), notes(p.seen).length], [[], [], 0]);
    },
    "present: null applies nothing and asks again after 5000 ms": async () => {
      const p = page({follow: [presentNull]});
      await settled();
      assert.deepStrictEqual([p.seen.assigned, scrollTos(p.seen), follows(p.seen)], [[], [], 1]);
      assert.strictEqual(timeoutsOf(p.seen, 5000), 1);
      p.flush();
      await settled();
      assert.strictEqual(follows(p.seen), 2, "then it asks again");
      assert.deepStrictEqual(followBodies(p.seen)[1].since, 0);
    },
    "403, 404 and 405 stop following for good": async () => {
      for (const status of [403, 404, 405]) {
        const p = page({follow: [{status}]});
        await settled();
        p.flush();
        p.tick();
        await settled();
        assert.strictEqual(follows(p.seen), 1, String(status));
        assert.deepStrictEqual([p.seen.timeouts.length, followWarns(p.seen).length], [0, 0], String(status));
      }
    },
    "a 503, a 500 or a failed fetch is said and waits 5000 ms": async () => {
      for (const answer of [{status: 503}, {status: 500}, "reject"]) {
        const p = page({follow: [answer]});
        await settled();
        const [warn] = followWarns(p.seen);
        assert.match(warn[1], answer === "reject" ? /network down/ : new RegExp("the follow answered " + answer.status));
        assert.strictEqual(timeoutsOf(p.seen, 5000), 1);
        assert.strictEqual(follows(p.seen), 1, "no follow while it waits");
        p.flush();
        await settled();
        assert.strictEqual(follows(p.seen), 2, "then it asks again");
      }
    },
    "the panel never follows": async () => {
      const p = page({role: "panel", canvas: true});
      await settled();
      assert.strictEqual(follows(p.seen), 0);
    },
    "a framed layer never follows": async () => {
      for (const role of [null, "panel"]) {
        const p = page({framed: true, role});
        await settled();
        assert.strictEqual(follows(p.seen), 0);
      }
    },
    "a backslash in the query is assigned as it is": async () => {
      const p = await followed({path: "/a?x=" + BACKSLASH + "y"});
      assert.deepStrictEqual(p.seen.assigned, ["http://site.localhost:8767/a?x=" + BACKSLASH + "y"]);
    },
    "a backslash in the fragment is assigned as it is": async () => {
      const p = await followed({path: "/a#x" + BACKSLASH + "y"});
      assert.deepStrictEqual(p.seen.assigned, ["http://site.localhost:8767/a#x" + BACKSLASH + "y"]);
    },
    "a visitor whose report got 403 still follows": async () => {
      const p = page({status: 403, follow: [presenting({path: "/other"})]});
      await settled();
      assert.strictEqual(p.seen.cleared, 1, "the report stopped");
      assert.deepStrictEqual(p.seen.assigned, ["http://site.localhost:8767/other"]);
      assert.strictEqual(follows(p.seen), 2);
    },
  };
  // A forged path never leaves the page's own origin.
  const FORGED = {
    "//evil.example/": "//evil.example/",
    "https://evil.example/": "https://evil.example/",
    "a backslash, then evil": BACKSLASH + "evil",
    "a slash and a backslash, then evil.example": "/" + BACKSLASH + "evil.example",
    "a path with a backslash inside": "/a" + BACKSLASH + "b",
    "a backslash before the query": "/a" + BACKSLASH + "b?x=1",
    "a backslash before the fragment": "/a" + BACKSLASH + "b#x",
    "the page's own origin, absolute": "http://site.localhost:8767/x",
    // The URL parser drops a tab or a newline anywhere: "/<tab>/evil" reads as "//evil".
    "a slash, a tab, a slash": "/" + String.fromCharCode(9) + "/evil.example/",
    "a slash, a newline, a slash": "/" + String.fromCharCode(10) + "/evil.example/",
    // Its own origin, protocol-relative or through a backslash: still refused.
    "its own origin, protocol-relative": "//site.localhost:8767/x",
    "its own origin, after a backslash": "/" + BACKSLASH + "site.localhost:8767/x",
    "no leading slash": "evil",
    "empty": "",
  };
  for (const [name, path] of Object.entries(FORGED)) {
    rows[`a forged path is never assigned: ${name}`] = async () => {
      const p = await followed({path, scroll: 0.5});
      assert.deepStrictEqual(p.seen.assigned, []);
      assert.deepStrictEqual(scrollTos(p.seen), [["scrollTo", 0, 2000]], "the scroll still applies");
    };
  }
  // A scroll outside 0 to 1 is never applied.
  for (const scroll of [NaN, 2, -0.5, Infinity, -Infinity]) {
    rows[`a scroll of ${scroll} is never applied`] = async () => {
      const p = await followed({scroll});
      assert.deepStrictEqual(scrollTos(p.seen), []);
    };
  }
  // An answer outside its closed shape is said, applies nothing, never runs
  // anything and waits 5000 ms.
  const COMMAND = {id: COMMAND_ID, kind: "see", max: MAX};
  const SHAPES = {
    "a command next to present: null": {present: null, command: COMMAND},
    "a command inside the state": {present: {seq: 1, path: "/x", scroll: 0.5, lead: false, command: COMMAND}},
    "seq as text": {present: {seq: "3", path: "/x", scroll: 0.5, lead: false}},
    "seq negative": {present: {seq: -1, path: "/x", scroll: 0.5, lead: false}},
    "seq 1.5": {present: {seq: 1.5, path: "/x", scroll: 0.5, lead: false}},
    "path a number": {present: {seq: 1, path: 3, scroll: 0.5, lead: false}},
    'scroll "0.5"': {present: {seq: 1, path: "/x", scroll: "0.5", lead: false}},
    'lead "true"': {present: {seq: 1, path: "/x", scroll: 0.5, lead: "true"}},
    "no lead": {present: {seq: 1, path: "/x", scroll: 0.5}},
    "present an array": {present: []},
    "no present": {},
    "null": null,
  };
  for (const [name, json] of Object.entries(SHAPES)) {
    rows[`an answer outside its shape applies nothing: ${name}`] = async () => {
      const p = page({follow: [{status: 200, json}], next: []});
      await settled();
      assert.deepStrictEqual([p.seen.assigned, scrollTos(p.seen), notes(p.seen).length], [[], [], 0]);
      assert.strictEqual(to(p.seen, "result").length, 0, "nothing is run");
      assert.strictEqual(followWarns(p.seen).length, 1);
      assert.strictEqual(timeoutsOf(p.seen, 5000), 1);
      assert.strictEqual(follows(p.seen), 1);
    };
  }
  for (const [name, row] of Object.entries(rows)) {
    await row();
    console.log("ok: testTheFollower: " + name);
  }
}

// Every top-level report carries its scroll share; the lead also reports on
// scroll, at most every 250 ms.
async function testTheLeadReportsScroll() {
  const rows = {
    "a report carries scrollY over the scroll range, 0 to 1, in 4 digits": async () => {
      const share = async (extra) => {
        const p = page(extra);
        await settled();
        return reports(p.seen)[0].scroll;
      };
      assert.strictEqual(await share({}), 0);
      assert.strictEqual(await share({scrollY: 2000}), 0.5);
      assert.strictEqual(await share({scrollY: 4000}), 1);
      assert.strictEqual(await share({scrollY: 9000}), 1, "clamped at 1");
      assert.strictEqual(await share({scrollY: -50}), 0, "clamped at 0");
      assert.strictEqual(await share({scrollY: 1234}), 0.3085);
      assert.strictEqual(await share({scrollY: 0, scrollHeight: 500}), 0, "a page shorter than its window");
      assert.strictEqual(await share({scrollY: 10, scrollHeight: 1000}), 1, "a range of 0 counts as 1");
    },
    "the lead reports on scroll at most every 250 ms": async () => {
      const p = await followed({lead: true});
      const before = to(p.seen, "report").length;
      for (let i = 0; i < 5; i++) p.fire("window", "scroll");
      assert.strictEqual(timeoutsOf(p.seen, 250), 1, "one report per 250 ms");
      assert.strictEqual(to(p.seen, "report").length, before, "not before the 250 ms");
      p.win.scrollY = 2000;
      p.flush();
      await settled();
      assert.strictEqual(to(p.seen, "report").length, before + 1);
      assert.strictEqual(reports(p.seen).at(-1).scroll, 0.5);
      p.fire("window", "scroll");
      assert.strictEqual(timeoutsOf(p.seen, 250), 1, "the next 250 ms");
    },
    "a follower never reports on scroll": async () => {
      const p = await followed({lead: false});
      const before = to(p.seen, "report").length;
      p.fire("window", "scroll");
      assert.deepStrictEqual([timeoutsOf(p.seen, 250), to(p.seen, "report").length], [0, before]);
    },
    "with no presentation a scroll reports nothing": async () => {
      const p = page();
      await settled();
      p.fire("window", "scroll");
      assert.deepStrictEqual([timeoutsOf(p.seen, 250), to(p.seen, "report").length], [0, 1]);
    },
    "a lead that is no longer the lead stops reporting on scroll": async () => {
      const p = page({follow: [presenting({lead: true}), presenting({seq: 4, lead: false})]});
      await settled();
      p.fire("window", "scroll");
      assert.strictEqual(timeoutsOf(p.seen, 250), 0);
    },
    "present: null ends leading": async () => {
      const p = page({follow: [presenting({lead: true}), presentNull]});
      await settled();
      p.fire("window", "scroll");
      assert.strictEqual(timeoutsOf(p.seen, 250), 0);
    },
    "a lead whose follow stops for good stops leading": async () => {
      const p = page({follow: [presenting({lead: true}), {status: 403}]});
      await settled();
      p.fire("window", "scroll");
      assert.strictEqual(timeoutsOf(p.seen, 250), 0);
    },
    "a scroll report of a lead gone out of view is still one report": async () => {
      const p = await followed({lead: true});
      p.fire("window", "scroll");
      const before = to(p.seen, "report").length;
      p.flush();
      await settled();
      assert.strictEqual(to(p.seen, "report").length, before + 1);
    },
  };
  for (const [name, row] of Object.entries(rows)) {
    await row();
    console.log("ok: testTheLeadReportsScroll: " + name);
  }
}

// A follower shows an ECH0 note while it follows: outside `body`, in a
// closed shadow root, its text set as text, styled through CSSOM only.
async function testTheFollowNote() {
  const rows = {
    "the note is an ech0-note on the document element, in a closed shadow root, in English": async () => {
      const p = await followed({});
      const [note] = notes(p.seen);
      assert.deepStrictEqual(p.seen.appended, [note], "on documentElement, never in body");
      assert.strictEqual(note.shadow, "closed");
      assert.deepStrictEqual(note.children.map((c) => c.textContent), [NOTE_EN]);
      const styles = Object.fromEntries(note.style.map(([name, value]) => [name, value]));
      assert.strictEqual(styles["pointer-events"], "none");
      assert.strictEqual(styles.position, "fixed");
      assert(note.style.every(([, , priority]) => priority === "important"));
      assert.strictEqual(note.removed, 0);
    },
    "in Spanish when the page's language starts with es": async () => {
      for (const language of ["es", "es-PR", "ES-es"]) {
        const [note] = notes((await followed({}, {language})).seen);
        assert.deepStrictEqual(note.children.map((c) => c.textContent), [NOTE_ES], language);
      }
      const [other] = notes((await followed({}, {language: "en-GB"})).seen);
      assert.deepStrictEqual(other.children.map((c) => c.textContent), [NOTE_EN]);
    },
    "one note for two states": async () => {
      const p = page({follow: [presenting(), presenting({seq: 4})]});
      await settled();
      assert.strictEqual(notes(p.seen).length, 1);
      assert.strictEqual(p.seen.appended.length, 1);
    },
    "present: null removes the note": async () => {
      const p = page({follow: [presenting(), presentNull]});
      await settled();
      assert.strictEqual(notes(p.seen)[0].removed, 1);
    },
    "lead: true removes the note": async () => {
      const p = page({follow: [presenting(), presenting({seq: 4, lead: true})]});
      await settled();
      assert.strictEqual(notes(p.seen)[0].removed, 1);
    },
    "a 403 removes the note": async () => {
      const p = page({follow: [presenting(), {status: 403}]});
      await settled();
      assert.strictEqual(notes(p.seen)[0].removed, 1);
    },
    "a failed follow keeps the note": async () => {
      const p = page({follow: [presenting(), {status: 503}]});
      await settled();
      assert.strictEqual(notes(p.seen)[0].removed, 0);
    },
    "see never reads the note": async () => {
      const p = page({follow: [presenting()], next: [command("see")]});
      await settled();
      assert.strictEqual(notes(p.seen).length, 1);
      assert.strictEqual(results(p.seen)[0].see.text, "Deck");
    },
    "the note's texts are the layer's own": async () => {
      assert(source.includes('var NOTE_EN = "' + NOTE_EN + '";'));
      assert(source.includes('var NOTE_ES = "' + NOTE_ES + '";'));
    },
  };
  for (const [name, row] of Object.entries(rows)) {
    await row();
    console.log("ok: testTheFollowNote: " + name);
  }
}
