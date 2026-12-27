// The built-in viewer's script (S-037), outside the browser: the inline
// script of a Markdown page (bridge.VIEWER_SCRIPT, markdown.js then
// viewer.js, both in the artifacts context's address/ui) over a fake document. It renders #ech0-source's text into
// #ech0-doc with element nodes and text nodes only: only the tags markdown.js
// makes, no attribute at all (so no on* handler and no href), never
// innerHTML, and no fetch (the canvas frame has an opaque origin). The
// escaped source is hidden once the document is rendered; with no source or
// no target the script does nothing. Each row names the mutant it kills.
const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ADDRESS_UI = path.join(__dirname, "../../backend/features/address/ui");
const MARKDOWN = fs.readFileSync(path.join(ADDRESS_UI, "markdown.js"), "utf8");
const VIEWER = fs.readFileSync(path.join(ADDRESS_UI, "viewer.js"), "utf8");
// as bridge.py inlines it
const SCRIPT = MARKDOWN + "\n" + VIEWER;
const ALLOWED = new Set(["p", "strong", "em", "code", "pre", "h4", "h5", "h6", "ul", "ol", "li"]);

let failures = 0;
function row(name, body) {
  try {
    body();
    console.log("ok: " + name);
  } catch (e) {
    failures++;
    console.log("FAIL: " + name + "\n  " + (e && e.stack ? e.stack.split("\n").slice(0, 3).join("\n  ") : e));
  }
}

/** a fake document: every element made, every attribute and markup write recorded */
function world(sourceText, ids = ["ech0-source", "ech0-doc"]) {
  const made = [];
  const writes = [];
  class Node {
    constructor(tag) {
      this.tag = tag;
      this.kids = [];
      this._text = "";
      this.hidden = false;
    }
    append(...nodes) { this.kids.push(...nodes); }
    appendChild(node) { this.kids.push(node); return node; }
    set textContent(v) { this._text = String(v); this.kids = []; }
    get textContent() { return this._text + this.kids.map((k) => k.textContent).join(""); }
    setAttribute(k, v) { writes.push(["setAttribute", k, v]); }
    set innerHTML(v) { writes.push(["innerHTML", v]); }
    set outerHTML(v) { writes.push(["outerHTML", v]); }
    insertAdjacentHTML(where, v) { writes.push(["insertAdjacentHTML", v]); }
  }
  const byId = {};
  for (const id of ids) byId[id] = new Node(id === "ech0-source" ? "pre" : "article");
  if (byId["ech0-source"]) byId["ech0-source"]._text = sourceText;
  const document = {
    createElement: (tag) => { const n = new Node(String(tag).toLowerCase()); made.push(n.tag); return n; },
    createDocumentFragment: () => new Node("#fragment"),
    createTextNode: (text) => { const n = new Node("#text"); n._text = String(text); return n; },
    getElementById: (id) => byId[id] || null,
    querySelector: () => null,
    write: (v) => writes.push(["document.write", v]),
  };
  const calls = [];
  const fetch = (...a) => { calls.push(["fetch", ...a]); return Promise.resolve(); };
  class XMLHttpRequest { constructor() { calls.push(["XMLHttpRequest"]); } }
  new Function("document", "fetch", "XMLHttpRequest", "window", "module", SCRIPT)(
    document, fetch, XMLHttpRequest, {document, fetch}, undefined);
  return {byId, made, writes, calls};
}

const HOSTILE = [
  "# Title", "", "<script>alert(1)</script>", "", '<img src=x onerror="alert(1)">', "",
  "[click](javascript:alert(1))", "", "</pre><script>alert(2)</script>", "",
  "- **bold** item", "1. *em* `code`", "", "```", "<b onclick=x>raw</b>", "```", "",
].join("\n");

row("the document is rendered into #ech0-doc and the source hidden (kills an empty viewer.js)", () => {
  const w = world(HOSTILE);
  const doc = w.byId["ech0-doc"];
  assert(doc.kids.length > 0, "nothing rendered");
  assert.strictEqual(w.byId["ech0-source"].hidden, true);
  assert(doc.textContent.includes("<script>alert(1)</script>"), "the markup stays text");
});

row("only markdown.js's tags are made (kills a renderer that makes a, img or script)", () => {
  const w = world(HOSTILE);
  const odd = w.made.filter((t) => !ALLOWED.has(t));
  assert.deepStrictEqual(odd, []);
  assert(w.made.includes("h4") && w.made.includes("strong") && w.made.includes("pre"), w.made.join(","));
});

row("no attribute, no markup write, no request (kills innerHTML, an on* handler, a fetch)", () => {
  const w = world(HOSTILE);
  assert.deepStrictEqual(w.writes, []);
  assert.deepStrictEqual(w.calls, []);
});

row("no source or no target: nothing happens, nothing throws", () => {
  for (const ids of [["ech0-doc"], ["ech0-source"], []]) {
    const w = world("# x", ids);
    assert.deepStrictEqual(w.made, []);
    assert.deepStrictEqual(w.writes, []);
    if (w.byId["ech0-source"]) assert.strictEqual(w.byId["ech0-source"].hidden, false);
  }
});

row("the sources hold no markup sink and no request by name (viewer.js as raw text, comments included)", () => {
  // markdown.js's own header comment says it never uses innerHTML: its code is read without its // lines
  const markdownCode = MARKDOWN.split("\n").filter((line) => !line.trim().startsWith("//")).join("\n");
  for (const [name, text] of [["markdown.js", markdownCode], ["viewer.js", VIEWER]]) {
    for (const sink of ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "fetch(", "XMLHttpRequest",
      "eval(", "setAttribute", "</script"]) {
      assert(!text.includes(sink), `${name} holds ${sink}`);
    }
  }
});

if (failures) { console.log(`${failures} failure(s)`); process.exit(1); }
console.log("the viewer renders Markdown as nodes only");
