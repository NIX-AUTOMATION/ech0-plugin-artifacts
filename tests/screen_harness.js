/**
 * Draws a panel screen script outside a browser, for the screen tests: a small document (elements, text, attributes,
 * slots and events, nothing drawn), nix-ui's shell helpers as the frame gives them, the plugin's contract calls answered
 * from a spec, and a stand-in for `nix.orbit@1` that answers `view.items` exactly as the spec says.
 *
 *     node screen_harness.js <screen.js> <spec.json>
 *
 * The spec: {screen, view, lang, local: {...the plugin's own answers}, orbit: null | {operations: [...], answers:
 * {<set>: <view.items answer> | "error"}}, clicks: [<chip value>, ...], twice?: {order: [i, j], after: bool}}. It
 * prints {calls, page, after: [{value, page}]}: the contract calls made, the page drawn (a tree of {t, a, c}; text as
 * strings), and the page after each chip of the filter is pressed in turn. Nothing reaches a network, a disk or a
 * screen.
 *
 * `twice`: the screen drawn twice into two frames, as nix-ui's shell does when a live change comes while it loads
 * (shell.js `revalidate`: the second frame's page is the one left on screen, and `page` is that one; `first` is the
 * other). Orbit's view.items answers wait and come in `order` (an index into the order they were asked in); with
 * `after`, the second drawing starts only once the first one's answer came.
 *
 * For Computer Screen's page (view "pantalla"): `answers` {"<contract>@<major> <operation>": answer, or "missing" for
 * one its provider does not offer (404)} answers `ech0.call`; `local.remote` is remote_control.get's answer and
 * `local.share` desktop_share.get's. `actions`, after the drawing, each then let settle: {layout: selector, rect,
 * props} (where an element is on the page, and properties such as an <img>'s naturalWidth), {event, on: selector,
 * init} (an event on the first element that matches, its fields in `init`), {screen: "hide" | "resume" | "leave" |
 * "refresh", view} (the shell's call), {remote: answer} (remote_control.get answers that from now on), {wait: ms};
 * an answer {"$reject": message} is a refusal. `side: true` gives the frame nix-ui 2.7.0's side region, and `has`
 * names the screens other plugins registered (Chat's, "chat"). It then prints `steps`: the calls each action made (and the shell
 * call's `result`; with `look: true` the page, the band and what hangs from the body right after), and `final`, the page after the last one.
 * `{ai: <action id>, input}` runs one of the AI's actions (the screen's `actions`, surfaces.json) on the frame's page,
 * its `result` {done: words} or {failed: words}; `inSide: true` draws the frame as one beside the chat.
 * `session` is /auth/state's answer (`{remote: false}`: the page is on the computer it shows); `toasts`, printed, are
 * the toasts' words in order.
 */
"use strict";

const fs = require("fs");
const vm = require("vm");

const [screenPath, specPath] = process.argv.slice(2);
const spec = JSON.parse(fs.readFileSync(specPath, "utf8"));

// ── a small document ──────────────────────────────────────────────────────────────────────────────────────────────
class Node {
  constructor() { this.childNodes = []; this.parentNode = null; }
  get isConnected() { return true; }
  remove() {
    const p = this.parentNode;
    if (!p) return;
    p.childNodes.splice(p.childNodes.indexOf(this), 1);
    this.parentNode = null;
  }
  replaceWith(...nodes) {
    const p = this.parentNode;
    if (!p) return;
    const at = p.childNodes.indexOf(this);
    this.remove();
    const made = nodes.map((n) => (n instanceof Node ? n : new Text(n)));
    for (const n of made) { n.remove(); n.parentNode = p; }
    p.childNodes.splice(at, 0, ...made);
  }
}
class Text extends Node {
  constructor(data) { super(); this.data = String(data); }
  get textContent() { return this.data; }
}
class Event {
  constructor(type, init = {}) { this.type = type; this.bubbles = !!init.bubbles; this.detail = init.detail; this.target = null; this.stopped = false; this.defaultPrevented = false; }
  stopPropagation() { this.stopped = true; }
  preventDefault() { this.defaultPrevented = true; }
}
class CustomEvent extends Event {}

