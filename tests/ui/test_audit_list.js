#!/usr/bin/env node
"use strict";

// The case list of the Audit page: only the rows in view are drawn, and a link to one case does not wait for the list.
const assert = require("assert");
const fs = require("fs");
const path = require("path");

const page = fs.readFileSync(path.join(__dirname, "../../visualization/audit.html"), "utf8");
const between = (from, to) => page.slice(page.indexOf(from), page.indexOf(to, page.indexOf(from)));
const later = () => { let done; const promise = new Promise((resolve) => { done = resolve; }); return { promise, done }; };
const settle = () => new Promise((resolve) => setImmediate(resolve));

/** The list code of the page on a made-up document. `view` is the height of the list in pixels. */
function open({ search = "", summaries, one, text, view = 830 }) {
  const rows = { innerHTML: "" };
  const list = { innerHTML: "", scrollTop: 0, clientHeight: view, querySelector: () => (list.innerHTML.includes("cases-rows") ? rows : null) };
  const nodes = { "cases-list": list, "cases-count": {}, "audit-case-id-input": {} };
  const shown = [], asked = [];
  const audit = new Function("window", "document", "sessionStorage", "fetch", "caselinkerLoadAllSummariesSequential",
    "caselinkerLoadCourtSummaries", "caselinkerPostSummariesByIdsBatched", "caselinkerFetchCase", "renderFeatures", "console", `
    let allCases = [], allCaseIdsAudit = [], selectedCaseId = null, currentCaseData = null;
    const initAuditToolbar = () => { allCaseIdsAudit = allCases.map((c) => c.id); };
    ${between("const CASELINKER_COUNT_KEY", "/**\n         * Same section layout")}
    ${between("/** Bring the row of a case", "function auditUpdateHeadCase(")}
    ${between("function escapeHtml(", "function auditParseArrayField(")}
    return { loadCases, selectCase, drawCaseRows, auditRowsInView, auditSortCases, case: (id) => allCases.find((c) => c.id === id), count: () => allCases.length };`)(
    { location: { search }, addEventListener() {} },
    { getElementById: (id) => nodes[id], createElement: () => ({ set textContent(t) { this.innerHTML = String(t).replace(/&/g, "&amp;").replace(/</g, "&lt;"); } }) },
    { getItem: () => null, setItem() {} },
    async () => ({ json: async () => ({ count: 0 }) }),
    () => summaries, async () => [], one || (async () => []),
    (id) => { asked.push(id); return text ? text(id) : Promise.resolve({ ok: true, json: async () => ({ id, case_text_redacted: `text of ${id}` }) }); },
    (c) => shown.push([c.id, c.case_text_redacted || ""]), { error() {} });
  const drawn = () => [...rows.innerHTML.matchAll(/class="case-item( active)?" data-row="(\d+)"[\s\S]*?class="case-item-id"[^>]*>([^<]*)</g)].map((m) => ({ active: !!m[1], row: +m[2], id: m[3] }));
  return { ...audit, list, rows, shown, asked, drawn };
}

const many = Array.from({ length: 5000 }, (_, i) => ({ id: `ncmec_2024_${String(i + 1).padStart(4, "0")}`, source: "NCMEC" }));
const opened = (id) => async (ids) => many.filter((c) => c.id === id && ids.includes(id));

