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
const { factValue, standing } = global.window.CL;

assert.strictEqual(factValue('{"defendant": 1, "months": 120}'), "defendant 1 · 120 months");
assert.strictEqual(factValue({ start: "2016-08", end: "2022-02" }), "2016-08 to 2022-02");
assert.strictEqual(factValue({ start: "2021-03-04", end: "2021-03-04" }), "2021-03-04");
assert.strictEqual(factValue('{"defendant": 1, "life": true}'), "defendant 1 · life");
assert.strictEqual(factValue({ offense: "conspiracy", statute: null }), "conspiracy");
assert.strictEqual(factValue("Snapchat"), "Snapchat");
assert.strictEqual(standing("JUDICIAL_FINDING"), "found by the court");
assert.strictEqual(standing("UNKNOWN"), "");
assert.strictEqual(standing("SOMETHING_NEW"), "something new");
console.log("court values: ok");
