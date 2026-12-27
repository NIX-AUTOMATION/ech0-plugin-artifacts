// A fake page for the ECH0 layer (contexts/artifacts/features/layer/ui/vcp.js): runs the real script in a
// node `vm` context with a fake window, document, fetch and timers, and
// records what the layer does. probar-vcp.js requires `page`; test_vcp.py
// runs `node tests/vcp-fake-page.js <case>` and reads the JSON it prints.
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const {webcrypto} = require("crypto");

const source = fs.readFileSync(path.join(__dirname, "../../backend/features/layer/ui/vcp.js"), "utf8");
const SRC = "http://site.localhost:8767/.ech0/vcp.js";

// The layer's fixed selectors, and which fake element each one matches. Any
// other selector throws: the layer asks for exactly these.
const SELECTORS = {
  "button, [role=button], input[type=button], input[type=submit], input[type=reset]": (e) =>
    e.tag === "button" || e.attrs.role === "button"
    || (e.tag === "input" && ["button", "submit", "reset"].includes(e.type)),
  "input, textarea, select": (e) => ["input", "textarea", "select"].includes(e.tag),
  "a[href]": (e) => e.tag === "a" && "href" in e.attrs,
  "[data-vcp-action]": (e) => "data-vcp-action" in e.attrs,
};

const PAGE = "http://site.localhost:8767/deck";
const HTML_NS = "http://www.w3.org/1999/xhtml";
const SVG_NS = "http://www.w3.org/2000/svg";

// The page the fake elements belong to while a row runs (its base address,
// which resolves a link's href, and its navigations): `page` sets it, the element getters read it.
let current = {base: PAGE, navigate: null};

// A prototype getter (and setter) that checks its receiver the way a
// browser's does: any other object throws, whatever it claims to be.
function define(Kind, name, get, set) {
  Object.defineProperty(Kind.prototype, name, {
    configurable: true, enumerable: true,
    get() {
      if (!(this instanceof Kind)) throw new TypeError(`Illegal invocation: ${Kind.name}.${name}`);
      if (this._broken === name) throw new TypeError(`the page broke ${name}`);
      return get.call(this);
    },
    ...(set ? {set(v) { set.call(this, v); }} : {}),
  });
}

// The fake events (S-021-h): each records its class name; `preventDefault`
// counts every call and takes effect only on a cancelable one.
class Event {
  constructor(type, init = {}) {
    this.type = type;
    this.init = init;
    this.defaultPrevented = false;
    this.prevented = 0;
  }
  preventDefault() {
    this.prevented++;
    if (this.init.cancelable) this.defaultPrevented = true;
  }
}
define(Event, "cancelable", function () { return this.init.cancelable === true; });
class MouseEvent extends Event {}
class PointerEvent extends MouseEvent {}
class KeyboardEvent extends Event {}
class InputEvent extends Event {}

// The Navigation API as Chrome and WebKit have it: `navigate` events on a
// window's `navigation`, whose destination carries the real address.
class EventTarget {
  addEventListener(type, fn) { ((this._listeners ||= {})[type] ||= []).push(fn); }
}
class Navigation extends EventTarget {
  constructor(entry) {
    super();
    this._entry = entry;
  }
}
define(Navigation, "currentEntry", function () { return this._entry; });
class NavigationDestination {
  constructor(url, sameDocument) {
    this._url = url;
    this._same = sameDocument;
  }
}
define(NavigationDestination, "url", function () { return this._url; });
define(NavigationDestination, "sameDocument", function () { return this._same; });
class NavigateEvent extends Event {}
define(NavigateEvent, "destination", function () { return this._destination; });

