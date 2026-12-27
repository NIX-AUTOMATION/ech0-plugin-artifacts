/**
 * Runs the parts of ui/remote.js that have no page in them, for test_remote_page.py, with a clock the test moves:
 *
 *     node remote_harness.mjs <remote.js> <<< '[{"do": …}, …]'
 *
 * Each step is one of: {touches: mode}, then {down|move: [id, x, y]}, {up: id}, {cancel: true} and {pass: ms}; {hands:
 * {gap, most}}, then {add: [events…]}, {answer: value | "error"} (the oldest call on the way) and {pass: ms}; {view:
 * [w, h, vw, vh]}, then {pinch: [cx, cy, ratio]}, {pan: [dx, dy]}, {follow: [x, y]}, {at: [cx, cy]}; {diff: [was,
 * now]}; {key: event, apple}; {whole: [events…]}; {messages: [base64 pieces…]}; {clicks: [[button, x, y, ms]…]};
 * {version: true}. It prints what each said.
 */
import fs from "node:fs";
import { pathToFileURL } from "node:url";

const R = await import(pathToFileURL(process.argv[2]).href);
const steps = JSON.parse(fs.readFileSync(0, "utf8"));
let now = 1000;
const timers = [];
const wait = (run, ms) => { const one = { at: now + ms, run }; timers.push(one); return () => { const i = timers.indexOf(one); if (i >= 0) timers.splice(i, 1); }; };
function pass(ms) {
  const until = now + ms;
  for (;;) {
    timers.sort((a, b) => a.at - b.at);
    if (!timers.length || timers[0].at > until) break;
    const one = timers.shift();
    now = Math.max(now, one.at);
    one.run();
  }
  now = until;
}
const round = (v) => (typeof v === "number" ? Math.round(v * 1000) / 1000 : v);
const out = [];
let touches = null, hands = null, view = null, said = [], flying = [];
const look = () => [view.zoom, view.x, view.y].map(round);
for (const step of steps) {
  said = [];
  if (step.touches) { touches = new R.Touches({ mode: step.touches, now: () => now, wait, on: (...what) => said.push(what.map(round)) }); }
  else if (step.down) touches.down(...step.down);
  else if (step.move) touches.move(...step.move);
  else if ("up" in step) touches.up(step.up);
  else if (step.cancel) touches.cancel();
  else if (step.pass) pass(step.pass);
  else if (step.hands) {
    flying = [];
    hands = new R.Hands({ ...step.hands, now: () => now, wait, on: (why) => said.push(["told", why]),
      call: (n, events) => { said.push(["call", n, events]); return new Promise((yes, no) => flying.push([yes, no])); } });
  } else if (step.add) hands.add(...step.add);
  else if ("answer" in step) { const [yes, no] = flying.shift(); if (step.answer === "error") no(new Error("the road was cut")); else yes(step.answer); await new Promise((r) => setTimeout(r, 0)); }
  else if (step.view) { view = new R.View(); view.size(step.view[0], step.view[1]); view.video(step.view[2], step.view[3]); said.push(look()); }
  else if (step.pinch) { view.pinch(...step.pinch); said.push(look()); }
  else if (step.pan) { view.pan(...step.pan); said.push(look()); }
  else if (step.follow) { const p = { x: step.follow[0], y: step.follow[1] }; view.follow(p); const at = view.place(p); said.push([round(at.x), round(at.y)]); }
  else if (step.at) said.push(view.at(...step.at));
  else if (step.diff) said.push(R.typedDiff(...step.diff));
  else if (step.key) said.push(R.keyOf(step.key, !!step.apple));
  else if (step.whole) { const w = new R.WholeActions(async (action) => { said.push(action); }); await w.call(1, step.whole); }
  else if (step.messages) { const m = new R.Messages((kind, body) => said.push([kind, Buffer.from(body).toString("latin1")])); for (const piece of step.messages) m.push(new Uint8Array(Buffer.from(piece, "base64"))); }
  else if (step.clicks) { const c = new R.Clicks(() => now); for (const [button, x, y, ms] of step.clicks) { now += ms; said.push(c.press(button, x, y)); } }
  else if (step.version) said.push(R.VERSION);
  out.push(said);
}
process.stdout.write(JSON.stringify(out));
