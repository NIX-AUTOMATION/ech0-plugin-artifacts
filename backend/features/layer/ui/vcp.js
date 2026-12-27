// The ECH0 layer (VCP): ECH0 appends this one script to every HTML page it
// serves to a document request (vcp.py, `inject` and `document_request`:
// `Sec-Fetch-Dest` document, iframe or frame; a fetch or XHR never gets it).
// It tells the Mac which page is open and whether the user is looking at it
// (visible and focused). At top level it reports to its own origin; in a
// frame it only relays to the ECH0 panel, whose layer adds it to its own
// report. It runs once per window: a tag that runs again (a page that swaps
// its HTML in, as htmx or Turbo do) only removes itself. A report that fails
// is said on the console.
//
// The down channel ("see"): after each report, a visible top-level layer
// holds one poll to its own origin for a command; a 204 (another view is the
// active one) ends that poll until the layer's next report, whatever its
// cause (at most 5 s later), a 403 stops the layer, and a failed poll waits
// 5 s. The commands are a closed list, `see` and `do`. `see`:
// a snapshot of what the page shows (title, address, text, the visible
// buttons, fields, links and marked actions), and, in the panel, that of its
// canvas frame, asked for with a random id and the size cap only. A framed
// layer answers only its parent, from and to the panel's origins, and hands
// the panel one MessagePort per panel origin for a `do` in the canvas.
//
// `do` (vcp.py `parse_ask`): click, type, scroll, go or a marked action, on
// an element the last `see` listed (by its list and index). It acts only
// when the command names that `see`, and the element is still connected,
// shown and labelled as it was; a `go` leaves only for the ECH0 origins the
// Mac sent. A `do` in the canvas goes only over the port of the canvas's
// last `see`, never to every origin. It runs no code it receives: it only
// reads the page and dispatches events on the elements it listed.
//
// The leave fence: before anything is dispatched, a click (or a marked
// action) whose path (the element, then its slot, parent or shadow host)
// holds a link (an HTML `a` or `area`, an SVG `a`), a `label` or a submit
// button or submit/image input that has a form is refused (NO_CLICK), and so
// is an Enter in an input that has a form (NO_SUBMIT), even inside ECH0: a
// link is followed with `go`. A label is refused itself, its control never
// read. What remains (a plain button's or a marked action's page script, an
// Enter's keydown) runs inside `fenced`, which judges the destination of
// every navigation it starts: a `navigate` listener on the view's own
// `navigation` and on each same-origin child window cancels any destination
// outside the ECH0 origins and answers "that would leave ECH0", for
// FENCE_MS. Every DOM read of the fence goes through the prototype getters
// captured at load, never through the page's own properties. A page with no
// Navigation API, or an opaque origin (the canvas sandboxed without
// `allow-same-origin`: on this Mac, a loose file, an artifact with no web
// address; `currentEntry` is null), cannot be fenced: there click, action
// and Enter are refused and nothing is dispatched. Residual: a link, label
// or submit button inside a closed shadow root cannot be seen; the view's
// own navigation it starts is still judged, another window's is not
// (ech0#47, #49).
//
// Presenter mode (vcp.py): every top-level layer but the panel's asks its
// own origin's `/.ech0/vcp/follow` for the owner's view of its artifact,
// apart from its reports (a visitor whose report got 403 still follows).
// Nothing: it asks again after FOLLOW_IDLE_MS. A state: when it is this
// view's own (`lead`), it applies nothing and, while it leads, reports on
// scroll at most every SCROLL_EVERY_MS; else it shows an ECH0 note and
// follows: a path of its own origin only (one slash first, never two, no
// backslash before its query or fragment; nothing else is assigned), then
// a scroll share from 0 to 1. It asks again at once. A 403, 404 or 405
// ends following for good; anything else, or an answer outside its closed
// shape, waits BACKOFF_MS. An answer never reaches `run`. The note is an
// `ech0-note` on the document element (outside `body`, so `see` never
// reads it), its text in a closed shadow root set as text, styled through
// CSSOM only, and never takes a click.
// Every top-level report carries its scroll share.
(function () {
  "use strict";
  var me = document.currentScript;
  if (!me) return;
  var origin = new URL(me.src).origin;
  var panels = (me.getAttribute("data-ech0-panel") || "").split(" ").filter(Boolean);
  var isPanel = me.getAttribute("data-ech0-role") === "panel";
  // Out of the page before anything else: no `:last-child` shift, and the
  // page's own scripts never see it.
  me.remove();
  // Once per window: a second run finds the mark and stops here.
  var ONCE = Symbol.for("ech0.vcp");
  if (window[ONCE]) return;
  Object.defineProperty(window, ONCE, {value: true, writable: false, configurable: false, enumerable: false});

  var URL_MAX = 2048;
  var TITLE_MAX = 300;
  var EVERY_MS = 5000;
  var BACKOFF_MS = 5000;
  var FRAME_WAIT_MS = 1500;
  var TEXT_MAX = 4000;
  var LABEL_MAX = 100;
  var VALUE_MAX = 200;
  var ITEMS_MAX = 50;
  var HALVINGS = 12;
  // `do`'s closed lists (vcp.py OPS, LISTS, DIRECTIONS, TYPE_KINDS).
  var OPS = ["click", "type", "scroll", "go", "action"];
  var LISTS = ["button", "field", "link", "action"];
  var DIRECTIONS = ["up", "down", "top", "bottom"];
  var TYPE_KINDS = ["text", "search", "url", "email", "tel", "password", "number", "textarea", "select"];
  // How far a page scroll goes, as a share of the viewport's height.
  var SCROLL_SHARE = 0.8;
  var STALE = "stale: see again";
  var LEAVES = "that would leave ECH0";
  // How long the leave fence judges the navigations a click or an Enter
  // starts (a form's starts a task later).
  var FENCE_MS = 1000;
  var NO_FENCE = "this page cannot fence its links";
  var NO_CLICK = "ECH0 clicks no link, label or form submit; for a link, go to its address";
  var NO_SUBMIT = "ECH0 submits no form: type without enter";
  // Presenter mode: how often a lead reports while it scrolls, how long a
  // follower waits before it asks again while nothing is presented, and the
  // note it shows while it follows.
  var SCROLL_EVERY_MS = 250;
  var FOLLOW_IDLE_MS = 5000;
  var NOTE_EN = "ECH0 · Following the presenter";
  var NOTE_ES = "ECH0 · Siguiendo al presentador";
  var SCROLL_DIGITS = 10000;
  var BACKSLASH = String.fromCharCode(92);
  var stopped = false;
  var frame = null;
  var timer = null;
  // The down channel: a poll in flight (or its backoff). A 204 only ends the
  // poll: the next report polls again, so a view that becomes the active one
  // takes the command within one report.
  var polling = false;
  // The panel's one pending ask to its canvas frame: {id, done}.
  var pending = null;
  // The last `see` this layer answered: {id, lists: {button: [{el, label,
  // href}], ...}}, the elements behind each index it reported.
  var lastSee = null;
  // The panel: the port its canvas frame handed over at the last `see`, the
  // canvas's `src` then, and the id of that `see` in the frame.
  var frameSee = null;
  // A framed layer: the ports it handed out at its last `see`.
  var framePorts = [];
  // Presenter mode: whether this view leads, whether it still follows (a
  // 403, 404 or 405 ends it), the seq of the last state it took, its note,
  // and a scroll report waiting for its turn.
  var leading = false;
  var following = true;
  var since = 0;
  var note = null;
  var scrollPending = false;

  function randomId() {
    var bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    var text = "";
    for (var i = 0; i < bytes.length; i++) text += String.fromCharCode(bytes[i]);
    return btoa(text).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }
  var view = randomId();

  function seen() {
    return {
      url: String(location.href).slice(0, URL_MAX),
      title: String(document.title || "").slice(0, TITLE_MAX),
      visible: document.visibilityState === "visible",
      focused: document.hasFocus() === true,
    };
  }

  function canvas() {
    var c = document.getElementById("canvas");
    return c && !c.hidden && c.getAttribute("src") ? c : null;
  }

  function stop() {
    stopped = true;
    if (timer !== null) clearInterval(timer);
  }

  function post(path, body, keepalive) {
    return fetch(origin + path, {
      method: "POST",
      credentials: "same-origin",
      keepalive: keepalive === true,
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(body),
    });
  }

  function report(leave) {
    if (stopped) return;
    var body = seen();
    body.v = 1;
    body.view = view;
    if (isPanel) body.frame = canvas() ? frame : null;
    if (leave) body.leave = true;
    body.scroll = scrollShare();
    post("/.ech0/vcp/report", body, leave === true).then(function (answer) {
      if (answer.status === 403) stop();
      else if (!leave) poll();
    }, function (error) {
      console.warn("ECH0 layer: the report failed:", error);
    });
  }

  // ── the down channel ─────────────────────────────────────────────────────

  function poll() {
    if (stopped || framed || polling || document.visibilityState !== "visible") return;
    polling = true;
    post("/.ech0/vcp/next", {v: 1, view: view}).then(function (answer) {
      if (answer.status === 403) {
        polling = false;
        stop();
        return null;
      }
      if (answer.status === 204) {
        polling = false;
        return null;
      }
      if (answer.status !== 200) throw new Error("the poll answered " + answer.status);
      return answer.json().then(function (data) {
        polling = false;
        if (data && data.command) run(data.command);
        poll();
      });
    }).catch(function (error) {
      console.warn("ECH0 layer: the poll failed:", error);
      setTimeout(function () {
        polling = false;
        poll();
      }, BACKOFF_MS);
    });
  }

  // `after` runs once the answer is posted (a `go` leaves only then).
  function answer(command, body, keepalive, after) {
    body.v = 1;
    body.view = view;
    body.id = command.id;
    post("/.ech0/vcp/result", body, keepalive === true).then(function () {
      if (after) after();
    }, function (error) {
      console.warn("ECH0 layer: the answer failed:", error);
    });
  }

  // The closed list of commands: `see` and `do`; anything else is an error
  // answer.
  function run(command) {
    if (typeof command.id !== "string" || typeof command.max !== "number") return;
    if (command.kind === "see") see(command);
    else if (command.kind === "do") doIt(command);
    else answer(command, {error: "not a command of the ECH0 layer"});
  }

  // ── the snapshot ─────────────────────────────────────────────────────────

  var BUTTONS = "button, [role=button], input[type=button], input[type=submit], input[type=reset]";
  var FIELDS = "input, textarea, select";
  var LINKS = "a[href]";
  var ACTIONS = "[data-vcp-action]";
  var NOT_FIELDS = ["hidden", "button", "submit", "reset"];
  // The field kinds whose value is read; any other gives null.
  var READ_KINDS = ["text", "search", "number", "range", "url", "date", "time", "datetime-local", "month", "week",
                    "color", "textarea", "select", "checkbox", "radio"];
  // Never read, whatever the kind: these `autocomplete` tokens and any `cc-*`.
  var SECRET_TOKENS = ["one-time-code", "current-password", "new-password"];

  function shown(el) {
    return el.getClientRects().length > 0 && getComputedStyle(el).visibility === "visible";
  }

  function trimmed(value, cap) {
    return typeof value === "string" ? value.trim().slice(0, cap) : "";
  }

  // The inputs whose value is their caption. No other element's value is
  // ever a label, in any list: a secret field marked role=button or
  // data-vcp-action never reports its value through its label.
  var VALUE_LABELS = ["button", "submit", "reset"];

  function valueLabel(el) {
    var tag = String(el.tagName || "").toLowerCase();
    return tag === "input" && VALUE_LABELS.indexOf(kindOf(el)) >= 0 ? el.value : "";
  }

  // The first non-empty of: data-vcp-label, aria-label, its label's text, its
  // own text (not a field's), its value (only an input of type button, submit
  // or reset: `valueLabel`), title, placeholder.
  function labelOf(el, isButton) {
    var first = el.labels && el.labels.length ? el.labels[0].innerText : "";
    var candidates = [el.getAttribute("data-vcp-label"), el.getAttribute("aria-label"), first,
                      isButton ? el.innerText : "", valueLabel(el),
                      el.getAttribute("title"), el.getAttribute("placeholder")];
    for (var i = 0; i < candidates.length; i++) {
      var text = trimmed(candidates[i], LABEL_MAX);
      if (text) return text;
    }
    return "";
  }

  function kindOf(el) {
    var tag = String(el.tagName || "").toLowerCase();
    if (tag === "textarea" || tag === "select") return tag;
    return String(el.type || "text").toLowerCase();
  }

  function secret(el) {
    var tokens = String(el.getAttribute("autocomplete") || "").toLowerCase().split(/\s+/);
    return tokens.some(function (t) { return t.indexOf("cc-") === 0 || SECRET_TOKENS.indexOf(t) >= 0; });
  }

  function valueOf(el, kind) {
    if (READ_KINDS.indexOf(kind) < 0 || secret(el)) return null;
    if (kind === "checkbox" || kind === "radio") return el.checked === true ? "on" : "off";
    if (kind === "select") {
      var option = el.selectedIndex >= 0 && el.options ? el.options[el.selectedIndex] : null;
      return option ? trimmed(option.text, VALUE_MAX) : null;
    }
    return typeof el.value === "string" ? el.value.slice(0, VALUE_MAX) : null;
  }

  // The shown elements `selector` finds that `keep` takes, in page order.
  function each(selector, keep) {
    var out = [];
    var all = document.querySelectorAll(selector);
    for (var i = 0; i < all.length; i++) {
      var el = all[i];
      if (el.hasAttribute("data-vcp-action") && selector !== ACTIONS) continue;
      if (keep(el) && shown(el)) out.push(el);
    }
    return out;
  }

  function anything() {
    return true;
  }

  function hrefOf(el) {
    return String(el.href || "").slice(0, URL_MAX);
  }

  // {snap, els}: the snapshot, and the elements behind each of its lists
  // (by LISTS name, in the same order).
  function snapshot() {
    var els = {button: each(BUTTONS, anything),
               field: each(FIELDS, function (el) { return NOT_FIELDS.indexOf(kindOf(el)) < 0; }),
               link: each(LINKS, anything), action: each(ACTIONS, anything)};
    var buttons = els.button.map(function (el) {
      return {label: labelOf(el, true), disabled: el.disabled === true};
    });
    var fields = els.field.map(function (el) {
      var kind = kindOf(el);
      var field = el.getAttribute("data-vcp-field");
      return {label: labelOf(el, false), kind: kind.slice(0, LABEL_MAX),
              field: field === null ? null : field.slice(0, LABEL_MAX), value: valueOf(el, kind)};
    });
    var links = els.link.map(function (el) {
      return {label: labelOf(el, true), href: hrefOf(el)};
    });
    var actions = els.action.map(function (el) {
      return {action: String(el.getAttribute("data-vcp-action")).slice(0, LABEL_MAX), label: labelOf(el, true)};
    });
    var body = document.body;
    var text = body ? String(body.innerText || "").trim() : "";
    var snap = {title: String(document.title || "").slice(0, TITLE_MAX), url: String(location.href).slice(0, URL_MAX),
                text: text.slice(0, TEXT_MAX), buttons: buttons.slice(0, ITEMS_MAX), fields: fields.slice(0, ITEMS_MAX),
                links: links.slice(0, ITEMS_MAX), actions: actions.slice(0, ITEMS_MAX), truncated: false};
    snap.truncated = text.length > TEXT_MAX || [buttons, fields, links, actions].some(function (list) {
      return list.length > ITEMS_MAX;
    });
    return {snap: snap, els: els};
  }

  // Keep the elements behind what a `see` answered (its lists, after any
  // cut), with the label (and a link's address) each had then.
  function remember(id, snap, els) {
    var lists = {};
    LISTS.forEach(function (name) {
      var items = snap[name + "s"];
      lists[name] = els[name].slice(0, items.length).map(function (el, i) {
        return {el: el, label: items[i].label, href: name === "link" ? items[i].href : null};
      });
    });
    lastSee = {id: id, lists: lists};
  }

  function halve(snap) {
    snap.text = snap.text.slice(0, Math.floor(snap.text.length / 2));
    ["buttons", "fields", "links", "actions"].forEach(function (name) {
      snap[name] = snap[name].slice(0, Math.floor(snap[name].length / 2));
    });
    snap.truncated = true;
  }

  function size(body) {
    return new TextEncoder().encode(JSON.stringify(body)).length;
  }

  // Fit `body.see` (and its frame) under `max` bytes: halve its text and
  // every list, at most HALVINGS times, then drop the frame. False when it
  // still does not fit.
  function fit(body, max) {
    for (var i = 0; i < HALVINGS && size(body) > max; i++) {
      halve(body.see);
      if (body.see.frame) halve(body.see.frame);
    }
    if (size(body) > max && body.see.frame) {
      body.see.frame = null;
      body.see.truncated = true;
    }
    return size(body) <= max;
  }

  function see(command) {
    var shot = snapshot();
    var c = isPanel ? canvas() : null;
    if (frameSee) {
      frameSee.port.close();
      frameSee = null;
    }
    if (!c) {
      finish(command, shot, null, null);
      return;
    }
    var id = randomId();
    var src = c.getAttribute("src");
    pending = {id: id, done: function (frameSnap, ports) {
      if (!pending || pending.id !== id) return;
      pending = null;
      var port = frameSnap && ports && ports.length === 1 ? {port: ports[0], src: src, id: id} : null;
      finish(command, shot, frameSnap, port);
    }};
    c.contentWindow.postMessage({ech0vcp: 1, kind: "see", id: id, max: command.max}, "*");
    setTimeout(function () {
      if (pending && pending.id === id) pending.done(null, null);
    }, FRAME_WAIT_MS);
  }

  // `framePort`: {port, src, id}, the canvas frame's port of this `see`, or
  // null. It is kept only when the answer fits and still holds the frame
  // (the Mac then knows that `see`); otherwise it is closed.
  function finish(command, shot, frameSnap, framePort) {
    var snap = shot.snap;
    snap.frame = frameSnap;
    var body = {v: 1, view: view, id: command.id, see: snap};
    if (fit(body, command.max)) {
      remember(command.id, snap, shot.els);
      if (framePort && body.see.frame) frameSee = framePort;
      else if (framePort) framePort.port.close();
      answer(command, body);
    } else {
      if (framePort) framePort.port.close();
      answer(command, {error: "the view is over the size cap"});
    }
  }

  // ── do ───────────────────────────────────────────────────────────────────

  function isText(value) {
    return typeof value === "string";
  }

  // A `do` command (from the Mac, or the panel over the canvas port), key by
  // key and type by type; its op's own keys must be there.
  function shapedDo(d) {
    if (!isText(d.see) || OPS.indexOf(d.op) < 0 || typeof d.canvas !== "boolean") return false;
    if (!(d.list === null || LISTS.indexOf(d.list) >= 0)) return false;
    if (!(d.index === null || (typeof d.index === "number" && Math.floor(d.index) === d.index && d.index >= 0))) {
      return false;
    }
    if ((d.list === null) !== (d.index === null)) return false;
    if (!Array.isArray(d.origins) || !d.origins.every(isText)) return false;
    if (d.op === "click") return d.list !== null;
    if (d.op === "type") return d.list === "field" && isText(d.text) && typeof d.enter === "boolean";
    if (d.op === "scroll") return DIRECTIONS.indexOf(d.to) >= 0;
    if (d.op === "go") return isText(d.url) && !d.canvas;
    return isText(d.name);
  }

  function doIt(command) {
    if (!shapedDo(command)) {
      answer(command, {error: "not a command of the ECH0 layer"}, true);
      return;
    }
    if (!lastSee || command.see !== lastSee.id) {
      answer(command, {error: STALE}, true);
      return;
    }
    if (command.canvas) {
      inCanvas(command);
      return;
    }
    settle(attempt(command), function (out) {
      answer(command, out.error ? {error: out.error} : {done: true}, true, out.after);
    });
  }

  // `act`, with any throw said on the console and answered as an error.
  function attempt(command) {
    try {
      return act(command);
    } catch (error) {
      console.warn("ECH0 layer: the action failed:", error);
      return {error: "the action failed"};
    }
  }

  // Hands `then` what `act` gave, a result or a Promise of one (a fenced
  // click or Enter); a throw in `then` is said on the console.
  function settle(out, then) {
    Promise.resolve(out).then(then).catch(function (error) {
      console.warn("ECH0 layer: the answer failed:", error);
    });
  }

  // What `do` does on this page: {done: true} (and `after`, for a `go`) or
  // {error}, or a Promise of one of them.
  function act(command) {
    if (command.op === "go") return go(command);
    if (command.op === "action") return action(command);
    if (command.op === "scroll" && command.list === null) return scrollPage(command.to);
    var el = element(command);
    if (!el) return {error: STALE};
    if (command.op === "click") return click(el, command.origins);
    if (command.op === "type") return type(el, command);
    el.scrollIntoView({block: command.to === "up" || command.to === "top" ? "start" : "end"});
    return {done: true};
  }

  // The element behind the command's list and index in the last `see`, if
  // it is still connected, shown and labelled as it was (a link: at the
  // same address); else null.
  function element(command) {
    var list = lastSee.lists[command.list];
    var item = list ? list[command.index] : null;
    if (!item) return null;
    var el = item.el;
    if (el.isConnected !== true || !shown(el)) return null;
    if (labelOf(el, command.list !== "field") !== item.label) return null;
    if (command.list === "link" && hrefOf(el) !== item.href) return null;
    return el;
  }

  // ── the leave fence ──────────────────────────────────────────────────────

  var HTML_NS = "http://www.w3.org/1999/xhtml";
  var SVG_NS = "http://www.w3.org/2000/svg";

  // A getter (or a method) of a prototype, as the page found it at load:
  // null when the class or the member is missing.
  function getterOf(Kind, name) {
    var d = typeof Kind === "function" && Kind.prototype ? Object.getOwnPropertyDescriptor(Kind.prototype, name) : null;
    return d && typeof d.get === "function" ? d.get : null;
  }

  function methodOf(Kind, name) {
    var d = typeof Kind === "function" && Kind.prototype ? Object.getOwnPropertyDescriptor(Kind.prototype, name) : null;
    return d && typeof d.value === "function" ? d.value : null;
  }

  function kindNamed(name) {
    var Kind = globalThis[name];
    return typeof Kind === "function" ? Kind : null;
  }

  // Every DOM read of the fence, captured once (null: missing, and then no
  // page is fenced). Named by the class they come from.
  var WindowKind = kindNamed("Window");
  var ElementKind = kindNamed("Element");
  var the = {
    currentEntry: getterOf(kindNamed("Navigation"), "currentEntry"),
    destination: getterOf(kindNamed("NavigateEvent"), "destination"),
    url: getterOf(kindNamed("NavigationDestination"), "url"),
    sameDocument: getterOf(kindNamed("NavigationDestination"), "sameDocument"),
    cancelable: getterOf(kindNamed("Event"), "cancelable"),
    preventDefault: methodOf(kindNamed("Event"), "preventDefault"),
    addEventListener: methodOf(kindNamed("EventTarget"), "addEventListener"),
    nodeType: getterOf(kindNamed("Node"), "nodeType"),
    parentNode: getterOf(kindNamed("Node"), "parentNode"),
    localName: getterOf(ElementKind, "localName"),
    namespaceURI: getterOf(ElementKind, "namespaceURI"),
    assignedSlot: getterOf(ElementKind, "assignedSlot"),
    host: getterOf(kindNamed("ShadowRoot"), "host"),
    buttonType: getterOf(kindNamed("HTMLButtonElement"), "type"),
    buttonForm: getterOf(kindNamed("HTMLButtonElement"), "form"),
    inputType: getterOf(kindNamed("HTMLInputElement"), "type"),
    inputForm: getterOf(kindNamed("HTMLInputElement"), "form"),
  };
  var URLKind = URL;
  // The `navigation` getter of a window: its own (where a browser puts a
  // global's members), else Window.prototype's; null when it has none.
  var navigationOf = (function () {
    var d = Object.getOwnPropertyDescriptor(window, "navigation");
    if (!d && WindowKind) d = Object.getOwnPropertyDescriptor(WindowKind.prototype, "navigation");
    return d && typeof d.get === "function" ? d.get : null;
  })();
  var complete = navigationOf !== null && Object.keys(the).every(function (name) {
    return the[name] !== null;
  });
  // The navigations `judge` listens to, each once.
  var armed = new WeakSet();
  // The fence of the click or Enter in flight: {origins, end}, or null.
  var fence = null;
  var nav = null;
  try {
    nav = complete ? navigationOf.call(window) : null;
  } catch (error) {
    console.warn("ECH0 layer: no navigation to fence:", error);
  }

  // Whether this page can be fenced: every read captured, a Navigation API,
  // and an origin that is not opaque (the canvas sandboxed without
  // `allow-same-origin` has none).
  function canFence() {
    return nav !== null && the.currentEntry.call(nav) !== null;
  }

  function originOf(url) {
    try {
      return new URLKind(String(url)).origin;
    } catch (error) {
      console.warn("ECH0 layer: an address it cannot read:", error);
      return null;
    }
  }

  // A navigation of the view or of an armed frame: outside the origins it is
  // cancelled and answered "that would leave ECH0"; a new document inside
  // them answers done at once (the answer goes out before the page unloads).
  function judge(event) {
    var state = fence;
    if (!state) return;
    var destination = the.destination.call(event);
    var origin = originOf(the.url.call(destination));
    if (state.origins.indexOf(origin) < 0) {
      if (the.cancelable.call(event) === true) the.preventDefault.call(event);
      else console.warn("ECH0 layer: a navigation out of ECH0 that cannot be cancelled:", origin);
      state.end({error: LEAVES});
      return;
    }
    if (the.sameDocument.call(destination) !== true) state.end({done: true});
  }

  // Listen to `target` (a window's navigation), once.
  function arm(target) {
    if (target === null || armed.has(target)) return;
    the.addEventListener.call(target, "navigate", judge, true);
    armed.add(target);
  }

  // Arm the view and each child window (by index: a page cannot shadow
  // those, as it can `window.length`); one of another origin is left out.
  function armFrames() {
    arm(nav);
    for (var i = 0; window[i]; i++) {
      try {
        arm(navigationOf.call(window[i]));
      } catch (error) {
        console.warn("ECH0 layer: a frame it cannot fence:", error);
      }
    }
  }

  // Run `run` (it dispatches events) under the fence: a Promise of {done:
  // true} or {error}, settled once (a Promise settles only once), by the
  // first navigation it judges or at FENCE_MS. The fence stays armed for
  // FENCE_MS whatever the answer.
  function fenced(origins, run) {
    var state = {origins: origins, end: null};
    var answered = new Promise(function (resolve) {
      state.end = resolve;
    });
    fence = state;
    armFrames();
    setTimeout(function () {
      if (fence === state) fence = null;
      state.end({done: true});
    }, FENCE_MS);
    run();
    return answered;
  }

  // The next node of an element's event path: its slot, else its parent,
  // and a shadow root's host.
  function parentOf(node) {
    var slot = the.assignedSlot.call(node);
    if (slot) return slot;
    var parent = the.parentNode.call(node);
    return parent && the.nodeType.call(parent) === 11 ? the.host.call(parent) : parent;
  }

  // Before anything is dispatched: NO_CLICK when the path of `el` holds a
  // link (an HTML `a` or `area`, an SVG `a`), a `label`, or a submit button
  // or a submit or image input that has a form; else null. A label is
  // refused itself (its control is never read). A getter that throws is a
  // refusal.
  function pathOf(el) {
    try {
      // Up to the document (the first node that is not an element).
      for (var node = el; node && the.nodeType.call(node) === 1; node = parentOf(node)) {
        var ns = the.namespaceURI.call(node);
        var name = the.localName.call(node);
        if (ns === SVG_NS && name === "a") return NO_CLICK;
        if (ns !== HTML_NS) continue;
        if (name === "a" || name === "area" || name === "label") return NO_CLICK;
        if (name === "button" && the.buttonType.call(node) === "submit" && the.buttonForm.call(node) !== null) {
          return NO_CLICK;
        }
        if (name === "input" && ["submit", "image"].indexOf(the.inputType.call(node)) >= 0
            && the.inputForm.call(node) !== null) {
          return NO_CLICK;
        }
      }
      return null;
    } catch (error) {
      console.warn("ECH0 layer: an element it cannot read:", error);
      return NO_CLICK;
    }
  }

  function fire(el, name) {
    var Kind = name.indexOf("pointer") === 0 && typeof PointerEvent === "function" ? PointerEvent : MouseEvent;
    return el.dispatchEvent(new Kind(name, {bubbles: true, cancelable: true, composed: true, view: window,
                                            button: 0, buttons: name.slice(-4) === "down" ? 1 : 0}));
  }

  function click(el, origins) {
    if (el.disabled === true) return {error: "that element is disabled"};
    if (!canFence()) return {error: NO_FENCE};
    var refused = pathOf(el);
    if (refused) return {error: refused};
    return fenced(origins, function () {
      el.scrollIntoView({block: "center"});
      fire(el, "pointerdown");
      fire(el, "mousedown");
      el.focus({preventScroll: true});
      fire(el, "pointerup");
      fire(el, "mouseup");
      el.click();
    });
  }

  // The page's own value setter (a framework's tracker on the element is
  // bypassed, so it sees the change).
  function setNative(el, name, value) {
    var tag = String(el.tagName || "").toLowerCase();
    var Kind = tag === "textarea" ? HTMLTextAreaElement : tag === "select" ? HTMLSelectElement : HTMLInputElement;
    Object.getOwnPropertyDescriptor(Kind.prototype, name).set.call(el, value);
  }

  function type(el, command) {
    var kind = kindOf(el);
    if (TYPE_KINDS.indexOf(kind) < 0) return {error: "that field does not take text"};
    if (el.disabled === true || el.readOnly === true) return {error: "that field is disabled or read-only"};
    // An Enter is judged before anything is typed: it never submits a form.
    if (command.enter) {
      if (!canFence()) return {error: NO_FENCE};
      if (String(el.tagName || "").toLowerCase() === "input" && the.inputForm.call(el) !== null) {
        return {error: NO_SUBMIT};
      }
    }
    el.scrollIntoView({block: "center"});
    el.focus({preventScroll: true});
    if (kind === "select") {
      var at = -1;
      for (var i = 0; i < el.options.length; i++) {
        if (String(el.options[i].text).trim() === command.text) {
          at = i;
          break;
        }
      }
      if (at < 0) return {error: "no option says that"};
      setNative(el, "selectedIndex", at);
      el.dispatchEvent(new Event("input", {bubbles: true}));
    } else {
      setNative(el, "value", command.text);
      el.dispatchEvent(new InputEvent("input", {bubbles: true, inputType: "insertText", data: command.text}));
    }
    el.dispatchEvent(new Event("change", {bubbles: true}));
    return command.enter ? enter(el, command.origins) : {done: true};
  }

  // Enter on a field, under the fence: keydown and keyup only (the page's
  // own key handlers run; a form is never submitted).
  function enter(el, origins) {
    return fenced(origins, function () {
      var init = {key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true};
      el.dispatchEvent(new KeyboardEvent("keydown", init));
      el.dispatchEvent(new KeyboardEvent("keyup", init));
    });
  }

  function scrollPage(to) {
    var root = document.scrollingElement || document.documentElement;
    if (to === "top") window.scrollTo(0, 0);
    else if (to === "bottom") window.scrollTo(0, root.scrollHeight);
    else window.scrollBy(0, (to === "down" ? 1 : -1) * Math.round(window.innerHeight * SCROLL_SHARE));
    return {done: true};
  }

  function go(command) {
    var target;
    try {
      target = new URL(command.url);
    } catch (error) {
      console.warn("ECH0 layer: an address it cannot read:", error);
      return {error: LEAVES};
    }
    if (target.href !== command.url || target.username || target.password) return {error: LEAVES};
    if (command.origins.indexOf(target.origin) < 0) return {error: LEAVES};
    return {done: true, after: function () { location.assign(command.url); }};
  }

  // A marked action by its exact name: every `data-vcp-action` compared as
  // text (never a selector built from it); exactly one shown match.
  function action(command) {
    var all = document.querySelectorAll(ACTIONS);
    var found = [];
    for (var i = 0; i < all.length; i++) {
      if (all[i].getAttribute("data-vcp-action") === command.name && shown(all[i])) found.push(all[i]);
    }
    if (found.length === 0) return {error: "no marked action has that name"};
    if (found.length > 1) return {error: "more than one marked action has that name"};
    return click(found[0], command.origins);
  }

  // The panel: a `do` in the canvas goes only over the port of the canvas's
  // last `see`, while the canvas still shows the same `src`; the frame has
  // FRAME_WAIT_MS to answer.
  function inCanvas(command) {
    var c = canvas();
    if (!c || !frameSee || frameSee.src !== c.getAttribute("src")) {
      answer(command, {error: STALE}, true);
      return;
    }
    var id = randomId();
    var over = false;
    var port = frameSee.port;
    var end = function (body) {
      if (over) return;
      over = true;
      port.onmessage = null;
      answer(command, body, true);
    };
    port.onmessage = function (e) {
      var d = e.data;
      if (!d || d.ech0vcp !== 1 || d.kind !== "did" || d.id !== id) return;
      end(d.done === true ? {done: true} : {error: isText(d.error) ? d.error.slice(0, LABEL_MAX) : "the canvas failed"});
    };
    var message = {ech0vcp: 1, kind: "do", id: id, see: frameSee.id, op: command.op, canvas: false,
                   list: command.list, index: command.index, origins: command.origins.slice()};
    ["text", "enter", "to", "name"].forEach(function (key) {
      if (key in command) message[key] = command[key];
    });
    port.postMessage(message);
    setTimeout(function () { end({error: "the canvas did not answer"}); }, FRAME_WAIT_MS);
  }

  // A framed layer: a `do` over one of its ports, from the panel.
  function portDo(port, d) {
    if (!d || d.ech0vcp !== 1 || d.kind !== "do" || !isText(d.id)) return;
    var out;
    if (!shapedDo(d) || d.op === "go" || d.canvas) out = {error: "not a command of the ECH0 layer"};
    else if (!lastSee || d.see !== lastSee.id) out = {error: STALE};
    else out = attempt(d);
    settle(out, function (did) {
      port.postMessage(did.error ? {ech0vcp: 1, kind: "did", id: d.id, error: did.error}
                                 : {ech0vcp: 1, kind: "did", id: d.id, done: true});
    });
  }

  // A frame's snapshot, checked key by key and type by type before the panel
  // keeps it.
  var SHAPES = {buttons: {label: "string", disabled: "boolean"},
                fields: {label: "string", kind: "string", field: "string null", value: "string null"},
                links: {label: "string", href: "string"}, actions: {action: "string", label: "string"}};

  function typeName(value) {
    return value === null ? "null" : typeof value;
  }

  function exactKeys(value, keys) {
    if (!value || typeof value !== "object" || Array.isArray(value)) return false;
    return JSON.stringify(Object.keys(value).sort()) === JSON.stringify(keys.slice().sort());
  }

  function shaped(snap) {
    if (!exactKeys(snap, ["title", "url", "text", "buttons", "fields", "links", "actions", "truncated"])) return false;
    if (typeof snap.title !== "string" || typeof snap.url !== "string" || typeof snap.text !== "string") return false;
    if (typeof snap.truncated !== "boolean") return false;
    return Object.keys(SHAPES).every(function (name) {
      var shape = SHAPES[name];
      return Array.isArray(snap[name]) && snap[name].every(function (item) {
        return exactKeys(item, Object.keys(shape)) && Object.keys(shape).every(function (k) {
          return shape[k].split(" ").indexOf(typeName(item[k])) >= 0;
        });
      });
    });
  }

  // ── presenter mode ───────────────────────────────────────────────────────

  function scrollRoot() {
    return document.scrollingElement || document.documentElement;
  }

  // How far down the page is: scrollY over the scroll range, 0 to 1, in 4
  // digits (a page shorter than its window counts a range of 1).
  function scrollShare() {
    var range = Math.max(1, scrollRoot().scrollHeight - window.innerHeight);
    var share = Math.min(1, Math.max(0, (window.scrollY || 0) / range));
    return Math.round(share * SCROLL_DIGITS) / SCROLL_DIGITS;
  }

  // A follow's answer in its closed shape: null (nothing presented), the
  // state {seq, path, scroll, lead}, or undefined (outside the shape).
  function presentOf(data) {
    if (!exactKeys(data, ["present"])) return undefined;
    var state = data.present;
    if (state === null) return null;
    if (!exactKeys(state, ["seq", "path", "scroll", "lead"])) return undefined;
    if (typeof state.seq !== "number" || !Number.isInteger(state.seq) || state.seq < 0) return undefined;
    if (!(state.path === null || typeof state.path === "string")) return undefined;
    if (!(state.scroll === null || typeof state.scroll === "number")) return undefined;
    if (typeof state.lead !== "boolean") return undefined;
    return state;
  }

  function follow() {
    if (!following) return;
    post("/.ech0/vcp/follow", {v: 1, view: view, since: since}).then(function (answer) {
      if (answer.status === 403 || answer.status === 404 || answer.status === 405) {
        following = false;
        leading = false;
        hideNote();
        return null;
      }
      if (answer.status !== 200) throw new Error("the follow answered " + answer.status);
      return answer.json().then(function (data) {
        var state = presentOf(data);
        if (state === undefined) throw new Error("a follow answer outside its shape");
        if (state === null) {
          leading = false;
          hideNote();
          setTimeout(follow, FOLLOW_IDLE_MS);
          return;
        }
        since = state.seq;
        leading = state.lead;
        if (leading) {
          hideNote();
        } else {
          showNote();
          applyFollow(state);
        }
        follow();
      });
    }).catch(function (error) {
      console.warn("ECH0 layer: the follow failed:", error);
      setTimeout(follow, BACKOFF_MS);
    });
  }

  // The owner's view, on this page: a path of its own origin only (one
  // slash first, never two, no backslash before its query or fragment,
  // where a URL parser reads one as a slash; the query and fragment carry
  // it raw, as Chrome reports it), assigned when it is not the current
  // address; then, unless it left for another document, a scroll share
  // from 0 to 1.
  function applyFollow(state) {
    var path = state.path;
    var head = typeof path === "string" ? path.split("?")[0].split("#")[0] : "";
    if (typeof path === "string" && path.charAt(0) === "/" && path.charAt(1) !== "/" && head.indexOf(BACKSLASH) < 0) {
      var target = null;
      try {
        target = new URL(path, location.origin);
      } catch (error) {
        console.warn("ECH0 layer: an address it cannot read:", error);
      }
      if (target && target.origin === location.origin && target.href !== location.href) {
        location.assign(target.href);
        if (target.href.split("#")[0] !== String(location.href).split("#")[0]) return;
      }
    }
    var scroll = state.scroll;
    if (typeof scroll === "number" && scroll >= 0 && scroll <= 1) {
      window.scrollTo(0, Math.round(scroll * Math.max(0, scrollRoot().scrollHeight - window.innerHeight)));
    }
  }

  function showNote() {
    if (note) return;
    var host = document.createElement("ech0-note");
    var shadowRoot = host.attachShadow({mode: "closed"});
    var text = document.createElement("span");
    var language = String(navigator.language || "").toLowerCase();
    text.textContent = language.indexOf("es") === 0 ? NOTE_ES : NOTE_EN;
    var styles = {"position": "fixed", "left": "16px", "bottom": "16px", "z-index": "2147483647",
                  "pointer-events": "none", "max-width": "calc(100vw - 32px)", "padding": "8px 12px",
                  "border-radius": "8px", "background": "rgba(17, 17, 17, 0.88)", "color": "#ffffff",
                  "border": "1px solid rgba(255, 255, 255, 0.32)",
                  "font": "500 13px/1.4 system-ui, -apple-system, sans-serif", "box-sizing": "border-box"};
    Object.keys(styles).forEach(function (name) {
      host.style.setProperty(name, styles[name], "important");
    });
    shadowRoot.append(text);
    document.documentElement.append(host);
    note = host;
  }

  function hideNote() {
    if (!note) return;
    note.remove();
    note = null;
  }

  // While it leads, a scroll reports once its SCROLL_EVERY_MS turn comes.
  function onScroll() {
    if (!leading || scrollPending) return;
    scrollPending = true;
    setTimeout(function () {
      scrollPending = false;
      if (leading) send();
    }, SCROLL_EVERY_MS);
  }

  // ── the frame relay ──────────────────────────────────────────────────────

  function relay() {
    var body = seen();
    var message = {ech0vcp: 1, kind: "frame", url: body.url, title: body.title,
                   visible: body.visible, focused: body.focused};
    for (var i = 0; i < panels.length; i++) window.parent.postMessage(message, panels[i]);
  }

  var framed = window.parent !== window;
  var send = framed ? relay : function () { report(false); };

  if (isPanel && !framed) {
    window.addEventListener("message", function (e) {
      var c = canvas();
      if (!c || e.source !== c.contentWindow) return;
      var d = e.data;
      if (!d || d.ech0vcp !== 1) return;
      if (d.kind === "seen") {
        if (pending && d.id === pending.id && shaped(d.see)) pending.done(JSON.parse(JSON.stringify(d.see)), e.ports);
        return;
      }
      if (d.kind !== "frame") return;
      if (typeof d.url !== "string" || typeof d.title !== "string" || typeof d.visible !== "boolean") return;
      frame = {url: d.url.slice(0, URL_MAX), title: d.title.slice(0, TITLE_MAX), visible: d.visible};
      send();
    });
  }

  if (framed) {
    // The panel asks its canvas frame to see: only from the parent window,
    // only from a panel origin, and answered only to the panel's origins,
    // each with one new port for a `do` (the ports of the last `see` are
    // closed first).
    window.addEventListener("message", function (e) {
      if (e.source !== window.parent || panels.indexOf(e.origin) < 0) return;
      var d = e.data;
      if (!d || d.ech0vcp !== 1 || d.kind !== "see" || typeof d.id !== "string" || typeof d.max !== "number") return;
      var shot = snapshot();
      var probe = {see: shot.snap};
      for (var i = 0; i < HALVINGS && size(probe) > d.max; i++) halve(probe.see);
      remember(d.id, probe.see, shot.els);
      framePorts.forEach(function (old) { old.close(); });
      framePorts = [];
      var message = {ech0vcp: 1, kind: "seen", id: d.id, see: probe.see};
      panels.forEach(function (panel) {
        var channel = new MessageChannel();
        var mine = channel.port1;
        mine.onmessage = function (m) { portDo(mine, m.data); };
        framePorts.push(mine);
        window.parent.postMessage(message, panel, [channel.port2]);
      });
    });
  }

  ["visibilitychange", "focus", "blur", "hashchange", "popstate"].forEach(function (name) {
    (name === "visibilitychange" ? document : window).addEventListener(name, send);
  });
  if (!framed) window.addEventListener("pagehide", function () { report(true); });
  if (!framed) window.addEventListener("scroll", onScroll);
  timer = setInterval(send, EVERY_MS);
  send();
  if (!framed && !isPanel) follow();
})();