// The DOM classes: a node's kind, parent and slot, and the form and type
// of a submit button or input, each a prototype getter; a page's own
// property of the same name never reaches them.
class Node extends EventTarget {}
define(Node, "nodeType", function () { return this._nodeType; });
define(Node, "parentNode", function () { return this._parent ?? null; });
class Element extends Node {}
define(Element, "localName", function () { return this.tag; });
define(Element, "namespaceURI", function () { return this._ns; });
define(Element, "assignedSlot", function () { return this._slot ?? null; });
class ShadowRoot extends Node {}
define(ShadowRoot, "host", function () { return this._host; });
class Document extends Node {
  querySelectorAll(selector) { return this._query(selector); }
}
class HTMLElement extends Element {}
class HTMLInputElement extends HTMLElement {}
class HTMLTextAreaElement extends HTMLElement {}
class HTMLSelectElement extends HTMLElement {}
class HTMLButtonElement extends HTMLElement {}
class HTMLAnchorElement extends HTMLElement {}
class HTMLAreaElement extends HTMLElement {}
class HTMLFormElement extends HTMLElement {}
class HTMLLabelElement extends HTMLElement {}
class HTMLBaseElement extends HTMLElement {}
class SVGElement extends Element {}
class SVGAElement extends SVGElement {}
class SVGAnimatedString {
  constructor(value) { this._value = value; }
}
define(SVGAnimatedString, "animVal", function () { return this._value; });
const resolved = (url) => (url === undefined ? "" : new URL(url, current.base).href);
for (const Kind of [HTMLAnchorElement, HTMLAreaElement]) {
  define(Kind, "href", function () { return resolved(this.attrs.href); }, function (v) { this.attrs.href = v; });
}
define(SVGAElement, "href", function () {
  return new SVGAnimatedString(this.attrs.href ?? this.attrs["xlink:href"] ?? "");
});
define(HTMLButtonElement, "type", function () { return String(this.attrs.type ?? "submit").toLowerCase(); });
define(HTMLInputElement, "type", function () { return this._type; });
for (const Kind of [HTMLButtonElement, HTMLInputElement]) {
  define(Kind, "form", function () { return this._form ?? null; });
}

// A fake element's value (and a select's selectedIndex) lives on the
// prototype, as in a browser, so the layer's native setter reaches it past a
// tracker that a framework puts on the element itself.
function valueOn(proto) {
  Object.defineProperty(proto, "value", {configurable: true, get() { return this._value; },
                                         set(v) { this._value = String(v); this.events.push("set value (native)"); }});
}
[HTMLElement, HTMLInputElement, HTMLTextAreaElement, HTMLButtonElement].forEach((k) => valueOn(k.prototype));
Object.defineProperty(HTMLSelectElement.prototype, "selectedIndex", {configurable: true,
  get() { return this._selected; },
  set(v) { this._selected = v; this.events.push("set selectedIndex (native)"); }});
const CLASSES = {input: HTMLInputElement, textarea: HTMLTextAreaElement, select: HTMLSelectElement,
                 button: HTMLButtonElement, a: HTMLAnchorElement, area: HTMLAreaElement, form: HTMLFormElement,
                 base: HTMLBaseElement, label: HTMLLabelElement};

// Whether `e` is a submit button, as a browser reads it.
const isSubmit = (e) => (e.tag === "button" && e.type === "submit")
  || (e.tag === "input" && ["submit", "image"].includes(e.type));

// The label whose activation a click on `e` reaches: `e` itself, else the
// first label on its path (its slot, else its parent, a shadow root's
// host); null when none.
function labelAround(e) {
  for (let node = e; node && node._nodeType === 1; ) {
    if (node.tag === "label" && node._ns === HTML_NS) return node;
    const up = node._slot ?? node._parent;
    node = up && up._nodeType === 11 ? up._host : up;
  }
  return null;
}

