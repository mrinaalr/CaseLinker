#!/usr/bin/env node
"use strict";

const fs = require("fs");
const path = require("path");

const html = fs.readFileSync(
  path.join(__dirname, "../../visualization/analysis.html"),
  "utf8"
);
const start = html.indexOf("<script>\n(function () {");
const end = html.lastIndexOf("})();");
if (start < 0 || end < 0) {
  console.error("could not find the ask script");
  process.exit(1);
}
let script = html.slice(start + "<script>\n".length, end);
// build() with the documents to read; filed says which court cases a release has. The page starts with both.
script += "\nglobalThis.__askBuild = function (q, documents, filed) { scope = documents || scope; filedAs = filed || {}; return build(q); };\nglobalThis.__askScope = scope;\n})();\n";

function el() {
  return {
    hidden: false,
    value: "",
    innerHTML: "",
    textContent: "",
    appendChild() {},
    addEventListener() {},
    classList: { add() {}, remove() {} },
    setAttribute() {},
  };
}
global.document = {
  getElementById: () => el(),
  createElement: () => el(),
  addEventListener() {},
};

eval(script);

// Print the query of [question, scope, filed] triples, for a test that runs them (tests/graphs/test_analysis_page_queries.py).
if (process.argv[2] === "--queries") {
  const asked = JSON.parse(fs.readFileSync(0, "utf8"));
  console.log(JSON.stringify(asked.map(([q, documents, filed]) => (globalThis.__askBuild(q, documents, filed) || {}).sparql)));
  process.exit(0);
}

if (globalThis.__askScope !== "all") throw new Error("the page no longer starts with press and court cases");
const build = (q) => globalThis.__askBuild(q, "press");

function sparql(q) {
  const t = build(q);
  if (!t) throw new Error("no template for: " + q);
  return t.sparql;
}

