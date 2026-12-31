#!/usr/bin/env node
"use strict";

// How the Audit page prints the values of a case: a charge as its words and count, and never as "[object Object]".
const assert = require("assert");
const fs = require("fs");
const path = require("path");

const read = (file) => fs.readFileSync(path.join(__dirname, "../../visualization", file), "utf8");
const escape = (text) => String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
global.window = {};
global.location = { hostname: "localhost", pathname: "/", search: "" };
global.document = {
  readyState: "loading", addEventListener() {}, head: { appendChild() {} },
  createElement: () => ({ set textContent(text) { this.innerHTML = escape(text); } }),
};
eval(read("assets/v4.js"));

const page = read("audit.html");
const between = (from, to) => page.slice(page.indexOf(from), page.indexOf(to, page.indexOf(from)));
const { formatValue, renderFeatureItem } = new Function("CL", "document", `
  ${between("function shownValue(", "function renderRawCaseText(")}
  ${between("function escapeHtml(", "function auditParseArrayField(")}
  return { formatValue, renderFeatureItem };`)(global.window.CL, global.document);

// A list of objects: the count is printed when it is above 1.
assert.strictEqual(
  formatValue([{ count: 2, charge: "possession" }, { count: 1, charge: "enticement of a minor" }, { count: null, charge: "coercion" }]),
  "[possession (2 counts), enticement of a minor, coercion]");
// Our word for the material, with the words of the release on hover, as in every other field.
assert.strictEqual(
  formatValue([{ count: 3, charge: "possession of child pornography" }]),
  '[<span title="In the document: possession of child pornography (3 counts)">possession of CSAM (3 counts)</span>]');
assert.strictEqual(formatValue([{ count: 1, charge: "<br /> of \"production\"" }]), "[&lt;br /&gt; of \"production\"]");
assert.strictEqual(formatValue([{ count: 1, charge: "" }, { count: 4, charge: null }]), formatValue([]));
assert.strictEqual(formatValue([{ min: 13, max: 15 }]), '[{"min":13,"max":15}]');

// Lists of words and numbers, and an empty list, print as before.
assert.strictEqual(formatValue(["Seven Years", "10 years supervised release", " ", null, "$12,000"]), "[Seven Years, 10 years supervised release, $12,000]");
assert.strictEqual(formatValue([13, 15]), "[13, 15]");
assert.strictEqual(formatValue([]), '<span class="feature-value-null">null</span>');

// The whole field, as the page draws it.
const outcome = { charges: [{ count: 2, charge: "possession" }], booking_status: "sentenced", jail: null, sentences: [] };
const shown = renderFeatureItem("Prosecution Outcome", outcome).replace(/<div class="nested-item">/g, "\n").replace(/<[^>]*>/g, "");
assert.strictEqual(shown, "Prosecution Outcome:\ncharges: [possession (2 counts)]\nbooking_status: sentenced");
console.log("audit values: ok");