// A fake element: `tag`, `ns` (its namespace: HTML_NS or SVG_NS), `type`
// (an input's), `text` (its innerText), `attrs`, `value`, `checked`,
// `disabled`, `label` (its first label's text), `rects` (how many client
// rects: 0 is not rendered), `visibility`, `options` and `selectedIndex` (a
// select's). For `do` (S-021-h): `readOnly`, `connected` (isConnected),
// `parent` (its parentNode: an element or a shadow root), `slot` (its
// assignedSlot; a closed shadow root's slot is never assigned), `form` (the
// form it belongs to), `tracker` (a framework's own value setter on the
// element: a direct `el.value =` is tracked, so its input event changes
// nothing, as in React), `listen` ({event type: handler}), `onclick`,
// `navigates` (the navigation a browser starts when it is activated:
// {url, sameDocument, frame (a child window's index; none: the view),
// cancelable}; a submit button starts its form's), `broken` (a getter name
// that throws on it), `control` (a label's control: a click that reaches
// the label clicks it, as a browser forwards a label's activation). `events` records what happened to it, in order.
function el({tag = "button", ns = HTML_NS, type = "text", text = "", attrs = {}, value = "", checked = false,
             disabled = false, label = null, rects = 1, visibility = "visible", options = [], selectedIndex = -1,
             readOnly = false, connected = true, parent = null, slot = null, form = null, tracker = false,
             listen = {}, onclick = null, navigates = null, broken = null, control = null} = {}) {
  const Kind = ns === SVG_NS ? (tag === "a" ? SVGAElement : SVGElement) : (CLASSES[tag] || HTMLElement);
  const e = Object.create(Kind.prototype);
  Object.assign(e, {
    tag, attrs, innerText: text, checked, disabled, visibility, readOnly, isConnected: connected,
    events: [], changes: [], submitted: 0,
    options: options.map((t) => ({text: t})),
    tagName: ns === SVG_NS ? tag : tag.toUpperCase(),
    labels: label === null ? [] : [{innerText: label}],
    getAttribute: (name) => (name in attrs ? attrs[name] : null),
    hasAttribute: (name) => name in attrs,
    getClientRects: () => ({length: e.rects}),
    rects,
    closest(selector) { throw new Error("the layer never climbs with closest: " + selector); },
    dispatchEvent(event) {
      e.events.push(event.type + ":" + event.constructor.name);
      if (listen[event.type]) listen[event.type](event);
      if (tracker && event.type === "input" && e._value !== e.tracked) {
        e.tracked = e._value;
        e.changes.push("onChange:" + e._value);
      }
      return !event.defaultPrevented;
    },
    focus(options) { e.events.push("focus " + JSON.stringify(options)); },
    scrollIntoView(options) { e.events.push("scrollIntoView " + JSON.stringify(options)); },
    click() {
      e.events.push("click");
      if (onclick) onclick(e);
      if (navigates) current.navigate(navigates);
      else if (isSubmit(e) && e._form) e._form._submit();
      else {
        const label = labelAround(e);
        if (label && label._control) label._control.click();
      }
    },
    _submit() {
      e.submitted++;
      if (navigates) setImmediate(() => current.navigate(navigates));
    },
  });
  e._nodeType = 1;
  e._ns = ns;
  e._type = tag === "input" ? type : undefined;
  e._form = form;
  e._parent = parent ?? DOCUMENT_NODE;
  e._slot = slot;
  e._broken = broken;
  e._control = control;
  e._value = value;
  e._selected = selectedIndex;
  if (tracker) {
    e.tracked = value;
    Object.defineProperty(e, "value", {configurable: true, get() { return e._value; },
                                       set(v) { e._value = String(v); e.tracked = String(v); }});
  }
  return e;
}

// A fake form (`action` is only an attribute: the layer never reads it; the
// navigation a submit starts is `navigates`); `submitted` counts its own
// submissions.
function form(action = "/send", {attrs = {}, navigates = null} = {}) {
  return el({tag: "form", attrs: {action, ...attrs}, navigates});
}

// The document every fake element's ancestors end at (a path ends there).
const DOCUMENT_NODE = Object.create(Document.prototype);
DOCUMENT_NODE._nodeType = 9;

// A shadow root hosted by `host`.
function shadow(host) {
  const root = Object.create(ShadowRoot.prototype);
  root._nodeType = 11;
  root._host = host;
  return root;
}