// A selector as the screens write them: a tag, [attr], [attr="v"], or a tag with those; one or several (comma).
function matcher(selector) {
  const alternatives = selector.split(",").map((s) => s.trim()).map((s) => {
    const m = s.match(/^([a-z0-9-]*)((?:\[[^\]]+\])*)$/i);
    if (!m) return () => false;
    const tag = m[1].toLowerCase();
    const attrs = [...m[2].matchAll(/\[([^\]=]+)(?:="([^"]*)")?\]/g)].map((x) => [x[1], x[2]]);
    return (e) => (!tag || e.localName === tag) && attrs.every(([k, v]) => e.hasAttribute(k) && (v === undefined || e.getAttribute(k) === v));
  });
  return (e) => alternatives.some((f) => f(e));
}

class Element extends Node {
  constructor(tag) {
    super();
    this.localName = String(tag).toLowerCase();
    this.tagName = this.localName.toUpperCase();
    this.attributes = new Map();
    this.listeners = {};
    this.style = { setProperty(k, v) { this[k] = v; } };
    const names = () => new Set((this.getAttribute("class") || "").split(" ").filter(Boolean));
    const keep = (all) => this.setAttribute("class", [...all].join(" "));
    this.classList = { contains: (n) => names().has(n), add: (n) => keep(names().add(n)),
      remove: (n) => { const all = names(); all.delete(n); keep(all); },
      toggle: (n, on) => { const all = names(); if (on === undefined ? !all.has(n) : on) all.add(n); else all.delete(n); keep(all); } };
  }
  get slot() { return this.getAttribute("slot") || ""; }
  set slot(v) { this.setAttribute("slot", v); }
  setAttribute(k, v) { this.attributes.set(k, String(v)); }
  getAttribute(k) { return this.attributes.has(k) ? this.attributes.get(k) : null; }
  hasAttribute(k) { return this.attributes.has(k); }
  removeAttribute(k) { this.attributes.delete(k); }
  toggleAttribute(k, on) { if (on === undefined ? !this.hasAttribute(k) : on) this.setAttribute(k, ""); else this.removeAttribute(k); }
  append(...nodes) {
    for (const n of nodes) {
      const node = n instanceof Node ? n : new Text(n);
      node.remove();
      node.parentNode = this;
      this.childNodes.push(node);
    }
  }
  prepend(...nodes) { const rest = this.childNodes.splice(0); for (const r of rest) r.parentNode = null; this.append(...nodes, ...rest); }
  replaceChildren(...nodes) { for (const c of this.childNodes) c.parentNode = null; this.childNodes = []; this.append(...nodes); }
  get children() { return this.childNodes.filter((c) => c instanceof Element); }
  get firstElementChild() { return this.children[0] || null; }
  get parentElement() { return this.parentNode instanceof Element ? this.parentNode : null; }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
  set textContent(v) { this.replaceChildren(String(v)); }
  get value() { return this.getAttribute("value") || ""; }
  set value(v) { this.setAttribute("value", v); }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  removeEventListener(type, fn) { this.listeners[type] = (this.listeners[type] || []).filter((f) => f !== fn); }
  dispatchEvent(event) {
    if (!event.target) event.target = this;
    event.currentTarget = this;
    for (const fn of this.listeners[event.type] || []) fn.call(this, event);
    if (event.bubbles && !event.stopped && this.parentNode) this.parentNode.dispatchEvent(event);
    return true;
  }
  click() { this.dispatchEvent(new Event("click", { bubbles: true })); }
  matches(selector) { return matcher(selector)(this); }
  querySelectorAll(selector) {
    const test = matcher(selector);
    const out = [];
    const walk = (e) => { for (const c of e.children) { if (test(c)) out.push(c); walk(c); } };
    walk(this);
    return out;
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  closest(selector) { let e = this; while (e) { if (e.matches(selector)) return e; e = e.parentElement; } return null; }
  getBoundingClientRect() { return this.rect ? { ...this.rect, right: this.rect.left + this.rect.width, bottom: this.rect.top + this.rect.height } : { top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0 }; }
  getClientRects() { return [this.getBoundingClientRect()]; }
  get clientWidth() { return this.rect ? this.rect.width : 0; }
  get clientHeight() { return this.rect ? this.rect.height : 0; }
  focus() { document.activeElement = this; this.dispatchEvent(new Event("focus")); }
  blur() { if (document.activeElement === this) { document.activeElement = null; this.dispatchEvent(new Event("blur")); } }
  setPointerCapture() {}
}

const body = new Element("body");
const head = new Element("head");
const document = {
  body, head,
  createElement: (tag) => new Element(tag),
  createTextNode: (t) => new Text(t),
  getElementById: () => null,
  importNode: (n) => n,
  addEventListener() {},
  visibilityState: "visible",
};

// ── what the frame and the client give a screen ────────────────────────────────────────────────────────────────────
const lang = spec.lang === "en" ? "en" : "es";
const say = (es, en) => (lang === "en" ? en : es);
const calls = [];

function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k === "slot") node.slot = v;
    else node.setAttribute(k, v === true ? "" : String(v));
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

