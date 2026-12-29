#!/usr/bin/env node
"use strict";

// How the pages print a value read from a court filing, and who states it.
const assert = require("assert");
const fs = require("fs");
const path = require("path");

global.window = {};
global.location = { hostname: "localhost", pathname: "/", search: "" };
global.document = { readyState: "loading", addEventListener() {}, createElement: () => ({}), head: { appendChild() {} } };
eval(fs.readFileSync(path.join(__dirname, "../../visualization/assets/v4.js"), "utf8"));
const { factValue, standing, csam } = global.window.CL;

assert.strictEqual(factValue('{"defendant": 1, "months": 120}'), "defendant 1 · 120 months");
assert.strictEqual(factValue({ start: "2016-08", end: "2022-02" }), "2016-08 to 2022-02");
assert.strictEqual(factValue({ start: "2021-03-04", end: "2021-03-04" }), "2021-03-04");
assert.strictEqual(factValue('{"defendant": 1, "life": true}'), "defendant 1 · life");
assert.strictEqual(factValue({ offense: "conspiracy", statute: null }), "conspiracy");
assert.strictEqual(factValue("Snapchat"), "Snapchat");
assert.strictEqual(standing("JUDICIAL_FINDING"), "found by the court");
assert.strictEqual(standing("UNKNOWN"), "");
assert.strictEqual(standing("SOMETHING_NEW"), "something new");
assert.strictEqual(factValue({ offense: "possession of child pornography", statute: "18 U.S.C. 2252A" }), "possession of CSAM · 18 U.S.C. 2252A");
assert.strictEqual(factValue({ what: "device_seizure", device: "laptop" }), "device seizure · laptop");
for (const [text, said] of [["Child Porn possession", "CSAM possession"], ["child  pornographic images", "CSAM"], ["adult pornography", "adult pornography"], ["a child pornographer", "a child pornographer"], [null, ""], [3, "3"]]) {
  assert.strictEqual(csam(text), said);
}
console.log("court values: ok");
