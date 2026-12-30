/**
 * Computer Screen's live picture and the owner's hands on it, for Artefactos' page (screen.js, #pantalla): a remote
 * desktop as people know them. An ES module that screen.js loads the first time the page is opened.
 *
 * In the page it is the picture alone, only to look at, and «Controlar». Control takes the whole window: the picture
 * edge to edge on black, a small floating bar (leave, zoom, keys, settings) and the pointer drawn here, so it answers
 * the hand at once whatever the road to the computer is.
 *
 * - Video: `live_view.get`'s `video` is one long answer of messages (computer-screen/backend/domain/wire.py), decoded
 *   by the browser (WebCodecs); what was drawn is said back (`seen`) so the encoder keeps to the road. A browser with
 *   no decoder, or a computer with no video, gets the stream of pictures (`stream`).
 * - Hands: what the finger, the mouse and the keys do goes as it happens in small numbered calls
 *   (`remote_control.live`); a Computer Screen from before 1.2.0 gets whole actions (`remote_control.input`).
 * - Only what the person does counts: an event a program made (`isTrusted` false) moves nothing.
 *
 * The parts with no page in them are exported for the tests: Messages, View, Hands, Touches, Clicks, typedDiff,
 * keyOf, heldWith, WholeActions.
 */
export const VERSION = "2.12.0"; // the plugin's: screen.js asks for this file by it

// reactive: the page's own clock for a gesture, a retry or a note on screen; nothing is asked of ECH0 by it
export const later = (run, ms) => { const id = setTimeout(run, ms); return () => clearTimeout(id); };
const clock = () => performance.now();
const between = (low, value, high) => Math.min(high, Math.max(low, value));
const share = (value) => Math.round(between(0, value, 1) * 100000) / 100000;

// ── the messages of the video ───────────────────────────────────────────────────────────────────────────────────────
export const KIND = Object.freeze({ HELLO: 0, CONFIG: 1, KEY: 2, DELTA: 3, POINTER: 4, PULSE: 5, ERROR: 6 });

/** Cuts the answer, as its pieces come, into its messages: `on(kind, body)`. */
export class Messages {
  constructor(on) { this.on = on; this.head = new Uint8Array(5); this.have = 0; this.body = null; this.kind = 0; }
  push(piece) {
    let at = 0;
    while (at < piece.length || (this.body && this.have === this.body.length)) {
      if (!this.body) {
        const take = Math.min(5 - this.have, piece.length - at);
        this.head.set(piece.subarray(at, at + take), this.have);
        this.have += take; at += take;
        if (this.have < 5) return;
        const size = new DataView(this.head.buffer).getUint32(0) - 1;
        if (size > 64 * 1024 * 1024) throw new Error("not the live video");
        this.kind = this.head[4];
        this.body = new Uint8Array(size);
        this.have = 0;
      }
      const take = Math.min(this.body.length - this.have, piece.length - at);
      this.body.set(piece.subarray(at, at + take), this.have);
      this.have += take; at += take;
      if (this.have < this.body.length) return;
      const body = this.body;
      this.body = null; this.have = 0;
      this.on(this.kind, body);
    }
  }
}
const words = (body) => JSON.parse(new TextDecoder().decode(body));
const bytes = (base64) => Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));

// ── where the picture is on the glass ───────────────────────────────────────────────────────────────────────────────
/** The picture (`vw` x `vh`, the display's own points) inside the stage (`w` x `h`): how big, from where, and which
 *  point of the display is under a point of the stage. Never leaves an empty band the picture could fill. */
export class View {
  constructor() { Object.assign(this, { w: 1, h: 1, vw: 16, vh: 9, zoom: 1, x: 0, y: 0 }); }
  get fit() { return Math.min(this.w / this.vw, this.h / this.vh); }
  get scale() { return this.fit * this.zoom; }
  get most() { return Math.max(4, 3 / this.fit); }
  /** The zoom at which the picture covers the whole stage. */
  get cover() { return between(1, Math.max(this.w / this.vw, this.h / this.vh) / this.fit, this.most); }
  size(w, h) { this.w = Math.max(1, w); this.h = Math.max(1, h); return this.settle(); }
  video(vw, vh) { this.vw = Math.max(1, vw); this.vh = Math.max(1, vh); return this.settle(); }
  settle() {
    this.zoom = between(1, this.zoom, this.most);
    const along = (size, room, at) => (size <= room ? (room - size) / 2 : between(room - size, at, 0));
    this.x = along(this.vw * this.scale, this.w, this.x);
    this.y = along(this.vh * this.scale, this.h, this.y);
    return this;
  }
  place(p) { return { x: this.x + p.x * this.vw * this.scale, y: this.y + p.y * this.vh * this.scale }; }
  /** The point of the display (0 to 1) under a point of the stage; null outside the picture unless `inside`. */
  at(cx, cy, inside) {
    const x = (cx - this.x) / (this.vw * this.scale), y = (cy - this.y) / (this.vh * this.scale);
    if (!inside && !(x >= 0 && x <= 1 && y >= 0 && y <= 1)) return null;
    return { x: share(x), y: share(y) };
  }
  pan(dx, dy) { this.x += dx; this.y += dy; return this.settle(); }
  /** `ratio` times bigger, what is under (cx, cy) staying there, moved by (dx, dy). */
  pinch(cx, cy, ratio, dx = 0, dy = 0) {
    const zoom = between(1, this.zoom * ratio, this.most), by = zoom / this.zoom;
    this.x = cx - (cx - this.x) * by + dx;
    this.y = cy - (cy - this.y) * by + dy;
    this.zoom = zoom;
    return this.settle();
  }
  /** Moves the picture so the point `p` of the display is well inside the stage. */
  follow(p, margin = 0.2) {
    const at = this.place(p), mx = this.w * margin, my = this.h * margin;
    this.x += at.x < mx ? mx - at.x : at.x > this.w - mx ? this.w - mx - at.x : 0;
    this.y += at.y < my ? my - at.y : at.y > this.h - my ? this.h - my - at.y : 0;
    return this.settle();
  }
}

// ── the hands: events in small numbered calls ───────────────────────────────────────────────────────────────────────
const EVENTS_MOST = 200, TEXT_MOST = 2000;
const same = (a, b) => (a.mods || []).join() === (b.mods || []).join();

/** Sends what the hand does without waiting for each answer: at most `most` calls on the way, `gap` ms between two,
 *  and meanwhile the moves join into the last one, the scrolls add up and the letters go together. */
export class Hands {
  constructor({ call, on = () => {}, now = clock, wait = later, most = 3, gap = 24 }) {
    Object.assign(this, { call, on, now, wait, most, gap, queue: [], flying: 0, number: 0, sent: -1e9, due: null, lost: 0 });
  }
  /** `events` together: they go in the same call (a click is a press and a lift that never part). */
  add(...events) {
    for (const event of events) {
      const last = this.queue[this.queue.length - 1], alike = last && last.do === event.do && same(last, event);
      if (alike && event.do === "move") this.queue[this.queue.length - 1] = event;
      else if (alike && event.do === "scroll") this.queue[this.queue.length - 1] = { ...event, dx: last.dx + event.dx, dy: last.dy + event.dy };
      else if (alike && event.do === "text" && last.text.length + event.text.length <= TEXT_MOST) last.text += event.text;
      else this.queue.push({ ...event });
    }
    this.go();
  }
  drop() { this.queue.length = 0; if (this.due) { this.due(); this.due = null; } }
  go() {
    if (!this.queue.length || this.flying >= this.most || this.due) return;
    const rest = this.gap - (this.now() - this.sent);
    if (rest > 0) { this.due = this.wait(() => { this.due = null; this.go(); }, rest); return; }
    const events = this.queue.splice(0, EVENTS_MOST);
    this.flying += 1;
    this.sent = this.now();
    this.call(this.number += 1, events).then(
      (answer) => { this.lost = 0; if (answer && answer.ok === false) this.on(answer.why || "failed", events); },
      (error) => { this.lost += 1; this.on("error", events, error); },
    ).finally(() => { this.flying -= 1; this.go(); });
  }
}