const screens = {};
const local = spec.local || {};
let remote = local.remote === undefined ? { on: false, disponible: true } : local.remote;
const answer = (name, value) => (...args) => { calls.push([name, args[0] === undefined ? null : args[0]]); return Promise.resolve(JSON.parse(JSON.stringify(value === undefined ? null : value))); };

const orbitAnswers = spec.orbit && spec.orbit.answers ? spec.orbit.answers : {};
const held = [];  // with `twice`: each view.items answer, waiting to be let through
const answers = spec.answers || {};
const toasts = [];  // what the page said in a toast, in order
function call(contract, version, operation, args) {
  calls.push([`${contract}@${version} ${operation}`, args || null]);
  const named = `${contract}@${version} ${operation}`;
  if (Object.prototype.hasOwnProperty.call(answers, named)) {
    const got = answers[named];
    if (got === "missing") {
      const e = new Error("no existe esa operación");
      e.status = 404;
      e.problem = "unknown_operation";
      return Promise.reject(e);
    }
    if (got && typeof got === "object" && typeof got.$reject === "string") {
      const e = new Error(got.$reject);
      e.status = 400;
      e.problem = "invalid";
      return Promise.reject(e);
    }
    return Promise.resolve(JSON.parse(JSON.stringify(got)));
  }
  if (contract === "nix.orbit" && version === 1 && spec.orbit && (spec.orbit.operations || []).includes(operation)) {
    const set = args && args.set;
    const got = operation === "view.items" ? orbitAnswers[set] : undefined;
    const answer = () => {
      if (got === undefined || got === "error") {
        const e = new Error("the stand-in refused");
        e.status = 400;
        return Promise.reject(e);
      }
      return Promise.resolve(JSON.parse(JSON.stringify(got)));
    };
    if (spec.twice && operation === "view.items") return new Promise((resolve) => held.push(() => resolve(answer())));
    return answer();
  }
  const e = new Error("no provider");
  e.status = 503;
  e.problem = "no_provider";
  return Promise.reject(e);
}
const contracts = () => {
  calls.push(["nix.host@1 contracts.list", null]);
  const defined = spec.orbit ? [{ name: "nix.orbit", version: 1, defined_by: "orbit", operations: (spec.orbit.operations || []).map((name) => ({ name, kind: "read" })) }] : [];
  return Promise.resolve({ contracts: [{ name: "nix.artifacts", version: 1, defined_by: "artifacts", operations: [] }, ...defined] });
};

