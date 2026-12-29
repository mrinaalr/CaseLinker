/* /lifecycle, court cases: what the filings put in order, one lane per case.
   Data: <script id="court-payload"> embedded server-side (state_machines/trajectories/court.py).
   Offenses stand in the order of their charged dates, stages in the order the law sets. No names, no quotes. */
(function () {
  "use strict";

  const STAGES = [["charged", "Charged"], ["indicted", "Indicted"], ["pleaded_guilty", "Pleaded guilty"], ["sentenced", "Sentenced"]];
  const PAGE = 20;
  const L = { label: 284, off: 400, offW: 366, col: 158, w: 134, h: 42, row: 54, top: 40, pad: 16 };

  const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;
  const words = s => s.replace(/_/g, " ");
  // "2022-11" and "2022-11-05" as the count gives them; one day once
  const span = o => !o.start ? "no single date" : o.start === o.end ? o.start : `${o.start} to ${o.end}`;
  const counts = list => {
    const runs = [];
    for (const n of [...list].sort((a, b) => a - b)) {
      const last = runs[runs.length - 1];
      if (last && n === last[1] + 1) last[1] = n; else runs.push([n, n]);
    }
    return (list.length > 1 ? "counts " : "count ") + runs.map(([a, b]) => a === b ? a : b === a + 1 ? `${a}, ${b}` : `${a}–${b}`).join(", ");
  };
  // An offense is before the next only when it ends before the next begins; overlapping spans have no order.
  // "2022-11" is before "2022-12" but not before "2022-11-20".
  const before = (a, b) => !!(a.start && b.start) && a.end.slice(0, Math.min(a.end.length, b.start.length)) < b.start.slice(0, Math.min(a.end.length, b.start.length));
  const matches = (c, f) => (!f.offense || c.offenses.some(o => o.offense === f.offense)) &&
    (!f.platform || c.offenses.some(o => o.platforms.includes(f.platform))) &&
    (!f.stage || c.stages.some(s => s.stage === f.stage));
  const tally = (cases, of) => {
    const n = new Map();
    cases.forEach(c => new Set(of(c)).forEach(v => n.set(v, (n.get(v) || 0) + 1)));
    return [...n].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  };

  function render(host, payload, ui) {
    const { el } = ui;
    const f = { offense: "", platform: "", stage: "", shown: PAGE };
    host.innerHTML = "";
    if (!payload || !payload.cases.length) {
      host.append(el("p", { class: "lifecycle-sub", text: "This database holds no court cases yet." }));
      return;
    }
    const list = el("div", { class: "cl-canvas lifecycle-canvas" });
    const more = el("button", { type: "button", class: "cl-btn court-more" });
    const said = el("span", { class: "court-count", role: "status" });
    const pick = (label, key, options) => {
      const select = el("select", { class: "cl-select", "aria-label": label }, el("option", { value: "", text: label }),
        options.map(([v, n]) => el("option", { value: v, text: `${words(v)} (${n})` })));
      select.addEventListener("change", () => { f[key] = select.value; f.shown = PAGE; draw(); });
      return select;
    };
    function draw() {
      const found = payload.cases.filter(c => matches(c, f));
      said.textContent = found.length === payload.cases.length ? plural(found.length, "case") : `${found.length} of ${plural(payload.cases.length, "case")}`;
      list.innerHTML = "";
      list.append(found.length ? lanes(found.slice(0, f.shown), ui) : el("div", { class: "lifecycle-loading", text: "No case matches." }));
      more.hidden = found.length <= f.shown;
      more.textContent = `Show ${Math.min(PAGE, found.length - f.shown)} more`;
    }
    more.addEventListener("click", () => { f.shown += PAGE; draw(); });
    host.append(
      el("div", { class: "cl-canvas court-machine" }, machine(payload.summary, ui)),
      el("div", { class: "court-filters" },
        pick("Any offense", "offense", tally(payload.cases, c => c.offenses.map(o => o.offense))),
        pick("Any platform", "platform", tally(payload.cases, c => c.offenses.flatMap(o => o.platforms))),
        pick("Any stage", "stage", tally(payload.cases, c => c.stages.map(s => s.stage))), said),
      list, more, legend(ui));
    draw();
  }

  function legend({ el, AFF }) {
    const item = (sym, text) => el("span", { class: "legend-item" }, sym, text);
    return el("div", { class: "legend" },
      item(el("i", { class: "line line-direct" }), "ends before the next begins"),
      item(el("i", { class: "box box-inferred" }), "no single date"),
      item(el("i", { class: "legend-none", text: "ring" }), "the platform offered it then"),
      Object.values(AFF).map(a => item(el("i", { class: "dot dot-ring", style: `border-color:${a.color}` }), a.label)));
  }

  // ---------- all cases at once: stages as states, documented steps as transitions ----------
  function machine(summary, { sv, svText }) {
    const at = Object.fromEntries(STAGES.map(([id], i) => [id, 120 + i * 270]));
    const svg = sv("svg", { viewBox: "0 0 1050 262", class: "court-states", role: "img", "aria-label": "Legal stages and the steps between them, over all court cases" });
    // its own arrow head: one defined inside a hidden tab is not drawn anywhere
    const head = sv("marker", { id: "court-arr", viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 8, markerHeight: 8, markerUnits: "userSpaceOnUse", orient: "auto" });
    head.append(sv("path", { d: "M0,0 L10,5 L0,10 z", class: "arr-head" }));
    svg.append(head);
    const Y = 168, W = 136, H = 50;
    for (const s of summary.steps) {
      const a = at[s.from], b = at[s.to], far = Math.abs(b - a) / 270;
      if (b < a) continue;   // an information after the indictment: listed on its own lane, too rare to draw here
      const label = `${plural(s.cases, "case")}${s.median_days != null ? ` · ${s.median_days} days` : ""}`;
      let d, x, y;
      if (far === 1) { d = `M${a + W / 2},${Y} L${b - W / 2 - 3},${Y}`; x = (a + b) / 2; y = Y - 9; }
      else {
        const lift = far === 2 ? 62 : 128, shift = far === 2 ? 26 : 8;
        d = `M${a + shift},${Y - H / 2} C${a + 60},${Y - H / 2 - lift} ${b - 60},${Y - H / 2 - lift} ${b - shift},${Y - H / 2 - 3}`; x = (a + b) / 2 + (far === 2 ? (a === at.charged ? -40 : 40) : 0); y = Y - H / 2 - lift * 0.75 - 6;
      }
      svg.append(sv("path", { d, class: "edge edge-direct", "marker-end": "url(#court-arr)", style: `stroke-width:${Math.min(5, 1 + s.cases / 12)}` }));
      svg.append(svText({ x, y, class: "court-step", "text-anchor": "middle" }, label));
    }
    for (const [id, name] of STAGES) {
      svg.append(sv("rect", { x: at[id] - W / 2, y: Y - H / 2, width: W, height: H, rx: 25, class: "court-state" }));
      svg.append(svText({ x: at[id], y: Y - 2, class: "node-action", "text-anchor": "middle" }, name.toUpperCase()));
      svg.append(svText({ x: at[id], y: Y + 14, class: "node-meta", "text-anchor": "middle" }, plural(summary.stages[id] || 0, "case")));
    }
    svg.append(svText({ x: 52, y: 240, class: "court-key" }, "Days are the median between the dates of the first filing at each stage. A case skips a stage when we hold no filing for it."));
    return svg;
  }

  // ---------- one lane per case ----------
  function lanes(cases, ui) {
    const { sv, svText, colors } = ui;
    const width = L.label + L.off + STAGES.length * L.col + L.pad;
    const heights = cases.map(c => Math.max(74, c.offenses.length * L.row + 22));
    const height = L.top + heights.reduce((a, b) => a + b, 0) + 8;
    const svg = sv("svg", { class: "lifecycle-svg", width, height });
    const band = (x, w, label, i) => {
      svg.append(sv("rect", { x, y: 0, width: w, height, class: i % 2 ? "col-band" : "col-band col-band--alt" }));
      svg.append(svText({ x: x + 10, y: 22, class: "col-label" }, label.toUpperCase()));
    };
    band(L.label, L.off, "Offenses, as charged", 0);
    STAGES.forEach(([, label], i) => band(L.label + L.off + i * L.col, L.col, label, i + 1));
    let y = L.top;
    cases.forEach((c, i) => { lane(svg, c, y, heights[i], width, colors[i % colors.length], ui); y += heights[i]; });
    return svg;
  }

  function lane(svg, c, y, h, width, color, ui) {
    const { sv, svText, clip, AFF } = ui;
    const g = sv("g", { transform: `translate(0,${y})`, class: "row" });
    const press = (node, open) => {
      node.setAttribute("tabindex", 0); node.setAttribute("role", "button");
      node.addEventListener("click", open);
      node.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } });
    };
    g.append(sv("line", { x1: 0, x2: width, y1: 0, y2: 0, class: "row-rule" }));
    g.append(sv("rect", { x: 14, y: 10, width: 3, height: h - 22, rx: 1.5, fill: color }));
    const head = sv("g", { class: "row-head", "aria-label": `${c.case_id}. Select for the case.` });
    head.append(svText({ x: 28, y: 26, class: "case-id court-id", fill: color }, c.case_id));
    head.append(svText({ x: 28, y: 42, class: "case-meta" }, [c.offenses.length && plural(c.offenses.reduce((n, o) => n + o.counts.length, 0), "count"), c.stages.length && plural(c.stages.length, "stage")].filter(Boolean).join(" · ")));
    head.append(svText({ x: 28, y: 58, class: "case-more" }, "as a trajectory ›"));
    press(head, () => showCase(c, ui));
    g.append(head);
    const edges = sv("g", { class: "edges" });
    g.append(edges);
    c.offenses.forEach((o, k) => {
      const x = L.label + (L.off - L.offW) / 2, top = 10 + k * L.row;
      const n = sv("g", { class: "node" + (o.start ? "" : " node-inferred"), transform: `translate(${x},${top})`, "aria-label": `${o.offense}, ${span(o)}. Select for sources.` });
      n.append(sv("rect", { width: L.offW, height: L.h, rx: 7, class: "node-box", style: `--case:${color}` }));
      const offered = [...new Set(o.offered.map(a => a.affordance))];
      n.append(svText({ x: 10, y: 17, class: "node-action" }, clip(o.offense.toUpperCase(), 48 - Math.ceil(offered.length * 1.6))));
      n.append(svText({ x: 10, y: 33, class: "node-meta" }, clip([counts(o.counts), span(o), ...o.platforms].join(" · "), 58)));
      offered.forEach((a, i) => n.append(sv("circle", { cx: L.offW - 11 - i * 11, cy: 13, r: 3.6, class: "aff-offered", stroke: AFF[a].color })));
      press(n, () => showOffense(c, o, ui));
      g.append(n);
      if (k && before(c.offenses[k - 1], o)) edges.append(sv("path", { d: `M${x + 24},${top - L.row + L.h} L${x + 24},${top - 3}`, class: "edge edge-direct", "marker-end": "url(#court-arr)" }));
    });
    let last = null;
    for (const s of c.stages) {
      const x = L.label + L.off + STAGES.findIndex(([id]) => id === s.stage) * L.col + (L.col - L.w) / 2;
      const n = sv("g", { class: "node node-stage", transform: `translate(${x},10)`, "aria-label": `${words(s.stage)}, ${s.entered || "no date"}. Select for its filings.` });
      n.append(sv("rect", { width: L.w, height: L.h, rx: 21, class: "node-box", style: `--case:${color}` }));
      n.append(svText({ x: L.w / 2, y: 18, class: "node-action", "text-anchor": "middle" }, words(s.stage).toUpperCase()));
      n.append(svText({ x: L.w / 2, y: 33, class: "node-meta", "text-anchor": "middle" }, s.entered || "no date"));
      press(n, () => showStage(c, s, ui));
      g.append(n);
      if (last != null && s.follows) edges.append(x > last
        ? sv("path", { d: `M${last + L.w},31 L${x - 3},31`, class: "edge edge-direct", "marker-end": "url(#court-arr)" })
        : sv("path", { d: `M${last + L.w / 2},52 C${last + L.w / 2},70 ${x + L.w / 2},70 ${x + L.w / 2},55`, class: "edge edge-direct", "marker-end": "url(#court-arr)" }));
      last = x;
    }
    svg.append(g);
  }

  // ---------- detail ----------
  const offeredLines = (o, AFF) => o.offered.map(a => `${AFF[a.affordance].label} on ${a.platform}${a.availability === "supported" ? "" : " (not certain for these dates)"}`);

  function showOffense(c, o, { el, kv, openPanel, AFF }) {
    openPanel([
      el("div", { class: "cl-eyebrow", text: c.case_id }),
      el("h3", { class: "detail-title", text: o.offense }),
      kv("Standing", "as charged, so alleged"),
      kv("Charged in", `${words(c.charged_in)}, ${counts(o.counts)}, page${o.pages.length > 1 ? "s" : ""} ${o.pages.join(", ")}`),
      kv("Statute", o.statutes.join(", ")),
      kv("When", o.start ? span(o) : "the count gives several dates or none"),
      o.platforms.length ? kv("Platform", o.platforms.join(", ")) : null,
      o.offered.length ? kv("Offered then", offeredLines(o, AFF).join("; ")) : null,
      o.offered.length ? el("p", { class: "detail-note", text: "What the platform offered in those days, from public sources. It does not say the defendant used it." }) : null,
      caseLinks(c, el),
    ]);
  }

  function showStage(c, s, { el, kv, openPanel }) {
    openPanel([
      el("div", { class: "cl-eyebrow", text: c.case_id }),
      el("h3", { class: "detail-title", text: words(s.stage) }),
      kv("First filing", s.entered || "no date in the record"),
      kv("Filings", s.filings.map(words).join(", ")),
      caseLinks(c, el),
    ]);
  }

  function showCase(c, { el, openPanel, tex, AFF }) {
    const shown = c.offenses.slice(0, 6);
    const step = (o, i) => {
      const end = i < shown.length - 1 ? ")," : c.offenses.length > shown.length ? "),\\ldots)" : "))";
      const offered = [...new Set(o.offered.map(a => AFF[a.affordance].label.toLowerCase()))].join(", ");
      const first = `${i ? "" : "L=("}(\\text{${o.offense}},\\ ` + (o.platforms.length ? `\\mathcal{O}(\\text{${o.platforms.join(", ")}})` : "\\varnothing");
      return el("div", {}, offered ? [tex(first + "=\\{"), offered, tex("\\}" + end)] : tex(first + end)); // the set is text, so it can wrap
    };
    openPanel([
      el("div", { class: "cl-eyebrow", text: "Court case" }),
      el("h3", { class: "detail-title detail-title--id", text: c.case_id }),
      el("div", { class: "detail-sub", text: "Offenses, by date charged" }),
      c.offenses.length ? el("ol", { class: "prov" }, c.offenses.map(o => el("li", { text: `${o.offense} · ${counts(o.counts)} · ${span(o)}` })))
        : el("p", { class: "detail-none", text: "No numbered charge was read." }),
      el("div", { class: "detail-sub", text: "Stages" }),
      c.stages.length ? el("ol", { class: "prov" }, c.stages.map(s => el("li", { text: `${words(s.stage)} · ${s.entered || "no date"}` })))
        : el("p", { class: "detail-none", text: "No filing we hold documents a stage." }),
      ...(c.offenses.length ? [
        el("div", { class: "detail-sub", text: "In the notation of Affordances for Harm" }),
        el("div", { class: "court-notation" }, shown.map(step)),
        el("p", { class: "detail-note", text: "Each step is an offense charged and what its platform offered on those dates, which is not what was used; ∅ where the count names no platform. In AfH 2.0 a step is one act, with the affordance the record ties to it. Offenses whose dates overlap have no order between them." })] : []),
      caseLinks(c, el),
    ]);
  }

  const caseLinks = (c, el) => el("div", { class: "court-links" },
    el("a", { href: "/audit?case=" + encodeURIComponent(c.case_id), text: "Filings and passages" }),
    el("a", { href: "/explore?case=" + encodeURIComponent(c.case_id), text: "Case graph" }),
    c.releases.map(id => el("a", { href: "/audit?case=" + encodeURIComponent(id), text: `Release ${id}` })));

  window.CourtMachines = { render, counts, span, before, matches, tally };
})();