// A fake MessageChannel: each port delivers to the other one's `onmessage`
// in a microtask, never after either is closed.
class MessagePort {
  constructor() {
    this.other = null;
    this.onmessage = null;
    this.closed = false;
    this.sent = [];
  }
  postMessage(data) {
    this.sent.push(data);
    const other = this.other;
    Promise.resolve().then(() => {
      if (!this.closed && !other.closed && other.onmessage) other.onmessage({data});
    });
  }
  close() { this.closed = true; }
}
class MessageChannel {
  constructor() {
    this.port1 = new MessagePort();
    this.port2 = new MessagePort();
    this.port1.other = this.port2;
    this.port2.other = this.port1;
  }
}

// `runs`: how many times the tag runs in the same window (a page that swaps
// its HTML in runs it again); `console`: what the layer's `console` is (by
// default one that records each warn in `seen.warns`); `status`: the report
// answer's status, or "reject" for a fetch that fails; `canvasSrc`: the
// canvas frame's `src` attribute (null: none); `next`: the answers to the
// polls, in order ({status, json}, or "reject"); once they run out a poll is
// held and never answers; `elements`: the page's fake elements; `text`: the
// body's innerText; `visibility`: the document's state; `focused`: what
// `document.hasFocus()` answers (`focus(value)` changes it); `result`: the
// answer's status, "reject", "throw" (the page's fetch throws at once), or
// "hold" (it waits for `release()`); `answerWith(result)` changes it. `tick()`
// runs every interval set so far. The leave fence (S-021-h): `navigation`
// is the view's Navigation API ("ok", "opaque": its currentEntry is null, as
// in the sandboxed canvas, or "none"); `frames` its child windows by index
// ("same", "cross": another origin, whose navigation cannot be read, or
// "opaque"); `length` what the page made `window.length` say; `base` the
// page's base address; `drop` global classes the page lacks. A navigation
// (an element's `navigates`) fires `navigate` on the view's or the frame's
// navigation, and is logged in `seen.navigations`; one that goes through is
// logged in `seen.left`, and one of the view to another document ends the
// page: its timers never run again.
// Presenter mode (S-021-i): `follow` are the answers to the follows, in
// order ({status, json}, or "reject"); once they run out a follow is held
// and never answers (`pushFollow` answers it). A follow is recorded in
// `seen.follows` only, never in `seen.fetches` or `seen.events`, so the
// rows about reports and polls count what they did before. `href` is the
// page's address (its `location`), `language` what `navigator.language`
// says, `scrollY`, `innerHeight` and `scrollHeight` the page's scroll.
// `document.createElement` records each element in `seen.created` (its
// `style.setProperty` calls, its `attachShadow` mode, its children), and
// `document.documentElement.append` records in `seen.appended`.
function page({framed = false, role = null, panels = "http://localhost:8766", src = SRC, status = 204,
               canvas = false, runs = 1, console = null, canvasSrc = "http://site.localhost:8767/",
               next = [], elements = [], text = "Deck", visibility = "visible", focused = true,
               result = 204, navigation = "ok", frames = [], length = frames.length, base = PAGE,
               drop = [], follow = [], href = "http://site.localhost:8767/deck#2", language = "en-US",
               scrollY = 0, innerHeight = 1000, scrollHeight = 5000} = {}) {
  const seen = {events: [], fetches: [], posts: [], cleared: 0, timers: [], warns: [], timeouts: [],
                framePosts: [], scrolls: [], assigned: [], navigations: [], left: [], follows: [],
                created: [], appended: []};
  const follows = follow.slice();
  // A follow held for want of an answer: `pushFollow` answers it later.
  let heldFollow = null;
  let gone = false;
  const intervals = [];
  let hasFocus = focused;
  const listeners = {window: {}, document: {}};
  const answers = next.slice();
  // A poll held for want of an answer: `push` answers it later.
  let held = null;
  // `result: "hold"`: the answers' fetches wait for `release`.
  const heldResults = [];
  const script = () => ({
    src,
    getAttribute(name) {
      return {"data-ech0-panel": panels, "data-ech0-role": role}[name] ?? null;
    },
    remove() { seen.events.push("removed"); },
  });
  const frameWindow = {name: "canvas frame",
                       postMessage: (message, target) => seen.framePosts.push([message, target])};
  // `srcAttr`: the canvas's `src` attribute, which a row may change.
  const canvasEl = canvas ? {hidden: false, contentWindow: frameWindow, srcAttr: canvasSrc,
                             getAttribute(n) { return n === "src" ? this.srcAttr : null; }} : null;
  // A created element: what the layer did to it, in `seen.created`.
  const created = (tag) => {
    const made = {tag, style: [], shadow: null, children: [], textContent: "", removed: 0};
    seen.created.push(made);
    const node = {
      tagName: tag.toUpperCase(),
      style: {setProperty: (name, value, priority) => made.style.push([name, value, priority])},
      set textContent(value) { made.textContent = String(value); },
      get textContent() { return made.textContent; },
      attachShadow(init) {
        made.shadow = init.mode;
        return {append: (...nodes) => nodes.forEach((n) => made.children.push(n._made)),
                appendChild: (n) => { made.children.push(n._made); return n; }};
      },
      append: (...nodes) => nodes.forEach((n) => made.children.push(n._made)),
      remove() { made.removed++; },
      _made: made,
    };
    return node;
  };
  const document = Object.assign(Object.create(Document.prototype), {
    _nodeType: 9,
    currentScript: null,
    title: "Site",
    visibilityState: visibility,
    body: {innerText: text, append() { throw new Error("the layer never writes into body"); },
           appendChild() { throw new Error("the layer never writes into body"); }},
    documentElement: {append: (...nodes) => nodes.forEach((n) => seen.appended.push(n._made))},
    createElement: (tag) => created(tag),
    scrollingElement: {scrollHeight},
    hasFocus: () => hasFocus,
    getElementById: (id) => (id === "canvas" ? canvasEl : null),
    addEventListener: (name, fn) => { (listeners.document[name] ||= []).push(fn); },
    _query(selector) {
      if (!(selector in SELECTORS)) throw new Error("an unexpected selector: " + selector);
      return elements.filter(SELECTORS[selector]);
    },
  });
  const win = {addEventListener: (name, fn) => { (listeners.window[name] ||= []).push(fn); },
               innerHeight, scrollY,
               scrollBy: (x, y) => seen.scrolls.push(["scrollBy", x, y]),
               scrollTo: (x, y) => seen.scrolls.push(["scrollTo", x, y])};
  win.parent = framed ? {postMessage: (message, target, transfer) => seen.posts.push([message, target, transfer])}
    : win;
  win.top = framed ? win.parent : win;
  const NAVIGATIONS = {ok: () => new Navigation({key: "entry"}), opaque: () => new Navigation(null)};
  const windowOf = (kind) => {
    const w = {};
    if (kind === "cross") {
      Object.defineProperty(w, "_nav", {get() { throw new Error("SecurityError: a cross-origin frame"); }});
    } else {
      w._nav = NAVIGATIONS[kind === "same" ? "ok" : kind]();
    }
    Object.defineProperty(w, "navigation", {configurable: true, enumerable: true, get() { return this._nav; }});
    return w;
  };
  if (navigation !== "none") {
    win._nav = NAVIGATIONS[navigation]();
    Object.defineProperty(win, "navigation", {configurable: true, enumerable: true, get() { return this._nav; }});
  }
  frames.forEach((kind, i) => { win[i] = windowOf(kind); });
  win.length = length;
  current = {base, navigate({url, sameDocument = false, frame = null, cancelable = true}) {
    const where = frame === null ? win : win[frame];
    const event = new NavigateEvent("navigate", {cancelable});
    event._destination = new NavigationDestination(url, sameDocument);
    let target = null;
    try {
      target = where._nav;
    } catch (error) {
      target = null;
    }
    for (const fn of (target && target._listeners && target._listeners.navigate) || []) fn(event);
    seen.navigations.push({url, frame, prevented: event.prevented});
    if (event.defaultPrevented) return;
    seen.left.push(url);
    if (frame === null && !sameDocument) gone = true;
  }};
  const classes = {Event, MouseEvent, PointerEvent, KeyboardEvent, InputEvent, EventTarget, Node, Element, Document,
                   ShadowRoot, HTMLElement, HTMLInputElement, HTMLTextAreaElement, HTMLSelectElement,
                   HTMLButtonElement, HTMLAnchorElement, HTMLAreaElement, HTMLFormElement, HTMLBaseElement,
                   HTMLLabelElement, SVGElement, SVGAElement, SVGAnimatedString, Navigation, NavigateEvent, NavigationDestination,
                   WeakSet};
  drop.forEach((name) => { delete classes[name]; });
  const context = vm.createContext({
    window: win, document, URL, btoa, crypto: webcrypto, TextEncoder, MessageChannel, ...classes,
    console: console || {warn: (...args) => seen.warns.push(args.map(String))},
    location: {href, origin: new URL(href).origin, pathname: new URL(href).pathname, search: new URL(href).search,
               hash: new URL(href).hash, assign: (url) => seen.assigned.push(url)},
    navigator: {language},
    getComputedStyle: (e) => ({visibility: e.visibility}),
    fetch(url, options) {
      if (url.endsWith("/.ech0/vcp/follow")) {
        seen.follows.push([url, options]);
        if (!follows.length) return new Promise((resolve) => { heldFollow = resolve; });
        const a = follows.shift();
        if (a === "reject") return Promise.reject(new Error("network down"));
        return Promise.resolve({status: a.status, json: () => Promise.resolve(a.json)});
      }
      seen.events.push("fetch");
      seen.fetches.push([url, options]);
      if (url.endsWith("/.ech0/vcp/next")) {
        if (!answers.length) return new Promise((resolve) => { held = resolve; });
        const a = answers.shift();
        if (a === "reject") return Promise.reject(new Error("network down"));
        return Promise.resolve({status: a.status, json: () => Promise.resolve(a.json)});
      }
      if (url.endsWith("/.ech0/vcp/result")) {
        if (result === "hold") return new Promise((resolve) => { heldResults.push(resolve); });
        if (result === "throw") throw new Error("the page broke fetch");
        return result === "reject" ? Promise.reject(new Error("network down")) : Promise.resolve({status: result});
      }
      return status === "reject" ? Promise.reject(new Error("network down")) : Promise.resolve({status});
    },
    setInterval(fn, ms) {
      seen.timers.push([typeof fn, ms]);
      intervals.push(fn);
      return 7;
    },
    clearInterval(id) { if (id === 7) seen.cleared++; },
    setTimeout(fn, ms) { seen.timeouts.push([fn, ms]); return seen.timeouts.length; },
  });
  const run = () => {
    document.currentScript = script();
    vm.runInContext(source, context);
  };
  for (let i = 0; i < runs; i++) run();
  const fire = (where, name, event) => (listeners[where][name] || []).forEach((fn) => fn(event || {}));
  // Run the timeouts set so far (and only those), oldest first; a page
  // that went to another document runs none.
  const flush = () => seen.timeouts.splice(0).forEach(([fn]) => { if (!gone) fn(); });
  const tick = () => { if (!gone) intervals.forEach((fn) => fn()); };
  const focus = (value) => { hasFocus = value; };
  // Answer the held poll with `a` ({status, json}).
  const push = (a) => {
    const resolve = held;
    held = null;
    resolve({status: a.status, json: () => Promise.resolve(a.json)});
  };
  const release = () => heldResults.splice(0).forEach((resolve) => resolve({status: 204}));
  const answerWith = (value) => { result = value; };
  // Answer the held follow with `a` ({status, json}).
  const pushFollow = (a) => {
    const resolve = heldFollow;
    heldFollow = null;
    resolve({status: a.status, json: () => Promise.resolve(a.json)});
  };
  return {seen, fire, run, flush, tick, focus, push, pushFollow, release, answerWith, listeners, document, frameWindow,
          canvasEl, win};
}