(async () => {
  // Rows for a scroll position: 83 pixels each, 10 more on both sides, never outside the list.
  const { auditRowsInView, auditSortCases } = open({ summaries: [] });
  assert.deepStrictEqual(auditRowsInView(0, 830, 5000), [0, 20]);
  assert.deepStrictEqual(auditRowsInView(83 * 1000, 830, 5000), [990, 1020]);
  assert.deepStrictEqual(auditRowsInView(83 * 1000 + 40, 830, 5000), [990, 1021]);
  assert.deepStrictEqual(auditRowsInView(83 * 4990, 830, 5000), [4980, 5000]);
  assert.deepStrictEqual(auditRowsInView(-200, 830, 5000), [0, 18]);
  assert.deepStrictEqual(auditRowsInView(999999, 830, 3), [3, 3]);
  assert.deepStrictEqual(auditRowsInView(0, 830, 0), [0, 0]);

  // List order: source, year, number. An id with more parts is sorted as a whole.
  const order = ["ncmec_2024_002", "azicac_2012_001", "ncmec_2023_010", "sc_ag_2020_001", "ncmec_2024_001", "azicac_2011_003"];
  assert.deepStrictEqual(auditSortCases(order.map((id) => ({ id }))).map((c) => c.id),
    ["azicac_2011_003", "azicac_2012_001", "ncmec_2023_010", "ncmec_2024_001", "ncmec_2024_002", "sc_ag_2020_001"]);

  // 5,000 cases, 20 rows on the page. Scrolling changes them, and the last case is reached.
  const plain = open({ summaries: Promise.resolve(many) });
  await plain.loadCases();
  assert.strictEqual(plain.count(), 5000);
  assert.deepStrictEqual(plain.drawn().map((r) => r.row), Array.from({ length: 20 }, (_, i) => i));
  assert.ok(plain.list.innerHTML.includes(`height:${5000 * 83}px`));
  plain.list.scrollTop = 83 * 2500; plain.list.onscroll();
  assert.deepStrictEqual([plain.drawn()[0].id, plain.drawn().length], ["ncmec_2024_2491", 30]);
  plain.list.scrollTop = 83 * 4990; plain.list.onscroll();
  assert.strictEqual(plain.drawn().at(-1).id, "ncmec_2024_5000");

  // A click opens the case of its row, and only that row is marked.
  plain.list.onclick({ target: { closest: () => ({ dataset: { row: "4995" } }) } });
  await settle();
  assert.deepStrictEqual(plain.shown.at(-1), ["ncmec_2024_4996", "text of ncmec_2024_4996"]);
  assert.deepStrictEqual(plain.drawn().filter((r) => r.active).map((r) => r.id), ["ncmec_2024_4996"]);

  // A case found by search is far away: the list goes to its row.
  await plain.selectCase("ncmec_2024_0100");
  assert.strictEqual(plain.list.scrollTop, 83 * 99);
  assert.deepStrictEqual(plain.drawn().filter((r) => r.active).map((r) => r.row), [99]);

  // A link opens its case while the list is still loading. When the list comes, the case keeps its text and is not fetched again.
  const wait = later();
  const link = open({ search: "?case=ncmec_2024_3000", summaries: wait.promise, one: opened("ncmec_2024_3000") });
  const loading = link.loadCases();
  await settle();
  assert.deepStrictEqual(link.shown.at(-1), ["ncmec_2024_3000", "text of ncmec_2024_3000"]);
  assert.strictEqual(link.count(), 1);
  wait.done(many);
  await loading;
  assert.strictEqual(link.count(), 5000);
  assert.deepStrictEqual(link.asked, ["ncmec_2024_3000"]);
  assert.strictEqual(link.case("ncmec_2024_3000").case_text_redacted, "text of ncmec_2024_3000");
  assert.deepStrictEqual(link.drawn().filter((r) => r.active).map((r) => r.id), ["ncmec_2024_3000"]);

  // The text arrives after the list: it goes to its own case, not to the first one in the list.
  const words = later();
  const slow = open({ search: "?case=ncmec_2024_3000", summaries: Promise.resolve(many), one: opened("ncmec_2024_3000"), text: () => words.promise });
  await slow.loadCases();
  await settle();
  words.done({ ok: true, json: async () => ({ id: "ncmec_2024_3000", case_text_redacted: "late" }) });
  await settle();
  assert.strictEqual(slow.case("ncmec_2024_3000").case_text_redacted, "late");
  assert.strictEqual(slow.case("ncmec_2024_0001").case_text_redacted, undefined);
  assert.strictEqual(slow.count(), 5000);

  // The small request fails: the case opens once the list is there, as before. An unknown id opens nothing.
  const down = open({ search: "?case=ncmec_2024_3000", summaries: Promise.resolve(many), one: async () => { throw new Error("offline"); } });
  await down.loadCases();
  await settle();
  assert.deepStrictEqual(down.shown.at(-1), ["ncmec_2024_3000", "text of ncmec_2024_3000"]);
  const unknown = open({ search: "?case=no_such_case", summaries: Promise.resolve(many) });
  await unknown.loadCases();
  await settle();
  assert.deepStrictEqual([unknown.shown, unknown.asked], [[], []]);

  // Ids and sources are text, not HTML.
  const odd = open({ summaries: Promise.resolve([{ id: "a<b", source: "<i>X</i>" }]) });
  await odd.loadCases();
  assert.ok(!/a<b|<i>/.test(odd.rows.innerHTML) && odd.rows.innerHTML.includes(">a&lt;b</div>"), odd.rows.innerHTML);

  console.log("ok: audit list and links");
})().catch((error) => { console.error(error); process.exit(1); });