/** The same hands for a Computer Screen that takes one whole action at a time: `send(action)` answers when done. */
export class WholeActions {
  constructor(send) { this.send = send; this.last = Promise.resolve(); this.at = { x: 0.5, y: 0.5 }; this.from = null; this.rest = 0; }
  call(_number, events) {
    const actions = events.flatMap((event) => this.actions(event));
    const done = this.last.then(async () => { for (const action of actions) await this.send(action); return { ok: true }; });
    this.last = done.catch(() => {});
    return done;
  }
  actions(event) {
    if ("x" in event) this.at = { x: event.x, y: event.y };
    const at = this.at;
    switch (event.do) {
      case "down": this.from = { ...at, button: event.button || "left", clicks: event.clicks || 1 }; return [];
      case "up": {
        const from = this.from;
        this.from = null;
        if (!from) return [];
        if (Math.hypot(at.x - from.x, at.y - from.y) > 0.006) return [{ accion: "drag", x: from.x, y: from.y, x2: at.x, y2: at.y }];
        return [{ accion: from.button === "right" ? "rclick" : from.clicks > 1 ? "dclick" : "click", x: from.x, y: from.y }];
      }
      case "scroll": {
        this.rest += event.dy;
        const dy = between(-50, Math.trunc(this.rest / 24), 50);
        this.rest -= dy * 24;
        return dy ? [{ accion: "scroll", dy, ...at }] : [];
      }
      case "key": return event.mods && event.mods.length ? [{ accion: "hotkey", keys: [...event.mods, event.key].join("+") }] : [{ accion: "key", key: event.key }];
      case "text": return [{ accion: "type", text: event.text }];
      default: return [];
    }
  }
}

// ── the fingers ─────────────────────────────────────────────────────────────────────────────────────────────────────
const SLOP = 5, TWICE_MS = 320, TWICE_PX = 44, HOLD_MS = 420, HOLD_AGAIN_MS = 160, TAP_MS = 280, PINCH_PX = 18, SCROLL_PX = 7;

/** What the fingers mean, told as it happens to `on(what, …)`:
 *  `slide(dx, dy, ms)` one finger moving (the pointer, with a trackpad's gestures) · `glide(dx, dy)` one finger moving
 *  the picture (touch and look) · `point(x, y)` the pointer goes there (touch) · `click(button, clicks)` ·
 *  `down(button)`/`up(button)` · `scroll(dx, dy)` · `pinch(cx, cy, ratio, dx, dy)` · `pan(dx, dy)` · `keys()` · `buzz()`.
 *
 *  `mode` trackpad: one finger moves the pointer from where it is; a tap clicks; a tap and then a finger that stays
 *  or moves drags; a long press is the other button, or a drag if it moves. `touch`: the same, where the finger is;
 *  one finger moves the picture. `look`: the picture moves and grows, and nothing reaches the computer. In all, two
 *  fingers scroll (and go on a little when let go) or pinch, a tap of two is the other button, three move the picture
 *  and a tap of three is the keyboard. */
export class Touches {
  constructor({ on, mode = "trackpad", now = clock, wait = later }) {
    Object.assign(this, { on, mode, now, wait, fingers: new Map(), phase: "", tapped: null, stopHold: null, stopGlide: null });
  }
  middle() {
    const all = [...this.fingers.values()];
    const x = all.reduce((sum, f) => sum + f.x, 0) / all.length, y = all.reduce((sum, f) => sum + f.y, 0) / all.length;
    const far = all.length > 1 ? Math.hypot(all[0].x - all[1].x, all[0].y - all[1].y) : 0;
    return { x, y, far };
  }
  down(id, x, y) {
    const t = this.now();
    this.still();
    this.fingers.set(id, { x, y, x0: x, y0: y, t });
    if (this.fingers.size === 1) {
      Object.assign(this, { phase: "wait", began: t, most: 1, first: { x, y } });
      const last = this.tapped;
      this.again = !!last && t - last.t < TWICE_MS && Math.hypot(x - last.x, y - last.y) < TWICE_PX;
      if (this.mode !== "look") this.stopHold = this.wait(() => this.held(), this.again ? HOLD_AGAIN_MS : HOLD_MS);
      return;
    }
    this.most = Math.max(this.most, this.fingers.size);
    if (this.phase === "drag") return;
    this.noHold();
    this.phase = this.fingers.size === 2 ? "two" : "three";
    this.from = this.last = this.middle();
  }
  held() {
    this.stopHold = null;
    if (this.phase !== "wait") return;
    if (this.again) { this.press(); return; }
    this.phase = "held";
    if (this.mode === "touch") this.on("point", this.first.x, this.first.y);
    this.on("buzz");
  }
  press() {
    if (this.mode === "touch") this.on("point", this.first.x, this.first.y);
    this.phase = "drag";
    this.on("down", "left");
  }
  move(id, x, y) {
    const f = this.fingers.get(id);
    if (!f) return;
    const t = this.now(), dx = x - f.x, dy = y - f.y, far = Math.hypot(x - f.x0, y - f.y0), ms = Math.max(1, t - f.t);
    Object.assign(f, { x, y, t });
    if (this.phase === "wait" && far > SLOP) {
      this.noHold();
      if (this.again && this.mode !== "look") this.press(); else this.phase = "slide";
    } else if (this.phase === "held" && far > SLOP) this.press();
    if (this.phase === "slide") {
      if (this.mode === "trackpad") this.on("slide", dx, dy, ms); else this.on("glide", dx, dy, ms);
    } else if (this.phase === "drag") {
      if (this.mode === "touch") this.on("point", x, y); else this.on("slide", dx, dy, ms);
    } else if (this.phase && this.fingers.size > 1) this.several(t);
  }
  several(t) {
    const now = this.middle();
    if (this.phase === "two") {
      const apart = Math.abs(now.far - this.from.far), along = Math.hypot(now.x - this.from.x, now.y - this.from.y);
      if (apart > PINCH_PX && apart > along) this.phase = "pinch";
      else if (along > SCROLL_PX && along >= apart * 0.7) { this.phase = this.mode === "look" ? "pinch" : "scroll"; this.trail = []; }
      else return;
      this.last = now;
      return;
    }
    if (this.phase === "three" && Math.hypot(now.x - this.from.x, now.y - this.from.y) > SCROLL_PX) { this.phase = "pan"; this.last = now; return; }
    const dx = now.x - this.last.x, dy = now.y - this.last.y;
    if (this.phase === "scroll") {
      this.on("scroll", dx, dy);
      this.trail.push({ t, dx, dy });
      this.trail = this.trail.filter((s) => t - s.t < 90);
    } else if (this.phase === "pinch") this.on("pinch", now.x, now.y, this.last.far > 0 ? now.far / this.last.far : 1, dx, dy);
    else if (this.phase === "pan") this.on("pan", dx, dy);
    this.last = now;
  }
  up(id) {
    if (!this.fingers.delete(id)) return;
    const t = this.now(), quick = t - this.began < TAP_MS;
    if (this.phase === "scroll") { this.phase = "over"; this.glide(t); }
    else if (this.phase === "pinch" || this.phase === "pan") this.phase = "over";
    if (this.fingers.size) return;
    this.noHold();
    const { phase, first } = this;
    this.phase = "";
    this.tapped = null;
    if (phase === "drag") { this.on("up", "left"); return; }
    if (phase === "three" && quick) { this.on("keys"); return; }
    if (this.mode === "look") return;
    if (phase === "wait") {
      if (this.mode === "touch") this.on("point", first.x, first.y);
      this.on("click", "left", this.again ? 2 : 1);
      if (!this.again) this.tapped = { t, ...first };
    } else if (phase === "held") this.on("click", "right", 1);
    else if (phase === "two" && quick) {
      if (this.mode === "touch") this.on("point", this.from.x, this.from.y);
      this.on("click", "right", 1);
    }
  }
  /** The system took the fingers (a call, a gesture of its own): what was held comes up, and nothing is clicked. */
  cancel() {
    this.still(); this.noHold();
    if (this.phase === "drag") this.on("up", "left");
    this.fingers.clear(); this.phase = ""; this.tapped = null;
  }
  noHold() { if (this.stopHold) { this.stopHold(); this.stopHold = null; } }
  still() { if (this.stopGlide) { this.stopGlide(); this.stopGlide = null; } }
  glide(t) {
    const trail = (this.trail || []).filter((s) => t - s.t < 90);
    if (trail.length < 2) return;
    const over = Math.max(16, t - trail[0].t);
    let vx = trail.reduce((sum, s) => sum + s.dx, 0) / over, vy = trail.reduce((sum, s) => sum + s.dy, 0) / over, was = t;
    if (Math.hypot(vx, vy) < 0.25) return;
    const step = () => {
      const at = this.now(), ms = between(1, at - was, 64);
      was = at;
      this.on("scroll", vx * ms, vy * ms);
      const slower = Math.exp(-ms / 325);
      vx *= slower; vy *= slower;
      this.stopGlide = Math.hypot(vx, vy) > 0.03 ? this.wait(step, 16) : null;
    };
    this.stopGlide = this.wait(step, 16);
  }
}

/** Which click of a run a mouse's press is: 1, 2 or 3. */
export class Clicks {
  constructor(now = clock) { this.now = now; this.last = null; }
  press(button, x, y) {
    const t = this.now(), l = this.last;
    const n = l && l.button === button && t - l.t < 500 && Math.hypot(x - l.x, y - l.y) < 5 ? (l.n % 3) + 1 : 1;
    this.last = { t, x, y, button, n };
    return n;
  }
}

