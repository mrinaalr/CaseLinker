#!/usr/bin/env node
"use strict";

// The Search page keeps its filters in the URL so a cohort can be shared:
// filters -> query string -> filters must round-trip, a plain /search stays
// plain, and unknown values from a link are ignored, not applied.
const assert = require("assert");
const fs = require("fs");
const path = require("path");

const html = fs.readFileSync(path.join(__dirname, "../../visualization/search.html"), "utf8");
const block = html.match(/\/\/ search-url-state:start([\s\S]*?)\/\/ search-url-state:end/)[1];
const { searchStateToParams, parseSearchState } = new Function(
  block + "\nreturn { searchStateToParams, parseSearchState };"
)();

const FIELDS = [
  "case_topics", "severity_indicators", "platforms_used", "investigation_type",
  "source", "agencies_involved", "prosecution_outcome", "locations",
  "severity_phrases", "era_period",
];
const VALID = { platforms_used: ["Snapchat", "Kik"], source: ["NCMEC"] };
const parse = (search) => parseSearchState(search, VALID, FIELDS);
const toQuery = (state) => searchStateToParams(state, FIELDS.length);

// No filters at the default depth: the address stays a plain /search.
assert.strictEqual(toQuery({ depth: "3", constraints: {}, includeFacets: [] }), "");
assert.deepStrictEqual(parse(""), { depth: "3", constraints: {}, includeFacets: [], ignored: [] });

// Filters, a checked dimension and a non-default depth round-trip.
const state = {
  depth: "5",
  constraints: { platforms_used: ["Snapchat"] },
  includeFacets: ["platforms_used"],
};
const query = toQuery(state);
assert.ok(query.includes("max_depth=5"));
assert.ok(query.includes("include_facets=platforms_used"));
assert.deepStrictEqual(parse("?" + query), { ...state, ignored: [] });

// Depth "Full" has its own URL value, since the API query omits max_depth for it.
assert.strictEqual(toQuery({ depth: "", constraints: {}, includeFacets: [] }), "max_depth=full");
assert.strictEqual(parse("?max_depth=full").depth, "");

// Clear: filters gone, depth kept; back to plain /search when the depth is 3.
assert.strictEqual(toQuery({ depth: "3", constraints: {}, includeFacets: [] }), "");
assert.strictEqual(toQuery({ depth: "5", constraints: {}, includeFacets: [] }), "max_depth=5");

// Every dimension checked is written out, so a copied link restores the
// same checked boxes (the API query still omits it: absent means full order).
assert.strictEqual(
  toQuery({ depth: "3", constraints: {}, includeFacets: FIELDS }),
  "include_facets=" + FIELDS.join("%2C")
);
assert.deepStrictEqual(parse("?include_facets=" + FIELDS.join(",")).includeFacets, FIELDS);

// Unknown fields, values and depths from a link are ignored and reported;
// known values still apply, matched case-insensitively to their canonical form.
const mixed = parse(
  "?max_depth=99&include_facets=platforms_used,nope" +
    "&facet_constraints=" +
    encodeURIComponent(JSON.stringify({ platforms_used: ["snapchat", "MySpace"], bogus: ["x"] }))
);
assert.strictEqual(mixed.depth, "3");
assert.deepStrictEqual(mixed.constraints, { platforms_used: ["Snapchat"] });
assert.deepStrictEqual(mixed.includeFacets, ["platforms_used"]);
assert.deepStrictEqual(mixed.ignored, [
  "max_depth=99",
  "platforms_used=MySpace",
  "bogus",
  "include_facets=nope",
]);

// Malformed constraint JSON is ignored rather than breaking the page.
assert.deepStrictEqual(parse("?facet_constraints=not-json").ignored, ["facet_constraints"]);

// Only the three filter parameters are ever written, so an access key in
// state could not reach the address bar.
assert.ok(!toQuery({ ...state, accessKey: "secret" }).includes("secret"));

// The page wires the conversion in: restore on load, sync on every tree load.
assert.ok(html.includes("applySearchStateFromUrl();"));
assert.ok(html.includes("history.replaceState"));

console.log("search URL filters: ok");
