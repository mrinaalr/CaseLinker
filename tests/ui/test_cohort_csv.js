#!/usr/bin/env node
"use strict";

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const csv = require("../../visualization/assets/cohort-csv.js");

const row = (id, more) => Object.assign({ id, source: "NCMEC", source_url: "https://example.org/" + id }, more);

async function main() {
  // One line per case, lists joined, quotes and commas escaped, empty stays empty.
  const text = csv.toCsv([
    row("a_2024_001", {
      platforms_used: ["Snapchat", "Kik"],
      agencies_involved: ['Office "A", Unit 1', "Garda Síochána"],
      date_start: "2024-01-02",
      date_end: null,
    }),
    row("a_2024_002", { agencies_involved: ["-Example Police"] }),
  ]);
  const lines = text.split("\r\n");
  assert.strictEqual(lines.length, 4);
  assert.ok(lines[0].startsWith("\ufeffcase_id,source,date_start,"));
  assert.strictEqual(
    lines[1],
    'a_2024_001,NCMEC,2024-01-02,,Snapchat | Kik,,,,,"Office ""A"", Unit 1 | Garda Síochána",' +
      "https://example.org/a_2024_001,https://w3id.org/caselinker/resource/case/a_2024_001"
  );
  assert.ok(lines[2].includes(",'-Example Police,"), "a spreadsheet would read this as a formula");

  // 1,201 cases take three requests and keep their order, whatever order the server answers in.
  const ids = Array.from({ length: 1201 }, (_, i) => "case_" + i);
  const sizes = [];
  const got = await csv.summariesFor(ids, async (batch) => {
    sizes.push(batch.length);
    return { summaries: batch.map((id) => row(id)).reverse() };
  });
  assert.deepStrictEqual(sizes, [500, 500, 201]);
  assert.deepStrictEqual(got.map((s) => s.id), ids);

  // A missing case stops the download.
  await assert.rejects(csv.summariesFor(["x", "y"], async () => ({ summaries: [row("x")] })), /No summary for y/);

  assert.strictEqual(csv.fileName("Matching cases", ["Snapchat"], 534), "caselinker-matching-cases-snapchat-534.csv");
  assert.strictEqual(csv.fileName("", [], 3), "caselinker-cohort-3.csv");

  // The page loads the script and has the button.
  const html = fs.readFileSync(path.join(__dirname, "../../visualization/search.html"), "utf8");
  assert.ok(html.includes("/viz-assets/cohort-csv.js"));
  assert.ok(html.includes('id="cohort-modal-csv"'));

  console.log("cohort CSV: ok");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