const bodies = (seen) => seen.fetches.map(([, options]) => JSON.parse(options.body));
// The fetches to one of the layer's routes ("report", "next", "result").
const to = (seen, route) => seen.fetches.filter(([url]) => url.endsWith("/.ech0/vcp/" + route));
const reports = (seen) => to(seen, "report").map(([, options]) => JSON.parse(options.body));

const FRAME = {ech0vcp: 1, kind: "frame", url: "http://site.localhost:8767/", title: "Deck", visible: true,
               focused: true};

// Every cause of a report other than the first one, each on a fake page.
const CAUSES = {
  "timer": (p) => p.tick(),
  "focus": (p) => p.fire("window", "focus"),
  "visibilitychange": (p) => p.fire("document", "visibilitychange"),
  "blur": (p) => p.fire("window", "blur"),
  "hashchange": (p) => p.fire("window", "hashchange"),
  "popstate": (p) => p.fire("window", "popstate"),
  "frame relay": (p) => p.fire("window", "message", {source: p.frameWindow, data: FRAME}),
  "pagehide": (p) => p.fire("window", "pagehide"),
};

// What each case saw, as plain JSON (`fetches`: the reports).
function summary(p) {
  const sent = reports(p.seen);
  return {
    views: new Set(sent.map((b) => b.view)).size,
    timers: p.seen.timers.length,
    removed: p.seen.events.filter((e) => e === "removed").length,
    fetches: sent.length,
    lastFrame: sent.length ? (sent.at(-1).frame ?? null) : null,
    messageListeners: (p.listeners.window.message || []).length,
  };
}

