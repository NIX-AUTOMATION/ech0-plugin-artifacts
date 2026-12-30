/**
 * Artefactos' screen, /v1/artifacts: the panel script the interface (nix-ui's frame) loads while Artifacts runs on
 * this computer, from the ficha's `ui` (Plugin API 4). It registers its screen and its side-menu line, right before
 * the Marketplace's, at its top level (UI 1.1.113 and older drew this screen themselves, so there the frame's own copy
 * shows and these two registrations are refused).
 *
 * Artifacts (design: storybook/stories/pantallas/artifacts.stories.js, frozen 12-nov): one kind of thing — a page, a
 * file or one that runs, all artifacts. Through the contracts only: nix.artifacts (artifacts.list, artifacts.delete,
 * artifacts.reveal, artifacts.pin, artifacts.set_group, artifacts.groups.list/create/rename/delete, apps.list,
 * apps.start, apps.stop, apps.set_mode, apps.reveal) and the client's `publishing` (nix-publish's nix.publish@1:
 * publications.set; desktop_share.get/set and remote_control.get/set, as ech0-client.js routes them), and Computer
 * Screen's nix.screen@1 (live_view.get here; the hands in remote.js) through the client's `call`.
 *
 * The list: rows (or cards), each with its own page drawn small (gr-page-preview, scripts off); Computer Screen first,
 * then Fijados, Grupos and Recientes. The band: cards⇄rows and ⋯ (Solo públicos, Los que corren). The dock: the
 * search bar with «+» beside it (ask your AI, the Tienda, a new group). Each one's ⋯ pins it, moves it to a group,
 * copies its address, shows it in its folder (on this computer) or sends it to the trash. A tap opens it in the
 * Canvas: the artifact on the whole page, with Compartir (who can open it, after ECH0's review), Abrir aparte and ⋯.
 * One that runs has «Cómo corre»: its state, its address and when it starts.
 *
 * Views in the fragment: (none) the list; #grupo/<id> one group; #canvas/<name> one artifact; #app/<name> how one
 * that runs runs; #pantalla Computer Screen: the computer's screen live and «Controlar», the owner's mouse, fingers
 * and keys on it in the whole window (remote.js; the picture streams only while that page is on screen and visible).
 * Beside the chat (surfaces.json, plan-panel-ia step 5) the AI opens it at a place (the list, Computer Screen) and
 * does what it declares, all read-only: «buscar» (the search bar), «grupo» (one group) and «abrir» (one artifact).
 *
 * The joined view (Orbit E6): with Orbit and more than this computer, the list has a filter per computer on top,
 * each artifact says where it lives, and the ones only another computer has follow, read-only (nix.orbit@1
 * view.items). Without Orbit, or with this computer alone, the list is exactly as before.
 */