const window = globalThis;
window.window = window;
Object.assign(window, {
  document, Node, Element, Text, Event, CustomEvent,
  location: { hostname: "127.0.0.1", origin: "http://127.0.0.1:8760", hash: "" },
  innerHeight: 900,
  addEventListener() {}, removeEventListener() {},
  requestAnimationFrame: (fn) => setTimeout(fn, 0),
  DOMParser: class { parseFromString() { return { documentElement: new Element("svg") }; } },
  open() {},
  Graphite: { toast(o) { toasts.push(o && o.message); }, GR_ICON_NAMES: [] },
  ech0Shell: {
    el, say, lang: () => lang, locale: () => (lang === "en" ? "en-US" : "es-PR"),
    fail: (e) => { calls.push(["fail", String((e && e.message) || e)]); },
    state: (kind, heading, message) => el("gr-state", { kind, heading }, message || ""),
    roundButton: ({ icon, label }) => el("gr-button", { "aria-label": label }, el("gr-icon", { name: icon, label })),
    go: (to) => calls.push(["go", to]),
    copy() {}, soon: () => el("gr-chip", { static: true }, say("Pronto", "Soon")),
    searchBar: ({ label }) => el("gr-search-bar", { label }),
    moreMenu: (items, onSelect) => {
      const m = el("gr-menu", {}, ...items);
      if (onSelect) m.addEventListener("gr-select", (e) => onSelect(e.detail && e.detail.value, e));
      return m;
    },
    screen: (name, def) => { screens[name] = def; },
    // nix-ui 2.7.0's side region (`side: true`) and the screens other plugins registered (`has: [names]`).
    side: spec.side ? { open: () => true, close: () => true, toggle: () => true, isOpen: () => false, mode: () => "dock", button: () => el("gr-button") } : undefined,
    has: (name) => !!screens[name] || (spec.has || []).includes(name),
    nav() {}, retitle() {}, paint() {},
  },
  ech0: {
    lang: () => lang, say, call, contracts,
    // This browser's session (`session`: /auth/state's answer, `remote` true through the tunnel); none asked: it fails.
    session: { state: () => (spec.session ? Promise.resolve(JSON.parse(JSON.stringify(spec.session))) : Promise.reject(new Error("no session here"))) },
    artifacts: {
      list: answer("nix.artifacts artifacts.list", local.artifacts || []),
      apps: answer("nix.artifacts apps.list", local.apps || []),
      groups: answer("nix.artifacts artifacts.groups.list", local.groups || []),
    },
    publishing: {
      desktopShare: answer("nix.publish desktop_share.get", local.share || { public_url: null }),
      remoteControl: (...args) => answer("nix.screen remote_control.get", remote)(...args),
      setRemoteControl: answer("nix.screen remote_control.set", null),
      setDesktopShare: answer("nix.screen desktop_share.set", null),
    },
    system: { capabilities: answer("ech0.system capabilities.get", { screen: true, desktop: true }) },
    marketplace: {
      packages: answer("nix.marketplace packages.list", local.packages || []),
      catalog: answer("nix.marketplace catalog.list", { items: [] }),
      plugins: answer("nix.marketplace plugins.list", { plugins: local.plugins || [] }),
      capabilities: answer("nix.guard capabilities.get", { confirm: true }),
    },
    plugins: { guides: answer("nix.host guides", []) },
  },
  ech0Install: {
    armed: (b) => b, explain: (e, w) => [say(...w[0]), say(...w[1]), null], wayOn: () => null,
    onMacOnly: () => el("gr-alert", {}), onMacOnlySheet() {}, MAC_INSTALLS: [], MAC_PUBLISHES: [],
    reviewWords: () => "", kindOf: () => [say("Plugin", "Plugin"), "mcp"],
    words: (x) => (typeof x === "string" ? x : x && typeof x === "object" ? x[lang] || x.es || "" : ""),
    learn() {}, install() {}, byLink() {}, NOT_OPENED: [],
  },
});

// ── the page as a tree ─────────────────────────────────────────────────────────────────────────────────────────────
function tree(node) {
  if (node instanceof Text) return node.data;
  const a = {};
  for (const k of [...node.attributes.keys()].sort()) a[k] = node.attributes.get(k);
  return { t: node.localName, a, c: node.childNodes.map(tree) };
}
const settle = async () => { for (let i = 0; i < 20; i++) await new Promise((r) => setTimeout(r, 0)); };

