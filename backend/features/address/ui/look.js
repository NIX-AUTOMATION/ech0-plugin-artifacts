// ECH0's built-in viewer (bridge.serve_viewer): the look of every viewer page.
// Framed (beside the chat, on the Canvas) the page paints no fill of its own
// and keeps the frame's colour scheme, so ECH0's background shows behind the
// file; its text takes the theme ECH0 is in, which the frame's page posts as
// {ech0: "theme", v: 1, theme: "dia" | "noche"} (only from the parent window,
// only those two words). Opened alone it keeps Graphite's paper and the
// system's theme. It runs in <head>, by its hash in the page's CSP, before the
// page is painted.
(function () {
  const root = document.documentElement;
  let framed = true;
  try { framed = window.self !== window.top; } catch (_) { framed = true; }
  if (!framed) return;
  root.setAttribute("data-clear", "");
  addEventListener("message", (e) => {
    const d = e.data;
    if (e.source !== window.parent || !d || d.ech0 !== "theme" || d.v !== 1) return;
    if (d.theme === "dia" || d.theme === "noche") root.setAttribute("data-theme", d.theme);
  });
})();
