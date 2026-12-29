#!/usr/bin/env node
"use strict";

// How /lifecycle orders and prints what a court case charges. Every case here is made up.
const assert = require("assert");
const fs = require("fs");
const path = require("path");

global.window = {};
eval(fs.readFileSync(path.join(__dirname, "../../visualization/assets/lifecycle-court.js"), "utf8"));
const { counts, span, before, matches, tally } = global.window.CourtMachines;
const on = (start, end = start) => ({ start, end });

assert.strictEqual(counts([1]), "count 1");
assert.strictEqual(counts([3, 1, 2, 5, 7, 8]), "counts 1–3, 5, 7, 8");
assert.strictEqual(span(on("2021-03-04")), "2021-03-04");
assert.strictEqual(span(on("2021-03", "2021-05-01")), "2021-03 to 2021-05-01");
assert.strictEqual(span(on(null)), "no single date");

assert.ok(before(on("2021-03-04"), on("2021-03-05")));
assert.ok(before(on("2020", "2021-02"), on("2021-03-05")));
assert.ok(!before(on("2021-03-01", "2021-04-01"), on("2021-03-05")), "overlapping spans have no order");
assert.ok(!before(on("2021-03"), on("2021-03-20")), "some day of a month is not before a day in it");
assert.ok(!before(on("2021-03-20"), on("2021")), "a day is not before the year it is in");
assert.ok(!before(on("2021-03-04"), on("2021-03-04")));
assert.ok(!before(on(null), on("2021-03-04")) && !before(on("2021-03-04"), on(null)));

const c = { offenses: [{ offense: "a", platforms: ["Discord"] }, { offense: "a", platforms: [] }], stages: [{ stage: "indicted" }] };
assert.ok(matches(c, {}) && matches(c, { offense: "a", platform: "Discord", stage: "indicted" }));
assert.ok(!matches(c, { offense: "b" }) && !matches(c, { platform: "Kik" }) && !matches(c, { stage: "sentenced" }));
assert.deepStrictEqual(tally([c, c], x => x.offenses.map(o => o.offense)), [["a", 2]]);
console.log("court machines: ok");