// ── the keys ────────────────────────────────────────────────────────────────────────────────────────────────────────
const NAMED = { Enter: "return", Tab: "tab", Backspace: "delete", Delete: "forwarddelete", Escape: "esc", ArrowLeft: "left", ArrowRight: "right",
  ArrowUp: "up", ArrowDown: "down", PageUp: "pageup", PageDown: "pagedown", Home: "home", End: "end", Insert: "insert",
  ...Object.fromEntries(Array.from({ length: 12 }, (_, i) => [`F${i + 1}`, `f${i + 1}`])) };
const PLACED = { Space: "space", Comma: ",", Period: ".", Slash: "/", Semicolon: ";", Quote: "'", BracketLeft: "[", BracketRight: "]",
  Backslash: "\\", Minus: "-", Equal: "=", Backquote: "`" };

/** The keys held with an event, by the computer's names. On a keyboard that is not Apple's Ctrl is ⌘ (what copies
 *  there copies here), and the Windows key is ⌃. */
export function heldWith(e, apple) {
  const cmd = apple ? e.metaKey : e.ctrlKey, ctrl = apple ? e.ctrlKey : e.metaKey;
  return [cmd && "cmd", e.shiftKey && "shift", ctrl && "ctrl", e.altKey && "alt"].filter(Boolean);
}
/** The key event of a keydown: a named key, or a key held with ⌘ or ⌃; null for a letter (the field takes it, with its
 *  accents) and for a key held alone. */
export function keyOf(e, apple) {
  const mods = heldWith(e, apple);
  const named = NAMED[e.key];
  if (named) return { do: "key", key: named, ...(mods.length ? { mods } : {}) };
  if (!mods.includes("cmd") && !mods.includes("ctrl")) return null;
  const code = String(e.code || "");
  const key = /^Key[A-Z]$/.test(code) ? code.slice(3).toLowerCase() : /^Digit\d$/.test(code) ? code.slice(5)
    : PLACED[code] || (typeof e.key === "string" && e.key.length === 1 ? e.key.toLowerCase() : null);
  return key ? { do: "key", key, mods } : null;
}

const letters = typeof Intl !== "undefined" && Intl.Segmenter ? new Intl.Segmenter() : null;
const graphemes = (text) => (letters ? Array.from(letters.segment(text), (s) => s.segment) : Array.from(text));
/** What turns `was` into `now` for someone typing at the end: how many letters go, and what is written then. It covers
 *  a phone's corrections, its swipes, its dictation and a composed character alike. */
export function typedDiff(was, now) {
  const a = graphemes(was), b = graphemes(now);
  let same_ = 0;
  while (same_ < a.length && same_ < b.length && a[same_] === b[same_]) same_ += 1;
  return { gone: a.length - same_, text: b.slice(same_).join("") };
}
const FILL = "_".repeat(40); // always in the field, so a phone has something to delete

// ── the page ────────────────────────────────────────────────────────────────────────────────────────────────────────
const ARROW = "data:image/svg+xml," + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="28" height="40" viewBox="0 0 28 40"><path d="M5 4v23.5l5.6-5.2 3.6 8.6 4.3-1.8-3.6-8.4h7.6z" fill="#000" stroke="#fff" stroke-width="2" stroke-linejoin="round"/></svg>');
const DEFAULT_SHAPE = { id: "", src: ARROW, w: 28, h: 40, hx: 5, hy: 4 };
const CURSOR_LEAST = 0.8; // of its own size: seen on a phone however small the picture is
const MINE_MS = 450; // after the hand moved the pointer, where the computer says it is waits this long
const RETRY_MS = [500, 1000, 2000, 4000];
const SLOW_MS = 10000;
const SAVED = "ech0-remote";
const CSS = `
.r-root { position: relative; flex: 0 1 auto; width: 100%; aspect-ratio: var(--r-shape, 16 / 9); min-height: 0; overflow: hidden; color: var(--text); border-radius: var(--radius-row-lg, 16px);
  user-select: none; -webkit-user-select: none; -webkit-touch-callout: none; -webkit-tap-highlight-color: transparent; }
.r-root.r-full { position: fixed; left: 0; top: 0; width: 100%; height: 100%; z-index: 80; aspect-ratio: auto; background: #000; border-radius: 0; overscroll-behavior: none; touch-action: none; }
.r-stage { position: absolute; left: 0; right: 0; top: 0; bottom: 0; overflow: hidden; }
.r-full .r-stage { touch-action: none; }
.r-pic { position: absolute; left: 0; top: 0; transform-origin: 0 0; pointer-events: none; will-change: transform; }
.r-cursor { position: absolute; left: 0; top: 0; pointer-events: none; will-change: transform; display: none; transform-origin: 0 0; }
.r-status { position: absolute; inset: 0; display: grid; place-items: center; padding: 24px; text-align: center; pointer-events: none; }
.r-status > * { pointer-events: auto; }
.r-ui { display: none; }
.r-full .r-ui { display: flex; }
.r-top { position: absolute; left: 0; right: 0; top: max(6px, env(safe-area-inset-top)); flex-direction: column; align-items: center; gap: 8px; pointer-events: none; }
.r-top > * { pointer-events: auto; }
.r-pill { all: unset; pointer-events: auto; box-sizing: border-box; display: grid; place-items: center; width: 64px; height: 28px; cursor: pointer; border-radius: 999px; background: rgba(14, 15, 16, .62);
  border: 1px solid rgba(244, 243, 241, .22); color: #f4f3f1; letter-spacing: 2px; font-size: 13px; line-height: 1; }
.r-pill:focus-visible { outline: 2px solid currentColor; outline-offset: 2px; }
.r-bar, .r-side, .r-keys, .r-note { background: rgba(20, 21, 22, .86); border: 1px solid rgba(244, 243, 241, .16); -webkit-backdrop-filter: blur(18px); backdrop-filter: blur(18px); }
.r-bar { display: flex; align-items: center; gap: 2px; padding: 4px; border-radius: 999px; }
.r-bar[hidden], .r-keys[hidden], .r-side[hidden], .r-note[hidden], .r-stats[hidden] { display: none; }
.r-side { position: absolute; right: max(12px, env(safe-area-inset-right)); bottom: max(14px, env(safe-area-inset-bottom)); border-radius: 999px; padding: 4px; gap: 2px; }
.r-keys { position: absolute; left: 0; right: 0; bottom: 0; flex-direction: column; border-width: 1px 0 0; padding: 4px 0 max(4px, env(safe-area-inset-bottom)); }
.r-typing .r-keys { padding-bottom: 4px; }
.r-row { display: flex; gap: 4px; overflow-x: auto; padding: 2px 8px; scrollbar-width: none; touch-action: pan-x; }
.r-row::-webkit-scrollbar { display: none; }
.r-key { all: unset; box-sizing: border-box; flex: none; min-width: 44px; height: 40px; padding: 0 12px; display: inline-grid; place-items: center; border-radius: 10px; cursor: pointer;
  background: rgba(244, 243, 241, .08); color: #f4f3f1; font-size: 14px; white-space: nowrap; }
.r-key:active { background: rgba(244, 243, 241, .24); }
.r-key:focus-visible { outline: 2px solid currentColor; outline-offset: -2px; }
.r-key[aria-pressed="true"] { background: #f4f3f1; color: #131312; }
.r-note { position: absolute; left: 50%; transform: translateX(-50%); top: calc(max(6px, env(safe-area-inset-top)) + 100px); width: max-content; max-width: min(420px, calc(100% - 32px)); box-sizing: border-box;
  padding: 10px 16px; border-radius: 18px; font-size: 14px; line-height: 1.5; text-align: center; white-space: pre-line; pointer-events: none; }
.r-stats { position: absolute; left: max(10px, env(safe-area-inset-left)); bottom: 10px; padding: 6px 10px; border-radius: 10px; background: rgba(0, 0, 0, .62); color: #f4f3f1; font-size: 12px; line-height: 1.5;
  font-variant-numeric: tabular-nums; white-space: pre; pointer-events: none; }
.r-field { position: absolute; left: 8px; top: 40%; width: 1px; height: 24px; opacity: 0; border: 0; padding: 0; margin: 0; resize: none; font-size: 16px; }
.r-set { display: grid; gap: 24px; padding: 4px 0 12px; }
.r-help { display: grid; gap: 6px; color: var(--text-soft); font-size: 14px; line-height: 1.45; }
`;
const KEYBOARD = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="6" width="18" height="12" rx="2.5"/><path d="M7 10h.01M10.3 10h.01M13.7 10h.01M17 10h.01M7 14h.01M17 14h.01M10 14h4"/></svg>';

