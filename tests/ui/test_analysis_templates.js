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
    querySelectorAll: () => [],
  };
}
const domReady = [];
global.document = {
  getElementById: () => el(),
  createElement: () => el(),
  addEventListener(type, fn) {
    if (type === "DOMContentLoaded") domReady.push(fn);
  },
};
let facetResponse = () => Promise.reject(new Error("offline"));
global.CL = {
  qs: () => "",
  fmt: (n) => String(n),
  json(url) {
    if (url === "/api/facet-distinct") return facetResponse();
    return Promise.resolve(null);
  },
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

(async () => {
  // When /api/facet-distinct fails, existing platforms still work and unknown ones do not match.
  for (const fn of domReady) fn();
  await new Promise((r) => setImmediate(r));
  const fallbackInternet = sparql("How many cases involve the internet");
  if (!/platform\/internet/.test(fallbackInternet)) {
    throw new Error("fallback lost hand-typed 'the internet':\n" + fallbackInternet);
  }
  const beforeApi = build("How many cases involve MeetMe?");
  if (beforeApi) {
    throw new Error("expected MeetMe not to match before API load");
  }

  // When /api/facet-distinct returns new platforms, they are understood without clobbering existing entries.
  facetResponse = () =>
    Promise.resolve({
      facets: {
        platforms_used: {
          values: ["Google Photos", "Cash App", "MeetMe", "X"],
        },
      },
    });
  for (const fn of domReady) fn();
  await new Promise((r) => setImmediate(r));

  const meetme = sparql("How many cases involve MeetMe?");
  if (!/platform\/meetme/.test(meetme)) {
    throw new Error("API platform MeetMe did not match platform/meetme:\n" + meetme);
  }
  const gphotos = sparql("How many cases involve Google Photos?");
  if (!/platform\/google-photos/.test(gphotos)) {
    throw new Error("API platform Google Photos did not match platform/google-photos:\n" + gphotos);
  }
  const cashapp = sparql("How many cases involve Cash App?");
  if (!/platform\/cash-app/.test(cashapp)) {
    throw new Error("API platform Cash App did not match platform/cash-app:\n" + cashapp);
  }
  if (build("How many cases involve X?")) {
    throw new Error("API response overwrote existing null mapping for X");
  }
  if (!/platform\/internet/.test(sparql("How many cases involve the internet"))) {
    throw new Error("API response lost hand-typed 'the internet'");
  }

  console.log("ask templates ok");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
