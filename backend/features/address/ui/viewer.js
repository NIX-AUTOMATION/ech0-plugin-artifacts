// ECH0's built-in viewer (bridge.serve_viewer): a Markdown file's page. The
// server escapes the file's text into #ech0-source; this renders it into
// #ech0-doc with markdown.js, element and text nodes only, then hides the
// source. It fetches nothing (the canvas frame has an opaque origin) and
// runs inline after markdown.js, by its hash in the page's CSP.
(function () {
  const source = document.getElementById("ech0-source");
  const doc = document.getElementById("ech0-doc");
  if (!source || !doc) return;
  doc.append(markdown(source.textContent));
  source.hidden = true;
})();