const notTip = sparql("Cases that do not involve a CyberTip");
if (!/FILTER NOT EXISTS \{ \?case uco-core:object \?noTip/.test(notTip)) {
  throw new Error("negation did not exclude a CyberTip:\n" + notTip);
}
if (/\?case uco-core:object \?tip \./.test(notTip)) {
  throw new Error("negation still requires a CyberTip:\n" + notTip);
}

const versus = sparql("Texas versus Florida");
if (!/FILTER\(\?st IN \("TX", "FL"\)\)/.test(versus) && !/FILTER\(\?st IN \("FL", "TX"\)\)/.test(versus)) {
  throw new Error("versus dropped a state:\n" + versus);
}

const perYear = sparql("How many sextortion cases are there per year");
if (!/GROUP BY \?year/.test(perYear)) {
  throw new Error("per year was not grouped:\n" + perYear);
}
if (/LIMIT 50/.test(perYear)) {
  throw new Error("per year is still a 50-case list:\n" + perYear);
}

const states = sparql("Which states have the most sextortion cases");
if (!/GROUP BY \?st/.test(states)) {
  throw new Error("which states was not grouped:\n" + states);
}

const district = sparql("How many cases in the Eastern District of Virginia");
if (!/jurisdiction\/eastern-district-of-virginia/.test(district)) {
  throw new Error("district fell through to the state:\n" + district);
}
if (/location\/[^"]*-va/.test(district)) {
  throw new Error("district still filters every Virginia place:\n" + district);
}

const west = sparql("How many cases in West Virginia");
if (!/-wv\(/.test(west)) {
  throw new Error("West Virginia collapsed to Virginia:\n" + west);
}

const list = build("sextortion cases");
if (!list || list.limited !== 50) {
  throw new Error("case list does not say it stops at 50");
}

const posPlace = (abbr) => new RegExp('\\?case dcterms:spatial \\?place \\. FILTER\\(REGEX\\(STR\\(\\?place\\), "/location/\\[\\^/\\]\\*-' + abbr + '\\(');
const negPlace = (abbr) => new RegExp('FILTER NOT EXISTS \\{ \\?case dcterms:spatial \\?noPlace \\. FILTER\\(REGEX\\(STR\\(\\?noPlace\\), "/location/\\[\\^/\\]\\*-' + abbr + '\\(');
const posPlat = (slug) => new RegExp('\\n    \\?case a cac:CACInvestigation \\. <[^>]*/platform/' + slug + '> a cac-core:DigitalSystemEntity \\.');
const negPlat = (slug) => new RegExp('FILTER NOT EXISTS \\{ \\?case a cac:CACInvestigation \\. <[^>]*/platform/' + slug + '> a cac-core:DigitalSystemEntity');

const tipFl = sparql("cases without a CyberTip in Florida");
if (!/FILTER NOT EXISTS \{ \?case uco-core:object \?noTip/.test(tipFl)) throw new Error("without a CyberTip did not exclude the CyberTip:\n" + tipFl);
if (!posPlace("fl").test(tipFl) || negPlace("fl").test(tipFl)) throw new Error("Florida was negated with the CyberTip:\n" + tipFl);

const snapTx = sparql("Sextortion cases that do not involve Snapchat in Texas");
if (!negPlat("snapchat").test(snapTx)) throw new Error("Snapchat was not excluded:\n" + snapTx);
if (!posPlace("tx").test(snapTx) || negPlace("tx").test(snapTx)) throw new Error("Texas was negated with Snapchat:\n" + snapTx);

const notTx = build("Cases not in Texas involving Snapchat");
if (!negPlace("tx").test(notTx.sparql)) throw new Error("not in Texas did not exclude Texas:\n" + notTx.sparql);
if (!posPlat("snapchat").test(notTx.sparql) || negPlat("snapchat").test(notTx.sparql)) throw new Error("Snapchat was negated with Texas:\n" + notTx.sparql);
if (!/not Texas/.test(notTx.how)) throw new Error("excluded state is not labeled 'not Texas': " + notTx.how);

// "Washington, D.C." is the district, a city is not the state it is named after, and "not" stays with its own word.
for (const q of ["How many cases in Washington, D.C.?", "How many cases in Washington DC?"]) {
  const dc = sparql(q);
  if (!posPlace("dc").test(dc) || posPlace("wa").test(dc)) throw new Error("D.C. was read as Washington State:\n" + dc);
}
if (!negPlace("dc").test(sparql("Cases not in Washington, D.C."))) throw new Error("not in D.C. did not exclude D.C.");
if (!posPlace("wa").test(sparql("How many cases in Washington State?"))) throw new Error("Washington State was lost");
if (build("How many cases in Kansas City?")) throw new Error("Kansas City was answered as a state");
const nyc = build("Sextortion cases in New York City");
if (posPlace("ny").test(nyc.sparql) || !/Read as New York City/.test(nyc.how)) throw new Error("New York City was read as the state:\n" + nyc.how);
const indiana = sparql("Cases in Indiana, not Indianapolis");
if (!posPlace("in").test(indiana) || negPlace("in").test(indiana)) throw new Error("not Indianapolis excluded Indiana:\n" + indiana);

const ranked = sparql("Which platforms appear most often");
for (const slug of ["online", "internet", "social-media", "chat"]) {
  if (!ranked.includes("platform/" + slug)) {
    throw new Error("named-platform ranking does not exclude " + slug + ":\n" + ranked);
  }
}
if (!/FILTER\(\?platform NOT IN/.test(ranked)) {
  throw new Error("named-platform ranking has no exclusion filter:\n" + ranked);
}

const internet = sparql("How many cases involve the internet");
if (!/platform\/internet/.test(internet)) {
  throw new Error("internet tag was not counted:\n" + internet);
}
if (/platforms#/.test(internet)) {
  throw new Error("internet was treated as a named platform class:\n" + internet);
}

const enticement = sparql("How many online enticement cases");
if (/platform\/online/.test(enticement)) {
  throw new Error("online enticement was read as the online tag:\n" + enticement);
}

const social = sparql("How many cases involve social media");
if (!/generic tag only/.test(social) || !/SocialMediaPlatform/.test(social)) {
  throw new Error("social media no longer splits tag from named apps:\n" + social);
}

const platOr = build("How many cases involve Snapchat or Kik?");
if (!/VALUES \?platAny \{/.test(platOr.sparql) || !/platform\/snapchat/.test(platOr.sparql) || !/platform\/kik/.test(platOr.sparql)) {
  throw new Error("Snapchat or Kik did not use VALUES:\n" + platOr.sparql);
}
if (!/ or /.test(platOr.how)) {
  throw new Error("Snapchat or Kik explanation does not say 'or': " + platOr.how);
}

const platAnd = build("How many cases involve Snapchat and Kik?");
if (/VALUES \?platAny/.test(platAnd.sparql) || !posPlat("snapchat").test(platAnd.sparql) || !posPlat("kik").test(platAnd.sparql)) {
  throw new Error("Snapchat and Kik did not require both:\n" + platAnd.sparql);
}

const yearOr = build("How many cases in 2019 or 2020?");
if (!/YEAR\(\?caseDate\) IN \(2019, 2020\)/.test(yearOr.sparql)) {
  throw new Error("2019 or 2020 dropped a year:\n" + yearOr.sparql);
}
if (!/2019 or 2020/.test(yearOr.how)) {
  throw new Error("2019 or 2020 explanation does not say 'or': " + yearOr.how);
}

const yearAnd = build("How many cases in 2019 and 2020?");
if (!/YEAR\(\?caseDate\) IN \(2019, 2020\)/.test(yearAnd.sparql)) {
  throw new Error("2019 and 2020 dropped a year:\n" + yearAnd.sparql);
}

const between = sparql("How many cases between 2018 and 2021?");
if (!/YEAR\(\?caseDate\) >= 2018 && YEAR\(\?caseDate\) <= 2021/.test(between)) {
  throw new Error("between 2018 and 2021 broke:\n" + between);
}

const since = sparql("How many cases since 2023?");
if (!/YEAR\(\?caseDate\) >= 2023/.test(since)) {
  throw new Error("since 2023 broke:\n" + since);
}

const unknownPlat = build("How many cases involve Telegram or Signal?");
if (!unknownPlat.unknownPlatforms || !unknownPlat.unknownPlatforms.includes("Signal")) {
  throw new Error("unknown platform Signal was not noted: " + JSON.stringify(unknownPlat.unknownPlatforms));
}

console.log("ask templates ok");