/** One connection to the video. `on`: hello(info), frame(picture, number), pointer(news), over(why). */
class Video {
  constructor(address, seen, on) {
    Object.assign(this, { address, seen, on, view: "", decoder: null, setup: null, waiting: true, drawn: 0, said: 0, saying: false, over: false,
      frames: [], took: 0, asking: false, held: [], broken: 0 });
    this.stopper = new AbortController();
  }
  async open() {
    let why = "lost";
    try {
      const answer = await fetch(this.address, { signal: this.stopper.signal, cache: "no-store", credentials: "same-origin" });
      if (!answer.ok || !answer.body) throw new Error(`the video answered ${answer.status}`);
      const messages = new Messages((kind, body) => { const said = this.take(kind, body); if (said) why = said; });
      for (const reader = answer.body.getReader(); ;) {
        const { done, value } = await reader.read();
        if (done) break;
        messages.push(value);
      }
    } catch (_) { /* the road was cut, or it was closed here */ }
    if (!this.over) { this.close(); this.on.over(why); }
  }
  take(kind, body) {
    if (this.over) return "";
    if (kind === KIND.HELLO) { const hello = words(body); this.view = hello.view; this.on.hello(hello); }
    else if (kind === KIND.CONFIG) { this.setup = words(body); this.configure(); }
    else if (kind === KIND.KEY || kind === KIND.DELTA) this.frame(kind === KIND.KEY, body);
    else if (kind === KIND.POINTER) this.on.pointer(words(body));
    else if (kind === KIND.ERROR) return words(body).why || "failed";
    return "";
  }
  configure() {
    if (this.decoder && this.decoder.state !== "closed") this.decoder.close();
    this.decoder = new VideoDecoder({ output: (picture) => this.draw(picture), error: () => this.broke() });
    const { codec, description } = this.setup;
    try { this.decoder.configure({ codec, ...(description ? { description: bytes(description) } : {}), optimizeForLatency: true }); } catch (_) { this.broke(); return; }
    this.waiting = true;
  }
  frame(key, body) {
    const number = new DataView(body.buffer, body.byteOffset, 8).getUint32(0);
    this.frames.push({ t: clock(), size: body.length });
    if (this.frames.length > 240) this.frames.shift();
    if (key) this.waiting = false;
    if (this.waiting || !this.decoder || this.decoder.state !== "configured") { this.again(); this.tell(number); return; }
    // The number goes as the frame's time, and comes back with its picture.
    try { this.decoder.decode(new EncodedVideoChunk({ type: key ? "key" : "delta", timestamp: number * 1000, data: body.subarray(8) })); } catch (_) { this.again(); }
  }
  draw(picture) {
    const number = Math.round(picture.timestamp / 1000);
    if (this.over) { picture.close(); return; }
    this.drawn = number;
    this.on.frame(picture, number);
    picture.close();
    this.tell(number);
  }
  /** The decoder stopped: once in a while it starts again; one that never gave a picture cannot read this video. */
  broke() {
    this.broken += 1;
    if (this.over || this.drawn || this.broken < 3) { this.again(); return; }
    this.close();
    this.on.over("unsupported");
  }
  /** The decoder lost the thread: a whole picture is asked for, and the ones that lean on another wait for it. */
  again() {
    this.waiting = true;
    if (this.over) return;
    if (this.decoder && this.decoder.state === "closed" && this.setup) this.configure();
    if (!this.asking) { this.asking = true; this.tell(this.said, true); }
  }
  /** What has been drawn, one word at a time: the next goes when the one before has arrived. */
  async tell(number, key = false) {
    this.said = Math.max(this.said, number);
    if (key) this.wantsKey = true;
    if (this.saying || this.over || !this.view) return;
    this.saying = true;
    try {
      while (!this.over && (this.said !== this.heard || this.wantsKey)) {
        const said = this.said, whole = this.wantsKey, began = clock();
        this.wantsKey = false;
        await fetch(`${this.seen}?view=${encodeURIComponent(this.view)}&n=${said}${whole ? "&key=1" : ""}`, { cache: "no-store", credentials: "same-origin" });
        this.heard = said;
        this.took = clock() - began;
        if (whole) this.asking = false;
        await new Promise((next) => later(next, Math.max(8, 32 - this.took)));
      }
    } catch (_) { this.asking = false; } finally { this.saying = false; }
  }
  stats() {
    const t = clock(), last = this.frames.filter((f) => t - f.t < 1000);
    return { fps: last.length, kbits: Math.round(last.reduce((sum, f) => sum + f.size, 0) * 8 / 1000), ping: Math.round(this.took) };
  }
  close() {
    if (this.over) return;
    this.over = true;
    this.stopper.abort();
    if (this.decoder && this.decoder.state !== "closed") this.decoder.close();
  }
}

/** Computer Screen in Artefactos' page. `env`: the shell's `el`, `say`, `state` and `locale`; `call(operation, args)` to
 *  nix.screen@1; `where` (live_view.get's answer); `setControl(on)` turns the control on or off, its answer
 *  remote_control.get's. What comes back: `root` for the page, `show`/`hide` (whether its page is on screen),
 *  `play`/`pause` (whether that page is visible), `enter`/`leave` the control, and `onchange` when it starts or ends. */
