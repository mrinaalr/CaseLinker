#!/usr/bin/env node
"use strict";

// The corpus line on the home page: court cases are counted beside the releases, and not mentioned when there are none.
const assert = require("assert");
const fs = require("fs");
const path = require("path");

const page = fs.readFileSync(path.join(__dirname, "../../visualization/home.html"), "utf8");
const script = page.match(/<script>\s*(fetch\('\/api\/stats'\)[\s\S]*?)<\/script>/)[1];
assert(/<span id="court" hidden>/.test(page)); // hidden until the totals arrive

async function line(corpus) {
  const nodes = ["total_cases", "court_cases", "unique_features"].map((key) => ({ key, textContent: "", getAttribute: () => key }));
  const court = { hidden: true };
  const document = { querySelectorAll: () => nodes, getElementById: () => court };
  const answer = { total_cases: corpus && corpus.pacer ? 14638 : 14564, unique_features: 348821, corpus }; // with the court cases that have no release
  new Function("fetch", "document", script)(() => Promise.resolve({ ok: true, json: () => answer }), document);
  await new Promise(setImmediate);
  return [court.hidden, ...nodes.map((node) => node.textContent)];
}

(async () => {
  assert.deepStrictEqual(await line({ press: 14564, pacer: 347, linked: 410 }), [false, "14,564", "347", "348,821"]);
  assert.deepStrictEqual(await line({ press: 14564, pacer: 0, linked: 0 }), [true, "14,564", "", "348,821"]);
  assert.deepStrictEqual(await line(undefined), [true, "14,564", "", "348,821"]);
  console.log("home stats: ok");
})();