(async () => {
  // A screen's own module, asked for by its address on the door, is the file beside the script.
  const importModuleDynamically = (address) => import(require("url").pathToFileURL(
    require("path").join(require("path").dirname(screenPath), address.split("/").pop().split("?")[0])).href);
  vm.runInThisContext(fs.readFileSync(screenPath, "utf8"), { filename: screenPath, importModuleDynamically });
  const def = screens[spec.screen];
  if (!def) throw new Error(`the script registered no screen "${spec.screen}"`);
  // `inSide`: the frame nix-ui's sideScreen gives a screen drawn beside the chat (where the AI's actions run).
  const newFrame = () => ({ page: el("main"), end: el("div"), dock: el("div"), title: "", back: null, ...(spec.inSide ? { inSide: true } : {}) });
  let frame = newFrame();
  let first = null;
  if (spec.twice) {
    const order = spec.twice.order || [0, 1];
    first = frame;
    frame = newFrame();
    const drawing = [def.render(spec.view || "", first)];
    await settle();
    if (spec.twice.after) { held[order[0]](); await settle(); }
    drawing.push(def.render(spec.view || "", frame));
    await settle();
    if (held.length !== 2) throw new Error(`view.items was asked ${held.length} times, not twice`);
    for (const i of spec.twice.after ? order.slice(1) : order) { held[i](); await settle(); }
    await Promise.all(drawing);
  } else {
    await def.render(spec.view || "", frame);
  }
  await settle();
  const out = { calls, toasts, page: tree(frame.page), after: [] };
  if (first) out.first = tree(first.page);
  if (spec.actions) {
    out.steps = [];
    // The control's own window hangs from the body, over the page.
    const pick = (selector) => frame.page.querySelector(selector) || frame.end.querySelector(selector) || body.querySelector(selector);
    for (const action of spec.actions) {
      const before = calls.length;
      let result;
      if (action.layout) {
        const node = pick(action.layout);
        if (!node) throw new Error(`nothing on the page matches ${action.layout}`);
        if (action.rect) node.rect = action.rect;
        Object.assign(node, action.props || {});
      } else if (action.event) {
        const node = pick(action.on);
        if (!node) throw new Error(`nothing on the page matches ${action.on}`);
        node.dispatchEvent(Object.assign(new Event(action.event, { bubbles: true }), action.init || {}));
      } else if (action.screen) {
        result = await def[action.screen](action.view === undefined ? spec.view || "" : action.view);
      } else if (action.ai) {
        // One of the AI's actions (surfaces.json), as nix-ui's surfaceAct runs it: its input and {root: the page}.
        try { result = { done: await def.actions[action.ai]({ ...(action.input || {}) }, { root: frame.page }) }; }
        catch (e) { result = { failed: String((e && e.message) || e) }; }
      } else if (action.remote !== undefined) {
        remote = action.remote;
      } else if (action.wait) {
        await new Promise((r) => setTimeout(r, action.wait));
      }
      await settle();
      out.steps.push({ calls: calls.slice(before), ...(result === undefined ? {} : { result }),
        ...(action.look ? { page: tree(frame.page), end: tree(frame.end), over: tree(body) } : {}) });
    }
    out.final = tree(frame.page);
  }
  for (const value of spec.clicks || []) {
    const chip = frame.page.querySelectorAll("gr-chip").find((c) => !c.hasAttribute("static") && (c.getAttribute("value") || "") === value);
    if (!chip) { out.after.push({ value, page: null }); continue; }
    chip.toggleAttribute("pressed", true);  // what gr-chip does on a press, then its change event
    chip.dispatchEvent(new Event("change", { bubbles: true }));
    await settle();
    out.after.push({ value, page: tree(frame.page) });
  }
  // A page's own timers (Computer Screen's picture opens its stream again after minutes) do not keep this running.
  process.stdout.write(JSON.stringify(out), () => process.exit(0));
})().catch((e) => { process.stderr.write(String((e && e.stack) || e)); process.exit(1); });