export function createScreen({ el, say, state, locale, call, where, setControl }) {
  const apple = /Mac|iPhone|iPad|iPod/.test(navigator.platform || navigator.userAgent || "");
  const saved = (() => { try { return JSON.parse(localStorage.getItem(SAVED) || "{}") || {}; } catch (_) { return {}; } })();
  const set = { mode: ["trackpad", "touch", "look"].includes(saved.mode) ? saved.mode : "trackpad", quality: ["auto", "sharp", "light"].includes(saved.quality) ? saved.quality : "auto",
    speed: typeof saved.speed === "number" ? between(0.5, saved.speed, 3) : 1.3, stats: saved.stats === true, helped: saved.helped === true,
    zoom: typeof saved.zoom === "number" ? between(1, saved.zoom, 12) : 1 };
  const keep = () => { try { localStorage.setItem(SAVED, JSON.stringify(set)); } catch (_) { /* nowhere to keep it */ } };

  const view = new View();
  const canvas = el("canvas", { class: "r-pic", width: "2", height: "2" });
  const picture = el("img", { class: "r-pic", alt: "", draggable: "false", style: "display:none" });
  const cursor = el("img", { class: "r-cursor", alt: "", draggable: "false", src: ARROW });
  const status = el("div", { class: "r-status" }, state("loading"));
  const stage = el("div", { class: "r-stage", role: "img", "aria-label": say("La pantalla de tu computadora, en vivo", "Your computer's screen, live") }, canvas, picture, cursor);
  const field = el("textarea", { class: "r-field", rows: "1", tabindex: "-1", autocomplete: "off", autocorrect: "off", autocapitalize: "off", spellcheck: "false",
    "aria-label": say("Lo que escribas va a tu computadora", "What you type goes to your computer") });
  const note = el("div", { class: "r-note", role: "status", hidden: true });
  const stats = el("div", { class: "r-stats", hidden: true });
  const root = el("div", { class: "r-root", "data-theme": "noche" }, el("style", {}, CSS), stage, status, field, stats, note);

  // ── the picture ──
  const pen = canvas.getContext && canvas.getContext("2d", { alpha: false });
  const canDecode = typeof VideoDecoder === "function" && typeof EncodedVideoChunk === "function";
  let wanted = false, playing = false, full = false, everLive = false, tries = 0, video = null, next = null, info = null, moving = !(where.video && canDecode), live = false;
  let stopRetry = null, stopSlow = null, stopRenew = null, display = 0, pics = 0;
  const lasts = typeof where.lasts === "number" && where.lasts > 0 ? where.lasts : 600;

  function shaped(w, h) { view.video(w, h); root.style.setProperty("--r-shape", `${view.vw} / ${view.vh}`); }
  function lay() {
    const wide = moving ? picture.naturalWidth || 2 : canvas.width, by = view.vw * view.scale / wide;
    (moving ? picture : canvas).style.transform = `translate(${view.x}px, ${view.y}px) scale(${by})`;
    layCursor();
  }
  function tell(kind) {
    live = kind === "live";
    everLive = everLive || live;
    if (kind === "live") status.replaceChildren();
    else if (kind === "loading") status.replaceChildren(state("loading"));
    else if (kind === "slow") status.replaceChildren(state("empty", say("La imagen aún no llega", "The picture hasn't arrived yet"),
      say("Si no aparece, revisa en los Ajustes de tu computadora que ECH0 pueda grabar la pantalla.", "If it doesn't show, check in your computer's Settings that ECH0 may record the screen.")));
    else if (kind === "permission") status.replaceChildren(state("error", say("Falta un permiso", "A permission is missing"),
      say("Permite que ECH0 grabe la pantalla, en los Ajustes de tu computadora.", "Allow ECH0 to record the screen, in your computer's Settings.")));
    else status.replaceChildren(el("gr-stack", { gap: "16", align: "center" },
      state("error", say("La imagen no llega", "The picture isn't coming through"), say("Puede que la conexión con tu computadora se haya cortado.", "The connection to your computer may have dropped.")),
      el("gr-button", { variant: "ghost", onclick: () => { tries = 0; tell("loading"); open(); } }, say("Intentar de nuevo", "Try again"))));
  }
  function address() {
    const width = full ? 0 : Math.min(1920, Math.ceil((stage.clientWidth || 800) * (window.devicePixelRatio || 1)));
    const asked = new URLSearchParams({ q: full ? set.quality : "light", ...(width ? { w: String(width) } : {}), ...(display ? { display: String(display) } : {}) });
    return `${where.video}${where.video.includes("?") ? "&" : "?"}${asked}`;
  }
  /** A new connection; the one on screen stays until the new one's first picture. */
  function open() {
    if (stopRetry) { stopRetry(); stopRetry = null; }
    if (!playing) return;
    if (!live) { if (stopSlow) stopSlow(); stopSlow = later(() => { if (playing && !live) tell("slow"); }, SLOW_MS); }
    if (moving) { openPictures(); return; }
    if (next) next.close();
    const made = next = new Video(address(), where.seen, {
      hello: (hello) => { made.info = hello; },
      frame: (frame, number) => {
        if (made === next) {
          if (video) video.close();
          [video, next, info, tries] = [made, null, made.info || info, 0];
          if (info && info.points) shaped(info.points[0], info.points[1]); else shaped(frame.displayWidth, frame.displayHeight);
          for (const news of made.held.splice(0)) heard(news);
          if (stopRenew) stopRenew();
          stopRenew = later(() => renew(), Math.max(20, lasts - 6) * 1000);
        }
        if (made !== video) return;
        if (canvas.width !== frame.displayWidth || canvas.height !== frame.displayHeight) { canvas.width = frame.displayWidth; canvas.height = frame.displayHeight; lay(); }
        pen.drawImage(frame, 0, 0);
        if (!live) { tell("live"); lay(); }
      },
      pointer: (news) => { if (made === video) heard(news); else made.held.push(news); }, // told again when its picture shows
      over: (why) => ended(made, why),
    });
    made.open();
  }
  function ended(one, why) {
    if (one !== video && one !== next) return;
    if (one === next) next = null; else video = null;
    if (!playing || video || next) return;
    if (why === "unsupported" || (tries > 2 && !everLive && why !== "permission")) { moving = true; tries = 0; canvas.style.display = "none"; picture.style.display = ""; open(); return; }
    if (why === "permission") { tell("permission"); stopRetry = later(open, 5000); return; }
    if (tries < RETRY_MS.length) { if (tries > 0) tell("loading"); stopRetry = later(open, RETRY_MS[tries++]); } else tell("failed");
  }
  function renew() { stopRenew = null; if (root.isConnected && root.getClientRects().length) open(); else pause(); }
  /** The stream of pictures, for a browser or a computer without the video. */
  function openPictures() {
    const src = `${where.stream}${where.stream.includes("?") ? "&" : "?"}v=${Date.now().toString(36)}${pics += 1}`;
    canvas.style.display = "none"; picture.style.display = "";
    picture.setAttribute("src", src);
    if (stopRenew) stopRenew();
    stopRenew = later(() => renew(), Math.max(20, lasts - 20) * 1000);
  }
  picture.addEventListener("load", () => {
    if (!playing || !moving || picture.naturalWidth < 2) return;
    tries = 0;
    const main = (where.displays || []).find((d) => d.main);
    shaped(main ? main.width : picture.naturalWidth, main ? main.height : picture.naturalHeight);
    tell("live"); lay();
  });
  picture.addEventListener("error", () => {
    if (!playing || !moving) return;
    if (tries < RETRY_MS.length) { tell("loading"); stopRetry = later(open, RETRY_MS[tries++]); } else tell("failed");
  });
  let waits = 0;
  function play() {
    if (!wanted || playing || document.visibilityState === "hidden") return;
    if (!root.isConnected) { if (waits++ < 120) requestAnimationFrame(play); return; } // drawn a moment before the shell puts it on the page
    waits = 0; playing = true; tries = 0;
    measure(); open();
  }
  function pause() {
    for (const stop of [stopRetry, stopSlow, stopRenew]) if (stop) stop();
    stopRetry = stopSlow = stopRenew = null;
    if (!playing) return;
    playing = false;
    for (const one of [video, next]) if (one) one.close();
    video = next = null;
    if (moving) picture.setAttribute("src", "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"); // ends the stream's connection, in Safari too
    touches.cancel();
    tell("loading");
  }

  // ── the pointer: here at once, and where the computer says it is when it is not the hand that moves it ──
  let point = { x: 0.5, y: 0.5 }, mine = -1e9, shape = DEFAULT_SHAPE, mouse = false;
  const shapes = new Map();
  function layCursor() {
    const at = view.place(point), by = Math.max(view.scale, CURSOR_LEAST);
    cursor.style.transform = `translate(${at.x - shape.hx * by}px, ${at.y - shape.hy * by}px) scale(${by})`;
    // With a mouse on the picture the browser draws the pointer, unless someone else is moving it over there.
    const away = !mouse || clock() - mine > 1500 && Math.hypot(at.x - over.x, at.y - over.y) > 12;
    cursor.style.display = live && (!moving || full) && away ? "block" : "none"; // still pictures bring their own mark
  }
  const over = { x: 0, y: 0 };
  function wear(now) {
    shape = now;
    cursor.setAttribute("src", now.src);
    cursor.style.width = `${now.w}px`; cursor.style.height = `${now.h}px`;
    const css = now.w <= 64 && now.h <= 64 ? `url("${now.src}") ${Math.round(now.hx)} ${Math.round(now.hy)}, default` : "default";
    stage.style.cursor = full && set.mode !== "look" ? css : "";
  }
  function heard(news) {
    if (news.shape) {
      const s = news.shape;
      if (s.png) smaller(s).then((src) => { shapes.set(s.id, { id: s.id, src, w: s.w, h: s.h, hx: s.hx, hy: s.hy }); if (last === s.id) wear(shapes.get(s.id)); layCursor(); });
      last = s.id;
      if (shapes.has(s.id)) wear(shapes.get(s.id));
    }
    if (typeof news.x === "number" && clock() - mine > MINE_MS) {
      point = { x: news.x, y: news.y };
      if (full && !mouse && view.zoom > 1) { view.follow(point); lay(); return; }
    }
    layCursor();
  }
  let last = "";
  /** The shape's picture at its own size in points, for the browser's own pointer (it draws a picture's pixels 1:1). */
  function smaller(s) {
    const src = `data:image/png;base64,${s.png}`;
    return new Promise((done) => {
      const img = new Image();
      img.onload = () => {
        if (img.naturalWidth <= s.w) { done(src); return; }
        const c = document.createElement("canvas");
        c.width = Math.round(s.w); c.height = Math.round(s.h);
        c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
        done(c.toDataURL());
      };
      img.onerror = () => done(src);
      img.src = src;
    });
  }

  // ── the hands ──
  const me = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
  const whole = where.hands === "live" ? null : new WholeActions((action) => call("remote_control.input", action));
  let on = false, turning = null, lastSaid = "", saidAt = -1e9;
  const hands = new Hands({
    call: (n, events) => (whole ? whole.call(n, events) : call("remote_control.live", { view: me, n, events, ...(display ? { display } : {}) })),
    on: (why, events, error) => refused(why, events, error),
  });
  const act = (...events) => { if (full && set.mode !== "look") hands.add(...events); };
  async function refused(why, events, error) {
    if (!full) return;
    if (why === "off" || (error && /apagado|turned off/.test(error.message || ""))) {
      // It turns itself off when nobody uses it for a while: the person is using it, so it is on again.
      if (!turning) turning = turnOn().finally(() => { turning = null; });
      // What was asked is done now, but never half a press: its lift may already have gone by.
      const ups = events.filter((event) => event.do === "up").length, whole_ = events.filter((event) => event.do === "down").length === ups;
      const again = events.filter((event) => event.do !== "move" && (whole_ || (event.do !== "down" && event.do !== "up")));
      if (await turning && again.length) hands.add(...again);
      return;
    }
    if (error && hands.lost > 1) hands.drop();
    if (error && events.some((event) => event.do === "down" || event.do === "up")) hands.add({ do: "release" }); // no button stays held
    say_(whyNot(why, error));
  }
  function whyNot(why, error) {
    const said = String((error && error.message) || "");
    if (why === "prompt") return say("Tu computadora pide una contraseña o tu huella: eso se contesta en ella misma.", "Your computer is asking for a password or your fingerprint: answer that on the computer itself.");
    if (why === "permission" || /Accessibility/.test(said)) return say("Falta el permiso de Accesibilidad para ECH0 en los Ajustes de tu computadora.", "ECH0 is missing the Accessibility permission in your computer's Settings.");
    if (why === "display") return say("Esa pantalla ya no está conectada.", "That display is no longer connected.");
    if (/screen tool was moving/.test(said)) return say("Tu IA está usando el ratón ahora. Espera un momento.", "Your AI is using the mouse now. Wait a moment.");
    if (/ECH0's own window/.test(said)) return say("Eso cae en la ventana de ECH0: ahí solo haces clic o escribes tú, en la computadora misma.", "That lands on ECH0's own window: only you click or type there, on the computer itself.");
    if (why === "unavailable" || (error && error.status === 503)) return say("El control de tu computadora no está listo ahora. Vuelve a intentarlo en un momento.", "Your computer's control isn't ready now. Try again in a moment.");
    if (error && !error.status) return say("Se cortó la conexión con tu computadora. Reintentando…", "The connection to your computer dropped. Trying again…");
    return say("Eso no se pudo hacer en tu computadora.", "That couldn't be done on your computer.");
  }
  let stopNote = null;
  function say_(text, ms = 3500) {
    if (text === lastSaid && clock() - saidAt < ms) return;
    [lastSaid, saidAt] = [text, clock()];
    note.textContent = text;
    note.hidden = false;
    if (stopNote) stopNote();
    stopNote = later(() => { note.hidden = true; }, ms);
  }
  async function turnOn() {
    try { const now = await setControl(true); on = !!(now && now.on); } catch (e) { on = false; if (full) say_(whyNot("", e)); }
    return on;
  }

  function moveTo(p, extra) {
    point = p; mine = clock();
    act({ do: "move", x: p.x, y: p.y, ...extra });
  }
  const held = () => { const mods = [...sticky]; return mods.length ? { mods } : {}; };
  const at = (e) => { const r = stage.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };
  function click(button, clicks) {
    const how = { button, clicks, x: point.x, y: point.y, ...held() };
    act({ do: "down", ...how }, { do: "up", ...how });
    mine = clock();
    loosen();
    ripple();
  }
  function ripple() {
    const p = view.place(point);
    const dot = el("span", { style: `position:absolute;left:${Math.round(p.x) - 14}px;top:${Math.round(p.y) - 14}px;width:28px;height:28px;box-sizing:border-box;border-radius:50%;border:2px solid #fff;box-shadow:0 0 0 1px rgba(0,0,0,.45);pointer-events:none;transition:opacity .35s ease,transform .35s ease` });
    stage.append(dot);
    requestAnimationFrame(() => { dot.style.opacity = "0"; dot.style.transform = "scale(1.5)"; });
    later(() => dot.remove(), 400);
  }
  const touches = new Touches({ mode: set.mode, on: (what, a, b, c, d, e) => {
    if (what === "slide") {
      // Slow is exact and quick goes far, as on a trackpad; on screen the pointer moves the same whatever the zoom.
      const gain = set.speed * between(0.8, 0.8 + Math.hypot(a, b) / c * 0.9, 3), wide = view.vw * view.scale, high = view.vh * view.scale;
      moveTo({ x: share(point.x + a * gain / wide), y: share(point.y + b * gain / high) });
      view.follow(point); lay();
    } else if (what === "point") { moveTo(view.at(a, b, true)); layCursor(); }
    else if (what === "click") click(a, b);
    else if (what === "down") { act({ do: "down", button: a, x: point.x, y: point.y, ...held() }); mine = clock(); }
    else if (what === "up") { act({ do: "up", button: a, x: point.x, y: point.y, ...held() }); mine = clock(); loosen(); }
    else if (what === "scroll") act({ do: "scroll", dx: a * 1.6, dy: b * 1.6, x: point.x, y: point.y, ...held() });
    else if (what === "glide") {
      // One finger on the picture itself: it moves when it is bigger than the glass, else what is under it scrolls.
      if (view.zoom > 1.001 || set.mode === "look") { view.pan(a, b); lay(); } else act({ do: "scroll", dx: a * 1.6, dy: b * 1.6 });
    } else if (what === "pinch") {
      // With the fingers as a trackpad the picture grows around the pointer, which so never leaves the glass.
      const p = full && set.mode === "trackpad" ? view.place(point) : null, seen = p && p.x >= 0 && p.y >= 0 && p.x <= view.w && p.y <= view.h;
      view.pinch(seen ? p.x : a, seen ? p.y : b, c, d, e); lay();
    }
    else if (what === "pan") { view.pan(a, b); lay(); }
    else if (what === "keys") typing(!typed);
    else if (what === "buzz" && navigator.vibrate) navigator.vibrate(12);
  } });

  const clicks = new Clicks(), pressed = new Map();
  const BUTTON = ["left", "middle", "right"];
  const fine = (e) => e.pointerType === "mouse" || e.pointerType === "pen";
  stage.addEventListener("pointerdown", (e) => {
    if (!full || !e.isTrusted) return;
    e.preventDefault();
    try { stage.setPointerCapture(e.pointerId); } catch (_) { /* a pointer that already went */ }
    const p = at(e);
    menu(false);
    if (!fine(e)) { mouse = false; touches.down(e.pointerId, p.x, p.y); return; }
    mouse = true;
    focusField();
    const button = BUTTON[e.button];
    if (!button || set.mode === "look") return;
    // ⌃-click is the other button on a Mac's own mouse.
    const other = apple && button === "left" && e.ctrlKey;
    const mods = [...new Set([...heldWith(e, apple).filter((m) => !(other && m === "ctrl")), ...sticky])];
    const how = { button: other ? "right" : button, clicks: clicks.press(e.button, p.x, p.y), ...(mods.length ? { mods } : {}) };
    Object.assign(over, p);
    point = view.at(p.x, p.y, true); mine = clock();
    pressed.set(e.button, how);
    act({ do: "down", x: point.x, y: point.y, ...how });
  });
  stage.addEventListener("pointermove", (e) => {
    if (!full || !e.isTrusted) return;
    const p = at(e);
    if (!fine(e)) { touches.move(e.pointerId, p.x, p.y); return; }
    mouse = true;
    // A second button pressed or let go while another is down comes as a move.
    if (e.button >= 0 && pressed.size && !(e.buttons & [1, 4, 2][e.button])) lift(e, p);
    Object.assign(over, p);
    const spot = view.at(p.x, p.y, pressed.size > 0);
    if (!spot) return;
    moveTo(spot);
    if (view.zoom > 1.001) { view.follow(point, 0.06); lay(); } else layCursor();
  });
  function lift(e, p) {
    const how = pressed.get(e.button);
    if (!how) return;
    pressed.delete(e.button);
    point = view.at(p.x, p.y, true); mine = clock();
    act({ do: "up", x: point.x, y: point.y, ...how });
    loosen();
  }
  stage.addEventListener("pointerup", (e) => {
    if (!full || !e.isTrusted) return;
    if (fine(e)) lift(e, at(e)); else touches.up(e.pointerId);
  });
  stage.addEventListener("pointercancel", (e) => {
    if (!full) return;
    if (!fine(e)) { touches.cancel(); return; }
    pressed.clear();
    act({ do: "release" });
  });
  stage.addEventListener("pointerleave", (e) => { if (full && fine(e) && !pressed.size) { mouse = false; layCursor(); } });
  stage.addEventListener("wheel", (e) => {
    if (!full || !e.isTrusted) return;
    e.preventDefault();
    const p = at(e), unit = e.deltaMode === 1 ? 24 : e.deltaMode === 2 ? view.h : 1;
    if (e.ctrlKey) { view.pinch(p.x, p.y, Math.exp(-e.deltaY * unit / 200)); lay(); return; } // a trackpad's pinch
    const mods = heldWith(e, apple).filter((m) => m !== "shift"); // the browser already turned that sideways
    act({ do: "scroll", dx: -e.deltaX * unit, dy: -e.deltaY * unit, ...(view.at(p.x, p.y) || {}), ...(mods.length ? { mods } : {}) });
  }, { passive: false });
  // The browser's own answers to a finger or a mouse here: a page that pinches, a menu, the focus taken from the field.
  for (const kind of ["touchstart", "touchmove", "gesturestart", "contextmenu", "dragstart", "mousedown"]) {
    stage.addEventListener(kind, (e) => { if (full && e.cancelable) e.preventDefault(); }, { passive: false });
  }

  // ── the keys ──
  const sticky = new Set(), stickyKeys = new Map();
  let typed = false, was = FILL, composing = false;
  function focusField() { try { field.focus({ preventScroll: true }); } catch (_) { /* nothing to focus in */ } }
  function refill() { field.value = was = FILL; try { field.setSelectionRange(FILL.length, FILL.length); } catch (_) { /* not focused */ } }
  /** The keys pressed for the next one only (⌘, then c on the phone's keyboard) come up again. */
  function loosen() { sticky.clear(); for (const [, b] of stickyKeys) b.setAttribute("aria-pressed", "false"); }
  function press(key, mods = []) { const all = [...new Set([...sticky, ...mods])]; act({ do: "key", key, ...(all.length ? { mods: all } : {}) }); loosen(); }
  field.addEventListener("keydown", (e) => {
    if (!full || !e.isTrusted || e.isComposing || e.keyCode === 229) return;
    if (e.key === "Backspace" && !heldWith(e, apple).length && !sticky.size) return; // the field's own: `input` says what went
    const key = keyOf(e, apple);
    if (!key) return;
    e.preventDefault();
    e.stopPropagation();
    press(key.key, key.mods || []);
    refill();
  });
  field.addEventListener("input", (e) => {
    if (!full || !e.isTrusted) return;
    const { gone, text } = typedDiff(was, field.value);
    was = field.value;
    for (let i = 0; i < gone; i += 1) act({ do: "key", key: "delete" });
    const one = text.toLowerCase();
    if (sticky.size && text.length === 1 && (/^[a-z0-9]$/.test(one) || Object.values(PLACED).includes(one))) { press(one); refill(); return; }
    for (let i = 0; i < text.length; i += TEXT_MOST) act({ do: "text", text: text.slice(i, i + TEXT_MOST) });
    if (text) loosen();
    if (!composing && !e.isComposing && (!field.value.startsWith(FILL) || field.value.length > FILL.length + 160)) refill();
  });
  field.addEventListener("compositionstart", () => { composing = true; });
  field.addEventListener("compositionend", () => { composing = false; });
  field.addEventListener("blur", () => { if (typed && coarse()) typing(false); });
  const coarse = () => typeof matchMedia === "function" && matchMedia("(pointer: coarse)").matches;
  function typing(yes) {
    typed = yes;
    root.classList.toggle("r-typing", yes);
    keysPanel.hidden = !yes;
    side.hidden = yes || !coarse();
    if (yes) { refill(); focusField(); } else { loosen(); if (coarse()) field.blur(); }
    measure();
    view.follow(point); lay();
  }
  async function paste() {
    try {
      const text = await navigator.clipboard.readText();
      if (!text) { say_(say("No hay texto copiado aquí.", "There's no text copied here.")); return; }
      for (let i = 0; i < Math.min(text.length, 20000); i += TEXT_MOST) act({ do: "text", text: text.slice(i, i + TEXT_MOST) });
    } catch (_) { say_(say("Este navegador no deja leer lo copiado.", "This browser doesn't let ECH0 read what's copied.")); }
  }

  // ── the bar, the keys on screen and the settings ──
  const quiet = (node) => { node.addEventListener("mousedown", (e) => e.preventDefault()); return node; }; // the field keeps the phone's keyboard up
  const round = (icon, label, run) => el("gr-button", { variant: "text", shape: "circle", "aria-label": label, title: label, onclick: run },
    icon.startsWith("<") ? (() => { const s = el("span", { style: "display:grid" }); s.innerHTML = icon;  return s; })() : el("gr-icon", { name: icon, label }));
  const bar = el("div", { class: "r-bar", role: "toolbar", "aria-label": say("Control de tu computadora", "Control of your computer") });
  const pill = el("button", { class: "r-pill", type: "button", "aria-label": say("Opciones", "Options"), onclick: () => menu(bar.hidden) }, "•••");
  function menu(open_) { bar.hidden = !open_; pill.setAttribute("aria-expanded", String(open_)); }
  const canFill = typeof root.requestFullscreen === "function";
  const screenful = async () => {
    try {
      if (document.fullscreenElement) { await document.exitFullscreen(); return; }
      await root.requestFullscreen({ navigationUI: "hide" });
      if (navigator.keyboard && navigator.keyboard.lock) await navigator.keyboard.lock();
    } catch (_) { /* the browser would not */ }
  };
  const zoomed = () => { const to = view.zoom > 1.01 ? 1 : Math.max(1.6, view.cover); const p = view.place(point); view.pinch(p.x, p.y, to / view.zoom); view.follow(point, 0.35); lay(); };
  bar.append(round("close", say("Dejar de controlar", "Stop controlling"), () => leave()),
    round("search", say("Acercar o ver todo", "Zoom in or see it all"), zoomed),
    round(KEYBOARD, say("Teclado", "Keyboard"), () => typing(!typed)),
    ...(canFill && !coarse() ? [round("fit", say("Pantalla completa", "Full screen"), screenful)] : []),
    round("settings", say("Ajustes", "Settings"), () => settings()));
  const top = quiet(el("div", { class: "r-top r-ui" }, pill, bar));

  function keyButton(label, name, run, repeats) {
    const b = el("button", { class: "r-key", type: "button", "aria-label": name || label }, label);
    let stop = null;
    const over_ = () => { if (stop) { stop(); stop = null; } };
    b.addEventListener("click", (e) => { if (e.isTrusted && !b.done) run(b); b.done = false; });
    if (repeats) {
      const again = () => { b.done = true; run(b); stop = later(again, 70); };
      b.addEventListener("pointerdown", (e) => { if (!e.isTrusted) return; b.done = false; over_(); stop = later(again, 380); });
      for (const kind of ["pointerup", "pointercancel", "pointerleave"]) b.addEventListener(kind, over_);
    }
    return b;
  }
  const named = (label, name, key, mods, repeats) => keyButton(label, name, () => press(key, mods), repeats);
  const sticks = (label, name, mod) => {
    const b = keyButton(label, name, () => { if (sticky.has(mod)) sticky.delete(mod); else sticky.add(mod); b.setAttribute("aria-pressed", String(sticky.has(mod))); });
    b.setAttribute("aria-pressed", "false");
    stickyKeys.set(mod, b);
    return b;
  };
  const keysPanel = quiet(el("div", { class: "r-keys r-ui", hidden: true },
    el("div", { class: "r-row", role: "toolbar", "aria-label": say("Atajos", "Shortcuts") },
      named(say("Copiar", "Copy"), "", "c", ["cmd"]), keyButton(say("Pegar de aquí", "Paste from here"), "", paste), named(say("Pegar", "Paste"), "", "v", ["cmd"]),
      named(say("Deshacer", "Undo"), "", "z", ["cmd"]), named(say("Buscar", "Search"), "", "space", ["cmd"]), named(say("Ventanas", "Windows"), "", "up", ["ctrl"]),
      named("◀ " + say("Escritorio", "Desktop"), say("Escritorio anterior", "Previous desktop"), "left", ["ctrl"]), named(say("Escritorio", "Desktop") + " ▶", say("Escritorio siguiente", "Next desktop"), "right", ["ctrl"]),
      named(say("Cambiar de app", "Switch app"), "", "tab", ["cmd"]), named(say("Cerrar ventana", "Close window"), "", "w", ["cmd"])),
    el("div", { class: "r-row", role: "toolbar", "aria-label": say("Teclas", "Keys") },
      named("Esc", "", "esc"), named("Tab", "", "tab"), sticks("⇧", say("Mayúsculas", "Shift"), "shift"), sticks("⌃", "Control", "ctrl"), sticks("⌥", say("Opción", "Option"), "alt"), sticks("⌘", say("Comando", "Command"), "cmd"),
      named("←", say("Izquierda", "Left"), "left", [], true), named("↑", say("Arriba", "Up"), "up", [], true), named("↓", say("Abajo", "Down"), "down", [], true), named("→", say("Derecha", "Right"), "right", [], true),
      named("⌫", say("Borrar", "Delete"), "delete", [], true), named("⌦", say("Suprimir", "Forward delete"), "forwarddelete", [], true), named("⏎", say("Intro", "Return"), "return"),
      named(say("Inicio", "Home"), "", "home"), named(say("Fin", "End"), "", "end"), named(say("Re Pág", "PgUp"), "", "pageup", [], true), named(say("Av Pág", "PgDn"), "", "pagedown", [], true),
      ...Array.from({ length: 12 }, (_, i) => named(`F${i + 1}`, "", `f${i + 1}`)))));

  // Speaking instead of typing, where the browser has it; a phone's own keyboard has its microphone too.
  const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
  let speech = null;
  const micButton = Speech ? round("mic", say("Dictar", "Dictate"), () => dictate()) : null;
  function dictate() {
    if (speech) { speech.stop(); return; }
    try {
      speech = new Speech();
      speech.lang = locale();
      speech.continuous = true;
      speech.onresult = (e) => { for (let i = e.resultIndex; i < e.results.length; i += 1) if (e.results[i].isFinal) act({ do: "text", text: e.results[i][0].transcript.slice(0, TEXT_MOST) }); };
      speech.onerror = () => say_(say("No se pudo usar el micrófono aquí.", "The microphone couldn't be used here."));
      speech.onend = () => { speech = null; micButton.setAttribute("aria-pressed", "false"); micButton.setAttribute("variant", "text"); };
      speech.start();
      micButton.setAttribute("aria-pressed", "true");
      micButton.setAttribute("variant", "primary");
    } catch (_) { speech = null; }
  }
  const side = quiet(el("div", { class: "r-side r-ui", hidden: !coarse() }, micButton, round(KEYBOARD, say("Teclado", "Keyboard"), () => typing(true))));

  let drawer = null;
  const HELP = {
    trackpad: say(["Desliza un dedo: mueve la flecha.", "Toca: clic. Toca dos veces: doble clic.", "Toca y desliza enseguida: arrastra.", "Mantén presionado, o toca con dos dedos: clic derecho.", "Dos dedos: desplaza. Pellizca: acerca.", "Tres dedos: mueve la imagen. Tócala con tres: teclado."].join("\n"),
      ["Slide one finger: the arrow moves.", "Tap: click. Tap twice: double click.", "Tap and slide right away: drag.", "Press and hold, or tap with two fingers: right click.", "Two fingers: scroll. Pinch: zoom.", "Three fingers: move the picture. Tap with three: keyboard."].join("\n")),
    touch: say(["Toca: clic donde tocas.", "Mantén presionado y desliza: arrastra.", "Mantén presionado y suelta: clic derecho.", "Un dedo: mueve la imagen o desplaza. Pellizca: acerca."].join("\n"),
      ["Tap: click where you tap.", "Press, hold and slide: drag.", "Press, hold and let go: right click.", "One finger: move the picture or scroll. Pinch: zoom."].join("\n")),
    look: say("Mueve y acerca la imagen. Nada llega a tu computadora.", "Move and zoom the picture. Nothing reaches your computer."),
  };
  function settings() {
    menu(false);
    if (drawer) drawer.remove();
    const help = el("div", { class: "r-help" });
    const showHelp = () => help.replaceChildren(...HELP[set.mode].split("\n").map((line) => el("span", {}, line)));
    const choice = (label, value, options, run) => {
      const group = el("gr-radio-group", { label, value }, ...options.map(([v, words_]) => el("gr-radio", { value: v }, words_)));
      group.addEventListener("change", () => { run(String(group.value)); keep(); });
      return group;
    };
    const speed = el("gr-slider", { label: say("Velocidad de la flecha", "Arrow speed"), min: "0.5", max: "3", step: "0.1", value: String(set.speed) });
    speed.addEventListener("change", () => { set.speed = between(0.5, Number(speed.value) || 1.3, 3); keep(); });
    const numbers = el("gr-switch", { slot: "end", checked: set.stats, "aria-label": say("Ver los números de la conexión", "Show the connection's numbers") });
    numbers.addEventListener("change", () => { set.stats = !!numbers.checked; keep(); count(); });
    const displays = (info && info.displays) || where.displays || [];
    showHelp();
    // With a mouse there are no fingers to choose for: control, or only look.
    const touchable = coarse() || navigator.maxTouchPoints > 0;
    const hands_ = touchable ? [choice(say("Dedos", "Fingers"), set.mode, [["trackpad", say("Como un trackpad", "Like a trackpad")], ["touch", say("Toque directo", "Direct touch")], ["look", say("Solo ver", "View only")]],
      (v) => { set.mode = touches.mode = v; showHelp(); wear(shape); }), help, speed]
      : [choice(say("Ratón y teclado", "Mouse and keyboard"), set.mode === "look" ? "look" : "trackpad", [["trackpad", say("Controlan tu computadora", "Control your computer")], ["look", say("Solo ver", "View only")]],
        (v) => { set.mode = touches.mode = v; wear(shape); })];
    drawer = el("gr-drawer", { placement: coarse() ? "bottom" : "left", label: say("Ajustes del control", "Control settings") }, el("div", { class: "r-set" },
      ...hands_,
      choice(say("Imagen", "Picture"), set.quality, [["auto", say("Automática", "Automatic")], ["sharp", say("La más nítida", "Sharpest")], ["light", say("Ligera, para poca señal", "Light, for a weak signal")]],
        (v) => { set.quality = v; if (playing) open(); }),
      displays.length > 1 ? choice(say("Pantalla", "Display"), String(display || (info && info.display) || displays[0].id),
        displays.map((d, i) => [String(d.id), d.main ? say("Principal", "Main") : d.builtin ? say("La de la computadora", "The computer's own") : `${say("Pantalla", "Display")} ${i + 1}`]),
        (v) => { display = Number(v) || 0; point = { x: 0.5, y: 0.5 }; if (playing) open(); }) : null,
      el("gr-row", { flush: true }, say("Números de la conexión", "Connection numbers"), numbers)));
    root.append(drawer);
    requestAnimationFrame(() => drawer.setAttribute("open", ""));
  }
  let stopCount = null;
  function count() {
    if (stopCount) { stopCount(); stopCount = null; }
    stats.hidden = !(set.stats && full);
    if (stats.hidden) return;
    const now = video ? video.stats() : null;
    stats.textContent = now ? `${now.fps} fps · ${now.kbits} kbit/s\n${now.ping} ms · ${canvas.width}×${canvas.height}` : moving ? say("Imágenes sueltas", "Still pictures") : "…";
    stopCount = later(count, 1000);
  }
  root.append(top, side, keysPanel);

  // ── the whole window ──
  function measure() {
    if (full) {
      // A phone's keyboard makes the visible part smaller and may push the page: the control keeps to what is seen.
      const seen = window.visualViewport;
      if (seen) { root.style.top = `${seen.offsetTop}px`; root.style.left = `${seen.offsetLeft}px`; root.style.height = `${seen.height}px`; root.style.width = `${seen.width}px`; }
      stage.style.bottom = typed ? `${keysPanel.offsetHeight || 0}px` : "0";
    } else { for (const k of ["top", "left", "height", "width"]) root.style[k] = ""; stage.style.bottom = "0"; }
    view.size(stage.clientWidth || 1, stage.clientHeight || 1);
    lay();
  }
  if (typeof ResizeObserver === "function") new ResizeObserver(() => { measure(); if (full) { view.follow(point); lay(); } }).observe(stage);
  if (window.visualViewport) for (const kind of ["resize", "scroll"]) window.visualViewport.addEventListener(kind, () => { if (full) measure(); });

  let home = null, awake = null;
  async function stayAwake() {
    try { if (full && navigator.wakeLock && document.visibilityState === "visible") awake = await navigator.wakeLock.request("screen"); } catch (_) { awake = null; }
  }
  async function enter() {
    if (full) return;
    full = true;
    home = el("div", { style: "flex:1;min-height:0" });
    root.replaceWith(home);
    root.classList.add("r-full");
    document.body.append(root);
    if (canFill && coarse()) root.requestFullscreen({ navigationUI: "hide" }).catch(() => {});
    menu(true);
    measure();
    view.zoom = coarse() ? set.zoom : 1;
    view.settle().follow(point, 0.5); lay();
    wear(shape);
    count();
    if (!coarse()) { refill(); focusField(); }
    changed();
    if (playing) open();
    stayAwake();
    if (!(await turnOn())) return;
    if (!set.helped && coarse()) { set.helped = true; keep(); say_(HELP[set.mode], 9000); }
  }
  function leave() {
    if (!full) return;
    touches.cancel();
    if (hands.number > 0) act({ do: "release" });
    full = false;
    if (speech) speech.stop();
    typed = false; keysPanel.hidden = true; side.hidden = !coarse(); root.classList.remove("r-typing"); loosen();
    try { field.blur(); } catch (_) { /* not focused */ }
    if (drawer) { drawer.remove(); drawer = null; }
    if (document.fullscreenElement === root) document.exitFullscreen().catch(() => {});
    if (awake) { awake.release().catch(() => {}); awake = null; }
    root.classList.remove("r-full");
    if (home) { home.replaceWith(root); home = null; }
    if (coarse()) { set.zoom = view.zoom; keep(); }
    view.zoom = 1;
    measure(); wear(shape); count();
    note.hidden = true;
    changed();
    if (playing) open();
    // What was on its way arrives first, and then the control goes off.
    later(() => { if (!full) { on = false; setControl(false).catch(() => {}); } }, 120);
  }
  let changed = () => {};
  const shown = () => { if (playing) return; play(); if (full) stayAwake(); };

  return {
    root,
    VERSION,
    get controlling() { return full; },
    show() { wanted = true; shown(); },
    hide() { wanted = false; leave(); pause(); },
    play: shown,
    pause,
    enter,
    leave,
    onchange(run) { changed = run; },
  };
}
