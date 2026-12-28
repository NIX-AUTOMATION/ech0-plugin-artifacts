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
    if (m.jsonrpc === "2.0" && m.method === "tools/call" && m.id != null) { toolCall(m); return; }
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


  // ── actions: WebMCP in the page (artifacts 2.9.0, plan-panel-ia step 4, Hector 28-dec-2026) ─────────────────────
  // The page registers what the AI may do in it with WebMCP, the W3C draft's own call:
  //
  //   document.modelContext.registerTool({ name: "add_row", description: "Add a row", inputSchema: {...},
  //     annotations: { readOnlyHint: false }, execute: async (input) => "Added" });
  //
  // Where the browser has no document.modelContext, this supplies it (registerTool, unregisterTool, provideContext,
  // clearContext); where it has one, each tool goes to both. The same action is listed in artifact.json `actions` so
  // the AI finds it while the artifact is closed; only a listed name ever runs. Over this frame's port the messages
  // are MCP's own JSON-RPC: the page says `notifications/tools/list_changed` (with the names it registered) and the
  // chat page asks `tools/call` {name, arguments}; the answer is `{result: {content: [{type: "text", text}]}}` or an
  // error. The chat page asks only what ECH0 asked it, after the person said yes when the action changes something.
  var registry = Object.create(null);
  function toolsChanged() {
    if (!port) return;
    try { port.postMessage({ jsonrpc: "2.0", method: "notifications/tools/list_changed", params: { tools: Object.keys(registry) } }); } catch (_) { /* closed */ }
  }
  arrived.push(toolsChanged);
  function register(tool) {
    if (!tool || typeof tool.name !== "string" || !/^[a-z][a-z0-9_]{0,23}$/.test(tool.name) || typeof tool.execute !== "function") {
      throw new TypeError("registerTool takes {name (a-z 0-9 _), description, inputSchema, execute}");
    }
    registry[tool.name] = tool;
    toolsChanged();
    return { unregister: function () { unregister(tool.name); } };
  }
  function unregister(name) {
    if (registry[name]) { delete registry[name]; toolsChanged(); }
  }
  var native = document.modelContext;
  var context = {
    registerTool: function (tool) {
      var mine = register(tool);
      if (native && native !== context && typeof native.registerTool === "function") { try { native.registerTool(tool); } catch (_) { /* the browser's own rules */ } }
      return mine;
    },
    unregisterTool: function (name) {
      unregister(name);
      if (native && native !== context && typeof native.unregisterTool === "function") { try { native.unregisterTool(name); } catch (_) { /* gone */ } }
    },
    provideContext: function (o) {
      registry = Object.create(null);
      ((o && o.tools) || []).forEach(function (t) { context.registerTool(t); });
      toolsChanged();
    },
    clearContext: function () { registry = Object.create(null); toolsChanged(); },
  };
  try { Object.defineProperty(document, "modelContext", { value: context, configurable: true }); } catch (_) { /* kept the browser's */ }

  function textOf(value) {
    if (value && typeof value === "object" && Array.isArray(value.content)) return value;
    var text = typeof value === "string" ? value : value === undefined ? "" : JSON.stringify(value);
    return { content: [{ type: "text", text: String(text).slice(0, 4000) }] };
  }
  function toolCall(m) {
    var reply = function (body) { try { port.postMessage(Object.assign({ jsonrpc: "2.0", id: m.id }, body)); } catch (_) { /* closed */ } };
    var p = m.params || {};
    var tool = registry[p.name];
    if (!tool) { reply({ error: { code: -32601, message: "not registered: " + p.name } }); return; }
    Promise.resolve().then(function () { return tool.execute(p.arguments || {}, { requestUserInteraction: function (fn) { return fn(); } }); })
      .then(function (out) { reply({ result: textOf(out) }); },
        function (err) { reply({ error: { code: -32000, message: String((err && err.message) || err || "failed").slice(0, 500) } }); });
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