const CASES = {
  // The tag run twice in one window: one layer.
  "twice": () => summary(page({runs: 2})),
  // An htmx-style swap: the page runs, then its HTML is swapped in twice.
  "swap": () => {
    const p = page();
    p.fire("window", "focus");
    p.run();
    p.run();
    p.fire("window", "focus");
    return summary(p);
  },
  // A framed layer's pagehide sends nothing (the panel reports for it).
  "frame-pagehide": () => {
    const p = page({framed: true});
    p.fire("window", "pagehide");
    return summary(p);
  },
  // A canvas with no src: its window's message is ignored.
  "canvas-no-src": () => {
    const p = page({role: "panel", canvas: true, canvasSrc: null});
    p.fire("window", "message", {source: p.frameWindow, data: FRAME});
    p.fire("window", "focus");
    return summary(p);
  },
  // A framed page marked as the panel listens only to its parent's asks.
  "framed-panel": () => summary(page({framed: true, role: "panel", canvas: true})),
  // The polls of a hidden page, and of a visible one that reports four
  // times while its first poll is held (S-021-f).
  "polls": async () => {
    const hidden = page({visibility: "hidden"});
    const shown = page();
    await settled();
    for (let i = 0; i < 3; i++) shown.fire("window", "focus");
    await settled();
    return {hidden: to(hidden.seen, "next").length, shown: to(shown.seen, "next").length,
            shownReports: to(shown.seen, "report").length};
  },
  // A visible, unfocused panel whose poll got a 204 (another view is the
  // active one): what each cause of a report sends next, as {reports,
  // polls} after the 204 (S-021-f, S2/parked-active-view).
  "after-204": async () => {
    const out = {};
    for (const [cause, act] of Object.entries(CAUSES)) {
      const p = page({role: "panel", canvas: true, focused: false, next: [{status: 204}]});
      await settled();
      const before = {reports: to(p.seen, "report").length, polls: to(p.seen, "next").length};
      act(p);
      await settled();
      out[cause] = {reports: to(p.seen, "report").length - before.reports,
                    polls: to(p.seen, "next").length - before.polls};
    }
    return out;
  },
};

// Enough turns of the event loop for a fetch's `.then` chain to finish.
async function settled() {
  for (let i = 0; i < 6; i++) await new Promise((resolve) => setImmediate(resolve));
}

module.exports = {current: () => current, page, el, form, shadow, bodies, reports, to, source, SRC, FRAME, CAUSES, settled, MessageChannel,
                  HTML_NS, SVG_NS};

if (require.main === module) {
  const name = process.argv[2];
  if (!(name in CASES)) {
    process.stderr.write(`unknown case: ${name}\n`);
    process.exit(2);
  }
  // Let the report promises settle before printing.
  setImmediate(async () => process.stdout.write(JSON.stringify(await CASES[name]()) + "\n"));
}
