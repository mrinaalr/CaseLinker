#!/usr/bin/env node
"use strict";

// The Sources page: court filings are one source with a card of their own, court cases never enter the case total,
// and the number of sources is the API's.
const assert = require("assert");
const fs = require("fs");
const path = require("path");

const page = fs.readFileSync(path.join(__dirname, "../../visualization/sources.html"), "utf8");
const script = page.slice(page.indexOf("// ---- Presentation"), page.indexOf("function srcBindFind()"));
const search = require("../../visualization/assets/sources-search.js");

async function draw({ query = "", court = 347, count = 76, ok = true } = {}) {
  const nodes = {};
  const node = (id) => (nodes[id] = nodes[id] || { textContent: "", innerHTML: "", value: "", classList: { toggle() {} } });
  node("src-filter").value = query;
  const document = { getElementById: (id) => (/^(src-type|src-eyebrow)$/.test(id) ? null : node(id)), querySelector: () => null };
  const stats = { total_cases: court, date_range: { start: "2016-12-14", end: "2026-12-09" } };
  const press = [
    { name: "Many", description: "", caseCount: 6000, yearMin: 2010, yearMax: 2026 },
    { name: "Few", description: "", caseCount: 5, yearMin: 1992, yearMax: 2020 },
  ];
  await new Function("document", "window", "caselinkerFetch", "press", "count", `${script}
    srcState.count = count; displaySources(press); return loadCourtCard();`)(
    document, { CaseLinkerSourceSearch: search }, () => Promise.resolve({ ok, json: () => stats }), press, count);
  return {
    cards: [...nodes["source-list"].innerHTML.matchAll(/src-card__name">(?:<a[^>]*>)?([^<]+)/g)].map((m) => m[1]),
    html: nodes["source-list"].innerHTML,
    totals: ["stat-sources", "stat-cases", "stat-span"].map((id) => nodes[id].textContent),
    status: nodes["src-status"].textContent,
  };
}

(async () => {
  const name = "PACER / RECAP – Federal court filings";
  const totals = ["76", "6,005", "1992–2026"];
  const all = await draw();
  assert.deepStrictEqual(all.cards, ["Many", name, "Few"]); // by case count
  assert(/>347<small>court cases</.test(all.html) && /2016–2026/.test(all.html));
  assert.deepStrictEqual([all.totals, all.status], [totals, "76 sources, sorted by case count"]);

  for (const without of [await draw({ court: 0 }), await draw({ ok: false })]) {
    assert.deepStrictEqual([without.cards, without.totals], [["Many", "Few"], totals]);
  }
  const found = await draw({ query: "recap" });
  assert.deepStrictEqual([found.cards, found.totals, found.status], [[name], totals, "1 of 76 sources"]);
  assert.strictEqual((await draw({ count: null })).status, "3 sources, sorted by case count"); // an older cached answer has no count
  console.log("sources page: ok");
})();