(function () {
  "use strict";

  const { el, fail, state, roundButton, go, copy, searchBar, moreMenu, say, locale } = window.ech0Shell;
  const api = window.ech0.artifacts;
  const pub = window.ech0.publishing;
  const toast = (o) => window.Graphite.toast(o);
  // Plain words, no tool names (start-r2-05): «la herramienta de ECH0 para crear artifacts» picks artifacts_create.
  const ASK = say("Créame un artefacto de ECH0 con la herramienta de ECH0 para crear artefactos. Que muestre esto: ",
    "Make me an ECH0 artifact with ECH0's tool for making artifacts. It should show this: ");
  const view = { cards: false, filter: new Set(), q: "" };

  const ext = (name) => ((String(name).match(/\.([a-z0-9]+)$/i) || [])[1] || "").toLowerCase();
  const FILE_ICON = { html: "fact", htm: "fact", md: "fact", pdf: "fact", svg: "palette", png: "camera", jpg: "camera", jpeg: "camera", csv: "sheet" };
  const icon = (a) => (a.kind === "folder" ? "folder" : FILE_ICON[ext(a.name)] || "fact");
  const title = (a) => a.title || a.name;
  const where = (a) => a.remote_url || a.address || "";
  // The file manager opens on this computer only (the contract refuses it from the tunnel).
  const here = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
  // «Mostrar en la carpeta» needs this computer's own panel and a desktop to open the folder on: a server (ECH0
  // installed with the line, no screen) has none (ech0.system capabilities.get `desktop`), so it is not offered there.
  let desktopHere = true;
  const revealable = () => here && desktopHere;
  const edited = (secs) => {
    const d = new Date((secs || 0) * 1000);
    if (d.toDateString() === new Date().toDateString()) return say("Editado hoy, ", "Edited today, ") + d.toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
    return say("Editado el ", "Edited ") + d.toLocaleDateString(locale(), { day: "numeric", month: "short" });
  };
  // Search by title or file name, ignoring case and accents.
  const plain = (t) => String(t || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  const matches = (a) => !view.q || plain(`${a.title || ""} ${a.name}`).includes(plain(view.q));
  // The page drawn small: a folder artifact's entry file or a loose page, as the panel serves it (sandboxed); a
  // picture as it is; anything else its icon. Never its scripts (gr-page-preview's default): a thumbnail is no view.
  const PAGE = new Set(["html", "htm"]), PICTURE = new Set(["png", "jpg", "jpeg", "gif", "webp", "svg"]);
  const fileUrl = (a) => `/artifacts/${encodeURIComponent(a.name)}`;
  const isPage = (a) => !!a && a.viewable !== false && (a.kind === "folder" || PAGE.has(ext(a.name)));
  const count = (n) => (n === 1 ? say(`${n} artefacto`, `${n} artifact`) : say(`${n} artefactos`, `${n} artifacts`));
  const groups = { list: [] };
  const running = { list: [] };
  // An artifact that runs (its manifest has a runtime) is in apps.list under its name: joined here.
  const runsAs = (a) => running.list.find((x) => x.name === a.name) || null;
  const runWord = (x) => (x.running ? say("Corriendo", "Running") : x.exit_code ? say("Falló", "Failed") : say("Detenido", "Stopped"));
  // A row's page drawn small: 132 px wide, not Graphite's 200, so a row is not a tall card beside the chat (Hector, 28-dec).
  const ROW_THUMB = "--preview-row-thumb:132px";
  const smallIcon = (name) => el("gr-icon", { name, style: "--gr-icon-size:14px;vertical-align:-2px;margin-right:6px" });

  // ── the joined view: one list, a filter per computer (Orbit E6, nix.orbit@1 view.items) ─────────────────────────
  // The same block in artifacts/ui/screen.js and nix-marketplace/ui/tienda.js (a test keeps the two equal). Without
  // Orbit, with one computer and nothing shared, or when Orbit cannot answer, `joined.on()` is false and the screen is
  // exactly as it was. Names and titles come from other computers and other people: they are only ever text.
  const joined = (() => {
    const ALL = "";
    let model = null, key = "", device = ALL;
    const text = (v) => (typeof v === "string" ? v.trim().slice(0, 120) : "");
    /** Whether a provider of nix.orbit@1 is here and answers view.items (nix.host contracts.list): an older Orbit, or
     *  none, is never asked. */
    async function offered() {
      if (!window.ech0 || typeof window.ech0.contracts !== "function" || typeof window.ech0.call !== "function") return false;
      try {
        const listed = await window.ech0.contracts();
        return ((listed && listed.contracts) || []).some((c) => c && c.name === "nix.orbit" && c.version === 1
          && (c.operations || []).some((o) => o && o.name === "view.items"));
      } catch (_) { return false; }
    }
    /** The answer, checked: this computer first, then the person's other computers, then the shared ones; null when
     *  there is nothing to join (no device marked here, or this computer alone). */
    function shape(answer) {
      const devices = [];
      for (const d of (answer && Array.isArray(answer.devices) ? answer.devices : [])) {
        if (!d || typeof d.device !== "string" || !d.device || devices.some((x) => x.id === d.device)) continue;
        const shared = d.relation === "shared";
        const items = new Map();
        for (const i of Array.isArray(d.items) ? d.items : []) {
          if (i && typeof i.id === "string" && i.id && !items.has(i.id)) items.set(i.id, { id: i.id, title: text(i.title) });
        }
        devices.push({ id: d.device, name: text(d.name) || say("Sin nombre", "No name"), shared, here: d.here === true && !shared,
          on: d.here === true || d.on === true, unavailable: d.state !== "live" && d.state !== "last_known",
          owner: shared ? text(d.owner_name) : "", items });
      }
      const here = devices.find((d) => d.here);
      if (!here || devices.length < 2) return null;
      return [here, ...devices.filter((d) => !d.here && !d.shared), ...devices.filter((d) => d.shared)];
    }
    const chosen = () => (model && model.find((d) => d.id === device)) || null;
    // A shared computer's chip says it is shared; an item on it says whose it is («Casa · Ana»).
    const chipWords = (d) => (d.shared ? `${d.name} · ${say("compartida", "shared")}` : d.name);
    const ownerWords = (d) => (d.shared ? `${d.name} · ${d.owner || say("compartida", "shared")}` : d.name);
    return {
      on: () => !!model,
      /** What the joined view stands at now. One model serves every drawing of the screen, and nix-ui's shell may draw
       *  a screen twice at once (a live change while it loads: the second drawing is the one left on the page). So a
       *  drawing keeps the key it drew with (`joined.key()` when it paints) and, after its `load`, paints again when
       *  the key is no longer that one, whichever drawing's load answered first. */
      key: () => key,
      /** Asks Orbit again; what it answers is what every drawing of the screen draws from. */
      async load(set) {
        let next = null;
        if (await offered()) {
          try { next = shape(await window.ech0.call("nix.orbit", 1, "view.items", { set })); } catch (_) { next = null; }
        }
        const nextKey = next ? JSON.stringify(next.map((d) => [d.id, d.name, d.shared, d.on, d.unavailable, d.owner, [...d.items.values()]])) : "";
        if (nextKey === key) return;
        model = next; key = nextKey;
        if (!chosen()) device = ALL;
      },
      /** The filter: «Todas» first, then each computer; a computer that is off has a grey dot. One at a time. */
      filter(repaint) {
        const chip = (value, words, dot) => el("gr-chip", { value, pressed: device === value, dot }, words);
        const row = el("gr-stack", { direction: "row", gap: "8", wrap: true, role: "group", "aria-label": say("Computadoras", "Computers") },
          chip(ALL, say("Todas", "All"), null), ...model.map((d) => chip(d.id, chipWords(d), d.on ? "live" : "idle")));
        row.addEventListener("change", (e) => {
          const target = e.target && typeof e.target.getAttribute === "function" ? e.target : null;
          if (!target || target.localName !== "gr-chip") return;
          device = target.getAttribute("value") || ALL;
          repaint();
        });
        return row;
      },
      /** Whether the filter is on another computer (not «Todas», not this one). */
      elsewhereChosen: () => !!chosen() && !chosen().here,
      /** Whether this computer's own item shows under the filter. */
      shows: (id) => !chosen() || chosen().here || chosen().items.has(id),
      /** Where an item of this computer lives: «En todas» when each of the person's computers (two or more) has it,
       *  else the computers that have it. */
      where(id) {
        const own = model.filter((d) => !d.shared);
        if (own.length > 1 && own.every((d) => d.here || d.items.has(id))) return [say("En todas", "On all")];
        return model.filter((d) => d.here || d.items.has(id)).map(ownerWords);
      },
      /** The items this computer does not have, under the filter, in groups with a plain title: the chosen computer's
       *  own name; under «Todas», «En tus otras computadoras», then each shared computer as its items say it. Each
       *  item: {id, title, where}. */
      away(localIds, keep = () => true) {
        const pick = chosen();
        if (pick && pick.here) return [];
        const groups = pick ? [[pick.name, [pick]]]
          : [[say("En tus otras computadoras", "On your other computers"), model.filter((d) => !d.here && !d.shared)],
            ...model.filter((d) => d.shared).map((d) => [ownerWords(d), [d]])];
        const out = [];
        for (const [heading, devices] of groups) {
          const items = new Map();
          for (const d of devices) {
            for (const i of d.items.values()) {
              if (localIds.has(i.id)) continue;
              const seen = items.get(i.id) || { id: i.id, title: "", where: [] };
              seen.title = seen.title || i.title;
              seen.where.push(ownerWords(d));
              items.set(i.id, seen);
            }
          }
          const shown = [...items.values()].map((x) => ({ ...x, title: x.title || say("Sin título", "Untitled") })).filter(keep);
          if (shown.length) out.push({ heading, items: shown });
        }
        return out;
      },
      /** A filter with nothing in it: only a centred title. */
      empty() {
        const d = chosen();
        if (d && d.unavailable) return state("empty", say(`No se puede ver ${d.name} ahora`, `${d.name} cannot be seen now`));
        return state("empty", d ? say(`Nada en ${d.name}`, `Nothing on ${d.name}`) : say("Nada que mostrar", "Nothing to show"));
      },
    };
  })();
  // ── end of the joined view ─────────────────────────────────────────────────────────────────────────────────────

  /** Where an artifact of this computer lives: a gr-chip static each, in the row's quiet lines (Graphite's `sub`). */
  const localLabel = (a) => el("span", { slot: "sub" }, ...joined.where(a.name).map((w) => el("gr-chip", { static: true }, w)));
  /** An artifact only another computer has: read-only and grey, with where it lives; no ›, no action, no preview (its
   *  content never leaves that computer). A gr-row until Graphite's gr-preview-row has `disabled`, then that. */
  const elsewhereItem = (x) => el("gr-row", { disabled: true }, x.title, ...x.where.map((w) => el("gr-chip", { static: true, slot: "meta" }, w)));

  // «Abrir junto al chat» (2.5.0): where the frame has a side region (nix-ui 2.7.0) and Chat's screen is here (agent
  // 2.9.0), an artifact opens in the artifacts' panel beside the chat (/v1/chat#panel/<name>). Without them, as before.
  const besideChat = () => !!(window.ech0Shell.side && typeof window.ech0Shell.has === "function" && window.ech0Shell.has("chat"));
  const besideItem = () => el("gr-menu-item", { value: "junto" }, el("gr-icon", { slot: "start", name: "sidebar" }), say("Abrir junto al chat", "Open beside the chat"));

  /** One artifact's ⋯ (the clear menu): only what the contracts do. */
  function menu(a, repaint) {
    const items = [besideChat() ? besideItem() : null, el("gr-menu-item", { value: "fijar" }, el("gr-icon", { slot: "start", name: "pin" }), a.pinned ? say("Quitar de fijados", "Unpin") : say("Fijar arriba", "Pin to the top")),
      el("gr-menu-item", { value: "mover" }, el("gr-icon", { slot: "start", name: "move" }), a.group ? say("Cambiar de grupo…", "Change group…") : say("Mover a un grupo…", "Move to a group…"))].filter(Boolean);
    if (a.kind === "folder" && where(a)) items.push(el("gr-menu-item", { value: "enlace" }, el("gr-icon", { slot: "start", name: "link" }), say("Copiar la dirección", "Copy the address")));
    if (revealable()) items.push(el("gr-menu-item", { value: "carpeta" }, el("gr-icon", { slot: "start", name: "folder" }), say("Mostrar en la carpeta", "Show in the folder")));
    items.push(el("gr-menu-separator"), el("gr-menu-item", { value: "borrar", danger: true }, el("gr-icon", { slot: "start", name: "trash" }), say("Borrar", "Delete")));
    const m = el("gr-menu", { clear: true, placement: "bottom-end", label: say(`Acciones de ${title(a)}`, `Actions for ${title(a)}`) },
      el("gr-button", { slot: "trigger", variant: "text", shape: "circle", "aria-label": say(`Acciones de ${title(a)}`, `Actions for ${title(a)}`) }, "⋯"), ...items);
    m.addEventListener("click", (e) => e.stopPropagation());
    m.addEventListener("gr-select", (e) => act(e.detail.value, a, repaint));
    return m;
  }

  async function act(what, a, repaint) {
    if (what === "junto") return go("/v1/chat#panel/" + encodeURIComponent(a.name));
    if (what === "fijar") {
      try { await api.pin({ name: a.name, pinned: !a.pinned }); toast({ message: a.pinned ? say("Ya no está fijado", "No longer pinned") : say("Fijado arriba", "Pinned to the top"), tone: "good" }); } catch (e) { fail(e); }
      return repaint();
    }
    if (what === "mover") return moveTo(a, repaint);
    if (what === "enlace") return copy(where(a), say("Dirección", "Address"));
    if (what === "carpeta") { try { await api.reveal({ name: a.name }); } catch (e) { fail(e); } return; }
    if (what === "borrar") {
      const ask = el("gr-alert-dialog", { open: true, danger: true, label: say(`¿Borrar «${title(a)}»?`, `Delete “${title(a)}”?`), "confirm-label": say("Borrar", "Delete") },
        say("Se va a la papelera de esta computadora. Si era público, deja de serlo.", "It goes to this computer's trash. If it was public, it stops being so."));
      ask.addEventListener("gr-confirm", async () => {
        ask.remove();
        try { await api.remove({ name: a.name }); toast({ message: say("Borrado", "Deleted") }); } catch (err) { fail(err); }
        repaint();
      });
      ask.addEventListener("gr-cancel", () => ask.remove());
      document.body.append(ask);
    }
  }

  /** Who sees it (and whether it is in the Canvas), then its run state with when it changed. */
  const lines = (a) => {
    const x = runsAs(a);
    return [[smallIcon(a.public ? "globe" : "lock"), (a.public ? say("Público", "Public") : say("Solo tú", "Only you")) + (a.presenting ? say(" · En el Canvas", " · In the Canvas") : "")],
      [(x ? `${runWord(x)} · ` : "") + edited(a.modified)]];
  };
  const openIt = (a) => go("#canvas/" + encodeURIComponent(a.name));

  function card(a, repaint) {
    const c = el("gr-card", { interactive: true, heading: title(a), description: [a.public ? say("Público", "Public") : "", runsAs(a) ? runWord(runsAs(a)) : "", edited(a.modified),
      ...(joined.on() ? joined.where(a.name) : [])].filter(Boolean).join(" · ") },
      el("gr-page-preview", { slot: "media", class: "s-preview", icon: icon(a), src: isPage(a) ? fileUrl(a) : null, label: title(a) },
        PICTURE.has(ext(a.name)) ? el("img", { alt: "", src: fileUrl(a), loading: "lazy" }) : null),
      el("span", { slot: "action" }, menu(a, repaint)));
    c.addEventListener("click", () => openIt(a));
    return c;
  }

  // A row, the same on a phone and a desktop: its page drawn small, who sees it and when it changed.
  function row(a, repaint) {
    const r = el("gr-preview-row", { interactive: true, style: ROW_THUMB, heading: title(a), icon: icon(a), src: isPage(a) ? fileUrl(a) : null },
      PICTURE.has(ext(a.name)) ? el("img", { slot: "preview", alt: "", src: fileUrl(a), loading: "lazy" }) : null,
      ...lines(a).map((parts) => el("span", { slot: "sub" }, ...parts)),
      joined.on() ? localLabel(a) : null,
      el("span", { slot: "end" }, menu(a, repaint)));
    r.addEventListener("click", () => openIt(a));
    return r;
  }

  /** Computer Screen comes first, always (canvas.js `:pantalla`): this computer's screen live, not a file; private
   *  unless you share it. */
  function screenItem(shared) {
    const sub = [[smallIcon(shared ? "globe" : "lock"), shared ? say("Compartida con el enlace", "Shared with the link") : say("Privada", "Private")], [say("Tu computadora, en vivo · viene con ECH0", "Your computer, live · comes with ECH0")]];
    const item = view.cards
      ? el("div", { class: "s-cards" }, el("gr-card", { interactive: true, heading: "Computer Screen", description: sub.map((p) => p[p.length - 1]).reverse().join(" · ") },
        el("gr-page-preview", { slot: "media", class: "s-preview", icon: "app", label: "Computer Screen" })))
      : el("gr-preview-row", { interactive: true, style: ROW_THUMB, heading: "Computer Screen", icon: "app" }, ...sub.map((parts) => el("span", { slot: "sub" }, ...parts)));
    item.addEventListener("click", () => go("#pantalla"));
    return item;
  }

  // ── groups: the owner's folders, metadata only ────────────────────────────
  function named(heading, label, value, done) {
    // One name (a new group, or a group's new name): the contract checks it and says what is wrong.
    const field = el("gr-field", { label, "label-mode": "label", value: value || "", maxlength: "60", required: true, placeholder: say("Tienda, Clientes, Finanzas…", "Shop, Clients, Finance…") });
    const dialog = el("gr-dialog", { open: true, label: heading }, field,
      el("gr-button", { slot: "footer", variant: "text", onclick: () => dialog.remove() }, say("Cancelar", "Cancel")),
      el("gr-button", { slot: "footer", variant: "primary", onclick: async () => {
        try { await done((field.value || "").trim()); dialog.remove(); } catch (e) { fail(e); }
      } }, say("Guardar", "Save")));
    dialog.addEventListener("gr-close", () => dialog.remove());
    document.body.append(dialog);
  }

  const newGroup = (then) => named(say("Nuevo grupo", "New group"), say("Nombre del grupo", "Group name"), "", async (name) => {
    const made = await api.createGroup({ name });
    toast({ message: say(`Grupo «${made.name}» creado`, `Group “${made.name}” made`), tone: "good" });
    if (then) await then(made);
  });

  function moveTo(a, repaint) {
    // A radio list: each group, «Sin grupo» when it is in one, and «Nuevo grupo» (it asks the name, then moves it there).
    const choices = el("gr-radio-group", { label: say(`Mover «${title(a)}» a`, `Move “${title(a)}” to`), value: a.group || "" },
      ...groups.list.map((g) => el("gr-radio", { value: g.id, description: count(g.count) }, g.name)),
      a.group ? el("gr-radio", { value: "" }, say("Sin grupo", "No group")) : null,
      el("gr-radio", { value: "+" }, say("Nuevo grupo…", "New group…")));
    const dialog = el("gr-dialog", { open: true, label: say("Mover a un grupo", "Move to a group") }, choices,
      el("gr-button", { slot: "footer", variant: "text", onclick: () => dialog.remove() }, say("Cancelar", "Cancel")),
      el("gr-button", { slot: "footer", variant: "primary", onclick: async () => {
        const v = choices.value || "";
        dialog.remove();
        const put = async (id) => {
          await api.setGroup({ name: a.name, group: id || null });
          toast({ message: id ? say("En", "In") + ` «${(groups.list.find((g) => g.id === id) || { name: say("el grupo nuevo", "the new group") }).name}»` : say("Sin grupo", "No group"), tone: "good" });
          repaint();
        };
        if (v === "+") return newGroup((made) => put(made.id));
        if (v === (a.group || "")) return;
        try { await put(v); } catch (e) { fail(e); }
      } }, say("Mover", "Move")));
    dialog.addEventListener("gr-close", () => dialog.remove());
    document.body.append(dialog);
  }

  // A group in the list: its first artifact's page drawn small, how many it holds and when one last changed.
  function groupItem(g, members) {
    const last = members.reduce((m, a) => Math.max(m, a.modified || 0), 0);
    const first = members.find(isPage) || members[0];
    const item = view.cards
      ? el("gr-card", { interactive: true, heading: g.name, description: say("Grupo", "Group") + ` · ${count(members.length)}` },
        el("gr-page-preview", { slot: "media", class: "s-preview", icon: "folder", src: isPage(first) ? fileUrl(first) : null, label: g.name }))
      : el("gr-preview-row", { interactive: true, style: ROW_THUMB, heading: g.name, icon: "folder", src: isPage(first) ? fileUrl(first) : null },
        el("span", { slot: "sub" }, smallIcon("folder"), say("Grupo", "Group") + ` · ${count(members.length)}`),
        el("span", { slot: "sub" }, last ? edited(last) : say("Vacío", "Empty")));
    item.addEventListener("click", () => go("#grupo/" + encodeURIComponent(g.id)));
    return item;
  }

  const gallery = (rows, repaint) => (view.cards ? el("div", { class: "s-cards" }, ...rows.map((a) => card(a, repaint)))
    : el("gr-stack", { gap: "12" }, ...rows.map((a) => row(a, repaint))));
  const section = (heading, n, body) => el("gr-stack", { gap: "12" }, el("gr-section-title", { count: String(n) }, heading), body);

  /** The band: cards⇄rows · ⋯ (the filters). The dock: the search bar with «+» beside it. */
  function band(frame, repaint) {
    const toggle = roundButton({ icon: view.cards ? "list" : "all", label: view.cards ? say("Ver como lista", "View as a list") : say("Ver como tarjetas", "View as cards"), placement: "bottom",
      // go("#") did nothing on the list itself (already at «#»): it draws again in place now (Hector, 2-dec).
      onclick: () => {
        view.cards = !view.cards;
        const words = view.cards ? say("Ver como lista", "View as a list") : say("Ver como tarjetas", "View as cards");
        const icon = toggle.querySelector("gr-icon");
        if (icon) { icon.setAttribute("name", view.cards ? "list" : "all"); icon.setAttribute("label", words); }
        const button = toggle.matches("gr-button") ? toggle : toggle.querySelector("gr-button");
        if (button) button.setAttribute("aria-label", words);
        const tip = toggle.matches("gr-tooltip") ? toggle : toggle.querySelector("gr-tooltip");
        if (tip) tip.setAttribute("content", words);
        repaint(false);
      } });
    const more = moreMenu([el("gr-menu-label", {}, say("Mostrar", "Show")),
      el("gr-menu-item", { type: "checkbox", value: "publicos", checked: view.filter.has("publicos") }, el("gr-icon", { slot: "start", name: "globe" }), say("Solo públicos", "Only public ones")),
      el("gr-menu-item", { type: "checkbox", value: "corren", checked: view.filter.has("corren") }, el("gr-icon", { slot: "start", name: "activity" }), say("Los que corren", "The ones running"))],
    (v) => { if (!v) return; if (view.filter.has(v)) view.filter.delete(v); else view.filter.add(v); repaint(false); });
    const group = el("gr-button-group", { framed: true, label: say("Artefactos", "Artifacts") }, toggle, more);
    frame.end.append(group);
    const bar = searchBar({ label: say("Buscar un artefacto", "Search for an artifact"), value: view.q,
      onInput: (q) => { view.q = q; repaint(false); }, onSearch: (q) => { view.q = q; repaint(false); }, onClear: () => { view.q = ""; repaint(false); },
      add: { label: say("Crear", "Make"), onSelect: (v) => {
        if (v === "tienda") return go("/v1/tienda");
        if (v === "grupo") return newGroup(() => repaint());
        copy(ASK, say("La petición", "The request"));
      }, items: [el("gr-menu-item", { value: "ia" }, el("gr-icon", { slot: "start", name: "copy" }), say("Pedírselo a tu IA", "Ask your AI for it")),
        el("gr-menu-item", { value: "tienda" }, el("gr-icon", { slot: "start", name: "search" }), say("Buscar en el Marketplace", "Search the Marketplace")),
        el("gr-menu-separator"),
        el("gr-menu-item", { value: "grupo" }, el("gr-icon", { slot: "start", name: "folder" }), say("Nuevo grupo", "New group"))] } });
    frame.dock.append(bar);
    return [group, bar];
  }

  async function viewList(frame) {
    const hero = el("gr-hero", { heading: say("Artefactos", "Artifacts") });
    const list = el("div", {}, state("loading"));
    // No hero (Hector, 2-dec: «elimina Artifacts · 2 artifacts»): the band already says «Artifacts».
    frame.page.append(el("div", { style: "padding-top:24px" }, list));
    // screen: whether this computer has Computer Screen (false off a Mac: no screen to show or control).
    // drawnKey: the joined view's key this drawing last painted with (joined.key).
    let rows = [], shared = false, screen = true, drawnKey = null;
    async function repaint(reload = true) {
      if (reload) {
        screen = await hasScreen();
        const [arts, apps, made, share] = await Promise.all([api.list(), api.apps(), api.groups(), screen ? pub.desktopShare().catch(() => null) : null]);
        rows = arts; running.list = apps; groups.list = made; shared = !!(share && share.public_url);
        // In words when there is none; the public ones only when there are (start-r3-03).
        const open = rows.filter((a) => a.public).length;
        hero.setAttribute("lead", !rows.length ? say("Lo que hace tu IA: páginas, hojas y apps", "What your AI makes: pages, sheets and apps")
          : [count(rows.length), open ? say(`${open} ${open === 1 ? "público" : "públicos"}`, `${open} public`) : ""].filter(Boolean).join(" · "));
        // The joined view comes after this computer's own list, never before it: a slow Orbit delays nothing here.
        joined.load("artifacts").then(() => { if (joined.key() !== drawnKey) repaint(false).catch(fail); }, () => {});
      }
      drawnKey = joined.key();
      const again = () => repaint().catch(fail);
      const them = rows.filter(matches).filter((a) => !view.filter.has("publicos") || a.public).filter((a) => !view.filter.has("corren") || runsAs(a));
      const filtered = view.filter.size > 0;
      const parts = [];
      if (view.q) {
        // Searching: the groups whose name matches come first, with all their artifacts; then every match.
        const hits = groups.list.filter((g) => plain(g.name).includes(plain(view.q))).map((g) => [g, rows.filter((a) => a.group === g.id)]).filter(([, m]) => m.length);
        if (hits.length) parts.push(section(say("Grupos", "Groups"), hits.length, view.cards ? el("div", { class: "s-cards" }, ...hits.map(([g, m]) => groupItem(g, m)))
          : el("gr-stack", { gap: "12" }, ...hits.map(([g, m]) => groupItem(g, m)))));
        if (them.length) parts.push(section(say("Artefactos", "Artifacts"), them.length, gallery(them, again)));
        if (!parts.length) parts.push(state("empty", say(`Nada con «${view.q}»`, `Nothing with “${view.q}”`), say("Prueba con otra palabra del título.", "Try another word from the title.")));
      } else {
        // Without a screen (off a Mac), the line that says Computer Screen is not on this computer stands where it
        // would be, above what there is; with nothing made yet the empty state alone says what to do, one message.
        // Without Computer Screen here, nothing is said about it (Hector, 2-dec: no lines of explanation).
        if (!filtered && screen) parts.push(screenItem(shared));
        // Pinned on top (also when it sits in a group); then the groups; then what is in no group and not pinned.
        const pinned = them.filter((a) => a.pinned);
        if (pinned.length) parts.push(section(say("Fijados", "Pinned"), pinned.length, gallery(pinned, again)));
        const withMembers = groups.list.map((g) => [g, them.filter((a) => a.group === g.id)]).filter(([, m]) => m.length || !filtered);
        if (withMembers.length && !filtered) {
          parts.push(section(say("Grupos", "Groups"), withMembers.length, view.cards ? el("div", { class: "s-cards" }, ...withMembers.map(([g, m]) => groupItem(g, m)))
            : el("gr-stack", { gap: "12" }, ...withMembers.map(([g, m]) => groupItem(g, m)))));
        }
        // With a filter on, the groups step aside and every match shows, grouped or not.
        const rest = filtered ? them.filter((a) => !a.pinned) : them.filter((a) => !a.pinned && !a.group);
        if (rest.length) parts.push(section(say("Recientes", "Recent"), rest.length, gallery(rest, again)));
        else if (!them.length) parts.push(state("empty", rows.length ? say("Nada con este filtro", "Nothing with this filter") : say("Tu IA todavía no hizo ninguno", "Your AI has not made one yet"),
          rows.length ? say("Quita un filtro para ver el resto.", "Remove a filter to see the rest.") : screen ? say("Pídele uno: aparece aquí, debajo de Computer Screen.", "Ask it for one: it shows up here, under Computer Screen.") : say("Pídele uno: aparece aquí.", "Ask it for one: it shows up here.")));
      }
      if (joined.on()) {
        // The joined view: the filter on top; on another computer, what this one shares with it and what only it has;
        // under «Todas», what only the other computers have, after this computer's own.
        const groups = filtered ? [] : joined.away(new Set(rows.map((a) => a.name)), (x) => !view.q || plain(x.title).includes(plain(view.q)));
        const away = groups.map((g) => section(g.heading, g.items.length, el("gr-stack", { gap: "12" }, ...g.items.map(elsewhereItem))));
        if (joined.elsewhereChosen()) {
          const both = them.filter((a) => joined.shows(a.name));
          parts.length = 0;
          if (both.length) parts.push(gallery(both, again));
          parts.push(...away);
          if (!parts.length) parts.push(joined.empty());
        } else parts.push(...away);
        parts.unshift(joined.filter(() => repaint(false).catch(fail)));
      }
      list.replaceChildren(el("gr-stack", { gap: "40" }, ...parts));
    }
    const chrome = band(frame, (reload) => repaint(reload).catch(fail));
    try {
      await repaint();
    } catch (e) {
      // Artefactos (the NIX plugin that provides nix.artifacts, plan M4.2) is removed, held or stopped: one plain line
      // where the list was, never an error; what it made stays on this computer. No search, «+» or filters over it.
      if (e && e.status === 503) {
        list.replaceChildren(gone());
        for (const part of chrome) part.remove();
      } else throw e;
    }
  }

  /** Without Artefactos: what stays, and how to get it back (Plugins › «De NIX» › «Volver a instalar»). */
  const gone = () => el("gr-stack", { gap: "16", align: "center" },
    state("empty", say("Artefactos no está instalado", "Artifacts is not installed"),
      say("Tus artefactos se quedan en tu computadora; para crearlos y editarlos, vuelve a instalar Artefactos.",
        "Your artifacts stay on your computer; to make and change them, install Artifacts again.")),
    el("gr-button", { variant: "ghost", onclick: () => go("/v1/plugins") }, say("Ir a Plugins", "Go to Plugins")));

  async function viewGroup(frame, id) {
    frame.back = "#";
    frame.backLabel = say("Artefactos", "Artifacts");
    const hero = el("gr-hero", { heading: say("Grupo", "Group") });
    const body = el("div", {}, state("loading"));
    frame.page.append(el("gr-stack", { gap: "40" }, hero, body));
    let current = null;
    const actions = el("gr-menu", { clear: true, placement: "bottom-end", label: say("Acciones del grupo", "Group actions") },
      el("gr-tooltip", { slot: "trigger", content: say("Acciones del grupo", "Group actions"), placement: "bottom" },
        el("gr-button", { variant: "text", shape: "circle", "aria-label": say("Acciones del grupo", "Group actions") }, "⋯")),
      el("gr-menu-item", { value: "renombrar" }, el("gr-icon", { slot: "start", name: "edit" }), say("Renombrar", "Rename")),
      el("gr-menu-separator"),
      el("gr-menu-item", { value: "borrar", danger: true }, el("gr-icon", { slot: "start", name: "trash" }), say("Borrar el grupo", "Delete the group")));
    actions.addEventListener("gr-select", (e) => {
      if (!current) return;
      if (e.detail.value === "renombrar") {
        return named(say("Renombrar el grupo", "Rename the group"), say("Nombre del grupo", "Group name"), current.name, async (name) => {
          await api.renameGroup({ id, name });
          toast({ message: say("Grupo renombrado", "Group renamed"), tone: "good" });
          paint().catch(fail);
        });
      }
      const ask = el("gr-alert-dialog", { open: true, danger: true, label: say(`¿Borrar el grupo «${current.name}»?`, `Delete the group “${current.name}”?`), "confirm-label": say("Borrar el grupo", "Delete the group") },
        say("Sus artefactos no se borran: vuelven a Recientes, sin grupo.", "Its artifacts are not deleted: they go back to Recent, with no group."));
      ask.addEventListener("gr-confirm", async () => {
        ask.remove();
        try { await api.deleteGroup({ id }); toast({ message: say("Grupo borrado", "Group deleted") }); go("#"); } catch (err) { fail(err); }
      });
      ask.addEventListener("gr-cancel", () => ask.remove());
      document.body.append(ask);
    });
    frame.end.append(el("gr-button-group", { framed: true, label: say("Grupo", "Group") }, actions));
    async function paint() {
      const [arts, made, apps] = await Promise.all([api.list(), api.groups(), api.apps()]);
      groups.list = made; running.list = apps;
      current = made.find((g) => g.id === id) || null;
      if (!current) { hero.setAttribute("heading", say("Grupo", "Group")); body.replaceChildren(state("empty", say("No existe ese grupo", "That group does not exist"), say("Puede que lo hayan borrado.", "It may have been deleted."))); return; }
      const members = arts.filter((a) => a.group === id);
      frame.title = current.name;
      hero.setAttribute("heading", current.name);
      hero.setAttribute("lead", say(`${count(members.length)} · borrar el grupo no borra sus artefactos`, `${count(members.length)} · deleting the group does not delete its artifacts`));
      const again = () => paint().catch(fail);
      body.replaceChildren(members.length ? gallery(members, again)
        : state("empty", say("Este grupo está vacío", "This group is empty"), say("Mueve un artefacto aquí desde su ⋯ › Mover a un grupo.", "Move an artifact here from its ⋯ › Move to a group.")));
    }
    await paint();
  }

  // ── the Canvas: one artifact on the whole page ─────────────────────────────
  // Where the frame loads it: on this computer a folder artifact at its own (loopback) address, else the panel's
  // /artifacts/<name>; away from it, its remote_url (its public address, or the owner's hand-off), as the old canvas.
  const canvasUrl = (a) => (!here && a.kind === "folder" && a.remote_url) || (here && a.kind === "folder" && a.address) || fileUrl(a);
  // The frame's sandbox gets allow-same-origin only for a remote_url (away from this computer) on another origin, or
  // the owner's hand-off (exactly /ech0/handoff): there the artifact keeps its own web origin, as canvas.js
  // setOwnOrigin. A page on the panel's own origin, and anything on this computer, never gets it.
  function sandboxFor(url) {
    const base = "allow-scripts allow-forms allow-popups allow-downloads allow-modals";
    if (!url) return base; // on this computer (its loopback address or /artifacts), as the old canvas: never
    try {
      const target = new URL(url, location.origin);
      if (target.origin !== location.origin || target.pathname === "/ech0/handoff") return base + " allow-same-origin";
    } catch (e) { console.warn("ech0 shell: canvas address not read", e); }
    return base;
  }

  /** «Compartir»: who can open it (publications.set: only you, or anyone with the link once ECH0's review passes),
   *  its address and «Copiar el enlace»; if the review kept it private, what it found. A clear card under the band's
   *  icon (the shell cuts it out of the page, gr-dim). */
  function shareCard(a, repaint) {
    const folder = a.kind === "folder";
    const findings = !a.public && a.scan && Array.isArray(a.scan.findings) ? a.scan.findings : [];
    const pick = el("gr-select", { "aria-label": say("Quién puede abrirlo", "Who can open it"), value: a.public ? "publico" : "privado", style: "flex:1" },
      el("option", { value: "privado" }, say("Solo tú", "Only you")), el("option", { value: "publico" }, say("Cualquiera con el enlace", "Anyone with the link")));
    pick.addEventListener("change", async () => {
      const on = pick.value === "publico";
      try {
        // A loose file becomes an artifact of its own on this click, then goes public (Hector, 21-dec: «siempre
        // quiero que esté disponible para compartir»): artifacts.fold, the owner's click; its Canvas opens by its new
        // name. With files it uses copied in beside it, ECH0 says which and the next pick publishes them too.
        if (on && !folder) {
          const folded = await window.ech0.call("nix.artifacts", 1, "artifacts.fold", { name: a.name });
          const copied = Array.isArray(folded.siblings) ? folded.siblings : [];
          if (copied.length) {
            toast({ message: say(`Lo hice artefacto y copié con él ${copied.length === 1 ? "1 archivo que usa" : `${copied.length} archivos que usa`}: ${copied.slice(0, 3).join(", ")}${copied.length > 3 ? "…" : ""}. Elige «Cualquiera con el enlace» para publicarlo todo.`,
              `Made it an artifact and copied ${copied.length === 1 ? "1 file it uses" : `${copied.length} files it uses`} with it: ${copied.slice(0, 3).join(", ")}${copied.length > 3 ? "…" : ""}. Choose «Anyone with the link» to publish it all.`) });
          } else {
            await pub.set({ name: folded.name, on });
            toast({ message: say("Publicado", "Published"), tone: "good" });
          }
          go("#canvas/" + encodeURIComponent(folded.name));
          return;
        }
        await pub.set({ name: a.name, on });
        toast({ message: on ? say("Publicado", "Published") : say("Ya no es público", "No longer public"), tone: "good" });
      } catch (e) { fail(e); }
      // Redrawn in place with what ECH0 says now (Hector, 2-dec: it said «Only you can open this link» while public).
      try { const now = (await api.list()).find((x) => x.name === a.name); if (now) { card.replaceWith(shareCard(now, repaint)); return; } }
      catch (e) { console.warn("ech0 shell: share card not refreshed", e); }
      repaint();
    });
    // Public: the address anyone opens (public_address), never the owner's hand-off that asks to sign in.
    const address = (a.public && a.public_address) || where(a) || location.origin + fileUrl(a);
    const card = el("gr-stack", { gap: "20", class: "s-share" },
      el("strong", { class: "s-share-t" }, title(a)),
      el("gr-stack", { gap: "8" }, el("span", { class: "s-share-l" }, say("Acceso general", "General access")),
        el("gr-stack", { direction: "row", gap: "12", align: "center" }, el("span", { class: "s-share-i" }, el("gr-icon", { name: a.public ? "globe" : "lock" })), pick)),
      findings.length ? el("gr-alert", { tone: "bad", heading: say("ECH0 lo dejó privado", "ECH0 kept it private") },
        say(`Encontró ${findings.length === 1 ? "1 posible problema" : `${findings.length} posibles problemas`}${findings[0].path ? ` en ${findings[0].path}` : ""}. Arréglalo y vuelve a compartirlo.`,
          `It found ${findings.length === 1 ? "1 possible problem" : `${findings.length} possible problems`}${findings[0].path ? ` in ${findings[0].path}` : ""}. Fix it and share it again.`)) : null,
      el("gr-separator"),
      el("gr-stack", { gap: "12" },
        el("span", { class: "s-share-n" }, a.public ? address.replace(/^https?:\/\//, "") : say("Solo tú puedes abrir este enlace.", "Only you can open this link.")),
        el("gr-button", { variant: "ghost", style: "align-self:flex-end", onclick: () => copy(address, say("Dirección", "Address")) },
          el("gr-icon", { slot: "start", name: "link" }), say("Copiar el enlace", "Copy the link"))));
    return card;
  }

  // The Canvas's frame is clear (Hector, 30-dec: «transparente», the artifact on ECH0's gradient like the other
  // screens): no fill around or under its page, and the frame's colour scheme left plain, so a page with no background
  // of its own shows ECH0's and one that paints its own keeps it. ECH0's viewer pages (Markdown, text, images) take
  // ECH0's theme from the word posted to them on load and on every change (address/ui/look.js); only Graphite's tokens.
  const CLEAR_FRAME = ".s-canvas>gr-frame{--frame-fill:transparent}"
    + ".s-canvas>gr-frame::part(iframe){background:transparent;color-scheme:normal}"
    + ".s-canvas>gr-frame::part(state){background:transparent}";
  const themeWord = () => {
    const t = document.documentElement.dataset.theme;
    if (t === "dia" || t === "noche") return t;
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "dia" : "noche";
  };
  let canvasShown = null;
  function tellTheme(f) {
    const i = f && f.isConnected && f.shadowRoot ? f.shadowRoot.querySelector("iframe") : null;
    if (i && i.contentWindow) i.contentWindow.postMessage({ ech0: "theme", v: 1, theme: themeWord() }, "*");
  }
  if (typeof MutationObserver === "function" && document.documentElement) {
    new MutationObserver(() => tellTheme(canvasShown)).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  }
  if (window.matchMedia) {
    const light = window.matchMedia("(prefers-color-scheme: light)");
    if (light.addEventListener) light.addEventListener("change", () => tellTheme(canvasShown));
  }

  /** The artifact between the band and the window's bottom, the same gap everywhere (Hector, 2-dec): its sides even
   *  with the band's ‹ and buttons; above it and below it, the band's own distance from the window's top. Its holder
   *  says data-fit, so the shell drops the band's fade here (nothing scrolls under it). Kept on resize; let go once
   *  the frame leaves. Hands back the fitting, to fit again when a kept page comes back. */
  function fitToBottom(shown) {
    const fit = () => {
      if (!shown.isConnected) { removeEventListener("resize", fit); return; }
      const holder = shown.parentElement;
      const pill = [...(document.getElementById("end") || document.body).children].map((x) => x.getBoundingClientRect()).find((r) => r.height > 0);
      const gap = pill ? Math.max(8, Math.round(pill.top)) : 14;
      const below = pill ? Math.round(pill.bottom) : 62;
      if (holder) {
        holder.style.paddingTop = "0px";
        holder.style.paddingTop = Math.max(0, below + gap - Math.round(shown.getBoundingClientRect().top)) + "px";
      }
      shown.style.height = Math.max(240, Math.round(innerHeight - shown.getBoundingClientRect().top - gap)) + "px";
    };
    addEventListener("resize", fit);
    requestAnimationFrame(fit);
    return fit;
  }

  async function viewCanvas(frame, name) {
    frame.back = "#";
    frame.backLabel = say("Artefactos", "Artifacts");
    frame.size = "full";
    frame.padded = false;
    const holder = el("div", { class: "s-canvas", "data-fit": "" }, state("loading"));
    frame.page.append(holder);
    const group = el("gr-button-group", { framed: true, label: name });
    frame.end.append(group);
    const [arts, apps] = await Promise.all([api.list(), api.apps(), hasScreen()]);
    running.list = apps;
    const a = arts.find((x) => x.name === name);
    if (!a) { holder.replaceChildren(state("empty", say("No existe ese artefacto", "That artifact does not exist"), say("Puede que lo hayan borrado.", "It may have been deleted."))); return; }
    frame.title = title(a);
    window.ech0Shell.retitle(title(a));
    const again = () => window.ech0Shell.paint();
    const share = el("gr-popover", { clear: true, placement: "bottom-end", label: say(`Compartir ${title(a)}`, `Share ${title(a)}`) },
      el("gr-tooltip", { slot: "trigger", content: say("Compartir", "Share"), placement: "bottom" },
        el("gr-button", { variant: a.public ? "primary" : "text", shape: "circle", "aria-label": say("Compartir", "Share") }, el("gr-icon", { name: "share", label: say("Compartir", "Share") }))),
      shareCard(a, again));
    const url = canvasUrl(a);
    // A window, not an arrow out of a box (Hector, 2-dec: it looked like Share). Graphite's `window` icon (branch
    // icon-window); until the vendored Graphite has it, the same drawing inline.
    const apart = roundButton({ icon: "window", label: say("Abrir aparte", "Open separately"), placement: "bottom", onclick: () => window.open(url, "_blank", "noopener") });
    const names = window.Graphite && window.Graphite.GR_ICON_NAMES;
    if (Array.isArray(names) && !names.includes("window")) {
      const icon = apart.querySelector("gr-icon");
      const svg = new DOMParser().parseFromString('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" aria-hidden="true" style="width:var(--button-icon,20px);height:var(--button-icon,20px);fill:none;stroke:currentColor;stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round"><rect x="3.5" y="4.5" width="17" height="15" rx="2"/><path d="M3.5 8.5h17"/><path d="M6.5 6.5h.01"/><path d="M9 6.5h.01"/></svg>', "image/svg+xml").documentElement;
      if (icon) icon.replaceWith(document.importNode(svg, true));
    }
    const x = runsAs(a);
    const items = besideChat() ? [besideItem()] : [];
    if (a.kind === "folder" && where(a)) items.push(el("gr-menu-item", { value: "enlace" }, el("gr-icon", { slot: "start", name: "link" }), say("Copiar la dirección", "Copy the address")));
    if (x) items.push(el("gr-menu-separator"),
      el("gr-menu-item", { value: "encender" }, el("gr-icon", { slot: "start", name: x.running ? "close" : "arrow-right" }), x.running ? say("Detener", "Stop") : say("Arrancar", "Start")),
      el("gr-menu-item", { value: "corre" }, el("gr-icon", { slot: "start", name: "activity" }), say("Cómo corre", "How it runs")));
    items.push(el("gr-menu-separator"));
    if (revealable()) items.push(el("gr-menu-item", { value: "carpeta" }, el("gr-icon", { slot: "start", name: "folder" }), say("Mostrar en la carpeta", "Show in the folder")));
    items.push(el("gr-menu-item", { value: "borrar", danger: true }, el("gr-icon", { slot: "start", name: "trash" }), say("Borrar", "Delete")));
    const more = moreMenu(items.filter((it, i) => !(it.localName === "gr-menu-separator" && i === 0)), async (v) => {
      if (v === "corre") return go("#app/" + encodeURIComponent(a.name));
      if (v === "encender") {
        try { if (x.running) await api.stopApp({ name: a.name }); else await api.startApp({ name: a.name }); toast({ message: x.running ? say("Detenido", "Stopped") : say("Arrancando", "Starting") }); } catch (e) { fail(e); }
        return again();
      }
      return act(v, a, () => (v === "borrar" ? go("#") : again()));
    });
    group.replaceChildren(share, apart, more);
    // Its date in the query on this computer, so new content is a new address the browser does not serve stale; a
    // remote address loads exactly as served.
    const remote = !here && a.kind === "folder" && a.remote_url ? a.remote_url : "";
    const src = remote || `${url}?v=${encodeURIComponent(a.modified || "")}`;
    const shown = el("gr-frame", { label: title(a), src, sandbox: sandboxFor(remote), timeout: "0" });
    shown.addEventListener("gr-load", () => tellTheme(shown));
    canvasShown = shown;
    holder.replaceChildren(el("style", {}, CLEAR_FRAME), shown);
    fitToBottom(shown);
  }

  // ── one that runs: how it runs ───────────────────────────────────────────
  // When it starts (power_modes), in the user's words: always with ECH0, or when someone opens it.
  const POWER = [["always", say("Siempre", "Always")], ["on_demand", say("Al abrirlo", "When opened")]];
  async function viewApp(frame, name) {
    frame.back = "#canvas/" + encodeURIComponent(name);
    frame.backLabel = name;
    const hero = el("gr-hero", { heading: say("Cómo corre", "How it runs") });
    const body = el("div", {}, state("loading"));
    frame.page.append(el("gr-stack", { gap: "28" }, hero, body));
    frame.title = name;
    if (here) await hasScreen();
    if (revealable()) {
      frame.end.append(el("gr-button-group", { framed: true, label: name }, moreMenu([
        el("gr-menu-item", { value: "carpeta" }, el("gr-icon", { slot: "start", name: "folder" }), say("Mostrar en la carpeta", "Show in the folder"))],
      (v) => v === "carpeta" && api.revealApp({ name }).catch(fail))));
    }
    async function paint() {
      const x = (await api.apps()).find((r) => r.name === name);
      if (!x) { body.replaceChildren(state("empty", say("No existe ese artefacto", "That artifact does not exist"), say("Puede que lo hayan quitado.", "It may have been removed."))); return; }
      hero.setAttribute("lead", x.command || "");
      const address = x.remote_url || x.local_url || "";
      const toggle = el("gr-button", { slot: "end", variant: "ghost", onclick: async () => {
        try { if (x.running) await api.stopApp({ name }); else await api.startApp({ name }); } catch (e) { fail(e); }
        paint().catch(fail);
      } }, x.running ? say("Detener", "Stop") : say("Arrancar", "Start"));
      const power = el("gr-radio-group", { "aria-label": say("Encender", "Turn on"), value: x.mode || "", orientation: "horizontal" },
        ...POWER.map(([v, words]) => el("gr-radio", { value: v }, words)));
      power.addEventListener("change", async () => {
        const mode = power.value;
        try { await api.setAppMode({ name, mode }); toast({ message: say("Encender", "Turn on") + `: ${(POWER.find(([v]) => v === mode) || [, mode])[1]}`, tone: "good" }); } catch (e) { fail(e); }
        paint().catch(fail);
      });
      body.replaceChildren(el("gr-card", {}, el("gr-stack", { gap: "0" },
        el("gr-row", {}, say("Estado", "Status"), el("span", { slot: "sub" }, runWord(x)), toggle),
        el("gr-row", {}, say("Dirección", "Address"), el("span", { slot: "sub" }, address.replace(/^https?:\/\//, "") || "—"),
          address ? el("gr-tooltip", { slot: "end", content: say("Copiar la dirección", "Copy the address"), placement: "top" },
            el("gr-button", { variant: "text", shape: "circle", "aria-label": say("Copiar la dirección", "Copy the address"), onclick: () => copy(address, say("Dirección", "Address")) }, el("gr-icon", { name: "copy", label: say("Copiar la dirección", "Copy the address") }))) : null),
        el("gr-row", {}, say("Encender", "Turn on"), el("span", { slot: "sub" }, say("Cuándo arranca", "When it starts"))),
        el("div", { class: "s-encender" }, power))));
    }
    await paint();
  }

  // ── Computer Screen: this computer's screen, the first artifact ───────────
  /** Whether this computer has a screen to show (ech0.system capabilities.get; a server without it: yes, as before),
   *  the last answer kept so the page's width is right from the start. */
  let screenHere = null;
  const hasScreen = () => window.ech0.system.capabilities().then((c) => { desktopHere = c.desktop !== false; return c.screen !== false; }, () => true)
    .then((yes) => (screenHere = yes));

  // The live picture and the owner's hands on it live in their own module, remote.js, loaded when this page is first
  // opened. It asks Computer Screen's contract (nix.screen@1, the client's `call`): live_view.get says where the
  // picture is (the panel's own address, the owner's only: this page never writes that address itself), and while the
  // person controls, what their hands do goes to the computer, a write the door lets through only as the owner's own.
  // One picture at a time, and only while its page is on screen and visible: the shell's hide and leave, a hidden tab
  // or a locked phone stop it, so nothing downloads in the background.
  const SCREEN = ["nix.screen", 1];
  const REMOTE = "/plugins/ui/artifacts/ui/remote.js?v=2.11.0";
  let pantalla = null; // the Computer Screen page drawn last: {group, picture, foot, where, local, fit}
  let onScreen = null; // the picture whose page is on screen: it streams while the page is visible
  document.addEventListener("visibilitychange", () => {
    if (onScreen) { if (document.visibilityState === "hidden") onScreen.pause(); else onScreen.play(); }
  });
  window.addEventListener("pagehide", () => { if (onScreen) onScreen.pause(); });
  window.addEventListener("pageshow", () => { if (onScreen) onScreen.play(); });

  /** Where Computer Screen serves the live picture (live_view.get), or null: none here, or a Computer Screen from
   *  before 1.1.0 that does not say. Only paths on this same address are taken. */
  async function liveView() {
    if (typeof window.ech0.call !== "function") return null;
    const path = (p) => (typeof p === "string" && /^\/(?!\/)/.test(p) ? p : null);
    try {
      const where = await window.ech0.call(...SCREEN, "live_view.get", {});
      if (!where || !path(where.stream)) return null;
      const video = path(where.seen) ? path(where.video) : null;
      return { ...where, video, displays: Array.isArray(where.displays) ? where.displays : [] };
    } catch (_) { return null; }
  }

  /** Whether this page is open on the very computer it shows (not through the owner's address from elsewhere): there
   *  is nothing to control from there, its own mouse and keys are at hand. */
  async function onThisComputer() {
    try {
      const session = window.ech0.session && typeof window.ech0.session.state === "function" ? await window.ech0.session.state() : null;
      return !!session && session.remote === false;
    } catch (_) { return false; }
  }

  /** Under the picture: «Controlar», or why there is none. */
  function screenFoot(p, remote) {
    const can = !!remote && remote.disponible !== false;
    const line = (words) => el("span", { class: "s-note", style: "flex:1;min-width:0" }, words);
    const off = async () => { try { await pub.setRemoteControl({ on: false }); } catch (e) { fail(e); } window.ech0Shell.paint(); };
    const parts = !can ? [line(say("Solo ver.", "View only."))]
      : p.picture.controlling ? []
        : remote.on ? [line(say("Tu computadora se está controlando a distancia.", "Your computer is being controlled from afar.")),
          el("gr-button", { variant: "ghost", onclick: off }, say("Apagar el control", "Turn control off"))]
          : [line(p.local ? say("Es esta misma computadora. Contrólala desde tu teléfono o desde otra.", "This is the same computer. Control it from your phone or another one.")
            : say("Úsala desde aquí como si la tuvieras delante.", "Use it from here as if you were in front of it."))];
    if (can && !p.local && !p.picture.controlling) parts.push(el("gr-button", { variant: "primary", onclick: () => p.picture.enter() }, say("Controlar", "Control")));
    p.foot.replaceChildren(...parts);
  }

  /** The band of Computer Screen: Compartir (its popover), drawn from `share` (desktop_share.get); again in place when
   *  it changes. */
  function screenBand(group, share) {
    const link = share.public_url || "";
    // Compartir: on, anyone with the link sees the screen (a new link each time; the old one stops working).
    const toggle = el("gr-switch", { slot: "end", checked: !!link, "aria-label": say("Compartir la pantalla", "Share the screen") });
    toggle.addEventListener("change", async () => {
      try { await pub.setDesktopShare({ on: !!toggle.checked }); toast({ message: toggle.checked ? say("Pantalla compartida", "Screen shared") : say("Ya no se comparte", "No longer shared") }); } catch (e) { toggle.checked = !toggle.checked; fail(e); }
      window.ech0Shell.paint();
    });
    const card = el("gr-stack", { gap: "20", class: "s-share" },
      el("strong", { class: "s-share-t" }, "Computer Screen"),
      el("gr-row", { flush: true }, say("Compartir con un enlace", "Share with a link"), el("span", { slot: "sub" }, link ? say("Quien tenga el enlace la ve.", "Anyone with the link sees it.") : say("Un enlace nuevo cada vez; el anterior deja de servir.", "A new link each time; the previous one stops working.")), toggle),
      link ? el("gr-stack", { gap: "12" }, el("gr-separator"), el("span", { class: "s-share-n" }, link.replace(/^https?:\/\//, "")),
        el("gr-button", { variant: "ghost", style: "align-self:flex-end", onclick: () => copy(link, say("Dirección", "Address")) }, el("gr-icon", { slot: "start", name: "link" }), say("Copiar el enlace", "Copy the link"))) : null);
    group.replaceChildren(el("gr-popover", { clear: true, placement: "bottom-end", label: say("Compartir Computer Screen", "Share Computer Screen") },
      el("gr-tooltip", { slot: "trigger", content: say("Compartir", "Share"), placement: "bottom" },
        el("gr-button", { variant: link ? "primary" : "text", shape: "circle", "aria-label": say("Compartir", "Share") }, el("gr-icon", { name: "share", label: say("Compartir", "Share") }))), card));
  }

  async function viewScreen(frame) {
    frame.back = "#";
    frame.backLabel = say("Artefactos", "Artifacts");
    frame.title = "Computer Screen";
    if (screenHere !== false) { frame.size = "full"; frame.padded = false; }
    const holder = el("div", { class: screenHere !== false ? "s-canvas" : "" }, state("loading"));
    frame.page.append(holder);
    const group = el("gr-button-group", { framed: true, label: "Computer Screen" });
    frame.end.append(group);
    if (!(await hasScreen())) {
      group.remove();
      holder.replaceChildren(el("gr-card", {}, state("empty", say("No está en esta computadora", "Not on this computer"),
        say("Computer Screen muestra la pantalla de tu computadora en vivo. Aquí no hay una pantalla que mostrar.", "Computer Screen shows your computer's screen live. There is no screen to show here."))));
      return;
    }
    const [share, remote, where, local] = await Promise.all([pub.desktopShare(), pub.remoteControl().catch(() => null), liveView(), onThisComputer()]);
    screenBand(group, share);
    if (!where) {
      // No live picture to draw here (or a Computer Screen that does not say where it is): the shared link still shows it.
      const link = share.public_url || "";
      holder.replaceChildren(el("gr-card", {}, el("gr-stack", { gap: "16", align: "center" },
        el("gr-state", { kind: "empty", heading: say("La imagen en vivo no está disponible ahora", "The live picture isn't available now") },
          link ? say("Puedes verla al abrir el enlace con que la compartes.", "You can see it by opening the link you share it with.") : say("Puedes verla al compartirla con un enlace (Compartir, arriba).", "You can see it by sharing it with a link (Share, above).")),
        link ? el("gr-button", { variant: "ghost", onclick: () => window.open(link, "_blank", "noopener") }, el("gr-icon", { slot: "end", name: "external" }), say("Abrir la pantalla compartida", "Open the shared screen")) : null)));
      return;
    }
    const { createScreen } = await import(REMOTE);
    const picture = createScreen({ el, say, state, locale, where,
      call: (operation, args) => window.ech0.call(...SCREEN, operation, args),
      setControl: (on) => pub.setRemoteControl({ on }) });
    const foot = el("div", { style: "display:flex;align-items:center;gap:12px;min-height:44px;padding:0 4px;flex:none" });
    // The frame's bottom edge keeps an empty dock's room, where nothing can be pressed: «Controlar» stays above it.
    const wrap = el("div", { style: "display:flex;flex-direction:column;gap:12px;box-sizing:border-box;padding-bottom:24px" }, picture.root, foot);
    holder.setAttribute("data-fit", "");
    holder.replaceChildren(wrap);
    const page = pantalla = { group, picture, foot, local, fit: fitToBottom(wrap) };
    screenFoot(page, remote);
    // While the person controls, the switch is theirs: the words under the picture are read again when they are done.
    picture.onchange(() => screenFoot(page, { on: false, disponible: true }));
    showPicture(page);
  }
  function showPicture(p) {
    if (onScreen && onScreen !== p.picture) onScreen.hide();
    onScreen = p.picture;
    p.picture.show();
  }

  /** A live change while Computer Screen is on view (its switch, its share): the band and the words under the picture
   *  change in place, and the picture goes on streaming. Any other view is drawn again, as always. */
  async function refresh(v) {
    const p = pantalla;
    if (v !== "pantalla" || !p || !p.foot.isConnected) return false;
    try {
      const [share, remote] = await Promise.all([pub.desktopShare(), pub.remoteControl().catch(() => null)]);
      screenBand(p.group, share);
      screenFoot(p, remote);
      return true;
    } catch (e) {
      console.warn("ech0 shell: Computer Screen not read again", e);
      return false;
    }
  }
  // The shell keeps the page while another one shows (hide, resume) and lets it go (leave): the picture streams only
  // while it is on screen, and the control ends with it.
  const putAway = () => { if (onScreen) { onScreen.hide(); onScreen = null; } };
  const hide = (v) => { if (v === "pantalla") putAway(); };
  const resume = (v) => {
    if (v !== "pantalla" || !pantalla || !pantalla.foot.isConnected) return;
    showPicture(pantalla);
    requestAnimationFrame(pantalla.fit);
  };
  const leave = putAway;

  // ── what the AI may do here (surfaces.json `actions`, plan-panel-ia step 5): read-only, beside the chat ──────────
  const sideFrames = new WeakMap(); // beside the chat: a frame's page → its frame, for the AI's actions
  /** The surface beside the chat drawn again in place at view `v` (the same frame, as a tap would on its own page). */
  async function redraw(root, v) {
    const frame = root ? sideFrames.get(root) : null;
    if (!frame || !root.isConnected) throw new Error(say("Artefactos no está abierto.", "Artifacts is not open."));
    if (pantalla && root.contains(pantalla.foot)) putAway(); // its picture stops streaming
    frame.page.replaceChildren();
    frame.dock.replaceChildren();
    if (frame.end) frame.end.replaceChildren();
    await render(v, frame);
  }
  /** The one whose id or name is `text` (no case, no accents); else the only one whose name has it. */
  const findBy = (items, text, ...keys) => {
    const k = plain(text).trim();
    if (!k) return null;
    const exact = items.find((x) => keys.some((key) => plain(x[key]) === k));
    if (exact) return exact;
    const some = items.filter((x) => keys.some((key) => plain(x[key]).includes(k)));
    return some.length === 1 ? some[0] : null;
  };
  const actions = {
    /** «buscar»: the list with what the search bar keeps, written in the bar too. */
    async buscar({ texto = "" } = {}, { root } = {}) {
      view.q = String(texto).trim();
      await redraw(root, "");
      return view.q ? say(`Buscando «${view.q}».`, `Searching “${view.q}”.`) : say("Todos los artefactos.", "Every artifact.");
    },
    /** «grupo»: one group, by its name. */
    async grupo({ grupo = "" } = {}, { root } = {}) {
      const made = await api.groups();
      const g = findBy(made, grupo, "id", "name");
      if (!g) throw new Error(say(`No hay un grupo «${grupo}». Hay: ${made.map((x) => x.name).join(", ") || "ninguno"}.`, `There is no group “${grupo}”. There are: ${made.map((x) => x.name).join(", ") || "none"}.`));
      await redraw(root, "grupo/" + g.id);
      return say(`Grupo «${g.name}».`, `Group “${g.name}”.`);
    },
    /** «abrir»: one artifact's view (#canvas/<name>), by its name or its title. */
    async abrir({ nombre = "" } = {}, { root } = {}) {
      const a = findBy(await api.list(), nombre, "name", "title");
      if (!a) throw new Error(say(`No hay un artefacto «${nombre}».`, `There is no artifact “${nombre}”.`));
      await redraw(root, "canvas/" + a.name);
      return say(`«${title(a)}» abierto.`, `“${title(a)}” open.`);
    },
  };

  function render(v, frame) {
    frame.title = say("Artefactos", "Artifacts");
    if (frame.inSide) sideFrames.set(frame.page, frame);
    if (v === "pantalla") return viewScreen(frame);
    if (v.startsWith("canvas/")) return viewCanvas(frame, decodeURIComponent(v.slice(7)));
    if (v.startsWith("app/")) return viewApp(frame, decodeURIComponent(v.slice(4)));
    if (v.startsWith("grupo/")) return viewGroup(frame, decodeURIComponent(v.slice(6)));
    return viewList(frame);
  }

  window.ech0Shell.screen("artifacts", { title: say("Artefactos", "Artifacts"), render, refresh, hide, resume, leave, cache: true,
    live: ["nix.artifacts", "ech0.publishing"], actions });
  window.ech0Shell.nav({ value: "artifacts", label: { es: "Artefactos", en: "Artifacts" }, before: "tienda" });
})();
