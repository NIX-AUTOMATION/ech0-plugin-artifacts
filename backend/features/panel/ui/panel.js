// ECH0's helper for an artifact open beside the chat (artifacts 2.6.0), served on the artifact's own address at
// /.ech0/panel.js. Load it in the page's head, before any script of yours:
//
//   <script src="/.ech0/panel.js"></script>
//   const ech0 = await ECH0Panel.connect();   // {artifact, granted, lang, theme}; outside the panel: {kind: "not_in_panel"}
//   await ech0.conversation.messages({limit: 20});
//   ech0.on("conversation", () => { /* read again */ });
//
// The chat page hands this frame one MessagePort, once, on the first load it started; every request goes over it as
// {id, method, args} and comes back as {id, ok, result | error}. A notice comes as {event, data}: only a signal (data
// only for the agent's step words, the theme's tokens and the visibility). The chat page answers only what the
// person allowed in the artifact's ⋯ › Permisos; anything else is {kind: "not_granted"}. Errors are
// {kind: "not_granted" | "refused" | "unavailable" | "invalid" | "not_in_panel"}. Any script may speak the same format;
// this file only makes it short. It never polls and runs no code it receives.
(function () {
  "use strict";
  if (window.ECH0Panel) return;
  var WAIT_MS = 1500;
  var port = null;
  var arrived = [];
  var asked = new Map();
  var next = 1;
  var handlers = Object.create(null);

  function take(e) {
    if (port || e.source !== window.parent || !e.data || e.data.ech0 !== "panel" || !e.ports || !e.ports[0]) return;
    port = e.ports[0];
    port.onmessage = answer;
    window.removeEventListener("message", take);
    arrived.splice(0).forEach(function (done) { done(); });
  }
  window.addEventListener("message", take);
  // The chat page may have handed the port before this script ran: saying hello asks for it (once per page).
  try { if (window.parent && window.parent !== window) window.parent.postMessage({ ech0: "panel-hello", v: 1 }, "*"); } catch (_) { /* not framed */ }

  function answer(e) {
    var m = e.data || {};
    if (typeof m.event === "string") {
      (handlers[m.event] || []).slice().forEach(function (fn) {
        try { fn(m.data); } catch (err) { setTimeout(function () { throw err; }, 0); }
      });
      return;
    }
    var waiting = asked.get(m.id);
    if (!waiting) return;
    asked.delete(m.id);
    if (m.ok) waiting.ok(m.result); else waiting.no(m.error && typeof m.error.kind === "string" ? m.error : { kind: "unavailable" });
  }

  function call(method, args) {
    return new Promise(function (ok, no) {
      if (!port) { no({ kind: "not_in_panel" }); return; }
      var id = next++;
      asked.set(id, { ok: ok, no: no });
      port.postMessage({ id: id, method: method, args: args || {} });
    });
  }

  function portReady() {
    if (port) return Promise.resolve();
    return new Promise(function (ok, no) {
      var timer = setTimeout(function () { no({ kind: "not_in_panel" }); }, WAIT_MS);
      arrived.push(function () { clearTimeout(timer); ok(); });
    });
  }

  function on(event, fn) {
    if (typeof fn !== "function") return function () {};
    (handlers[event] = handlers[event] || []).push(fn);
    return function () { handlers[event] = (handlers[event] || []).filter(function (h) { return h !== fn; }); };
  }

  window.ECH0Panel = {
    connect: function () {
      return portReady().then(function () { return call("connect"); }).then(function (info) {
        return {
          artifact: info.artifact, granted: info.granted, lang: info.lang, theme: info.theme,
          conversation: { messages: function (o) { return call("conversation.messages", { limit: (o && o.limit) || 20 }); } },
          topic: { get: function () { return call("topic.get"); } },
          agent: { status: function () { return call("agent.status"); } },
          files: { list: function () { return call("files.list"); }, get: function (id) { return call("files.get", { id: id }); } },
          tools: { run: function (name, args) { return call("tools.run", { name: name, arguments: args || {} }); } },
          chat: { suggest: function (text) { return call("chat.suggest", { text: String(text == null ? "" : text) }); } },
          tab: { set: function (o) { return call("tab.set", o || {}); } },
          permissions: { request: function (wants) { return call("permissions.request", { wants: wants || [] }); } },
          on: on,
        };
      });
    },
  };
})();
