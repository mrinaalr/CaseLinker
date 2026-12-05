"""Sources page search: name, short label, site, and Tab completion.

The people and agencies in the fixture are made up. Node runs the same file the page loads.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "visualization" / "assets" / "sources-search.js"
PAGE = ROOT / "visualization" / "sources.html"

NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _run(script: str) -> str:
    proc = subprocess.run(
        [NODE, "-e", script],
        check=False,
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def test_page_uses_the_search_module():
    html = PAGE.read_text(encoding="utf-8")
    assert "sources-search.js" in html
    assert "srcBindFind" in html
    assert "CaseLinkerSourceSearch" in html


def test_short_label_ranks_ahead_of_a_description_mention():
    out = _run(r"""
const s = require("./visualization/assets/sources-search.js");
const rules = [
  ["Harbor Police Department", ["HPD"]],
  ["National Center for Missing", ["NCMEC"]],
];
const harbor = { name: "Harbor Police Department – notices", url: "https://harbor.example/news", description: "Local notices." };
const center = { name: "National Center for Missing Children", url: "https://center.example/", description: "HPD is mentioned here only." };
const q = "hpd";
if (s.rank(harbor, q, rules) !== 0) process.exit(2);
if (s.rank(center, q, rules) == null || s.rank(center, q, rules) <= s.rank(harbor, q, rules)) process.exit(3);
const done = s.completion(harbor, q);
if (!done || done.fill !== harbor.name || done.rest.indexOf(harbor.name) === -1) process.exit(4);
console.log("ok");
""")
    assert out.strip() == "ok"


def test_a_name_prefix_completes_the_rest_of_that_name():
    out = _run(r"""
const s = require("./visualization/assets/sources-search.js");
const card = { name: "Harbor Police Department – notices", url: "https://harbor.example/news", description: "" };
const c = s.completion(card, "Harbor Po");
if (!c || c.fill !== card.name || c.rest !== "lice Department – notices") process.exit(2);
if (s.completion(card, card.name) !== null) process.exit(3);
const other = { name: "Other Agency", url: "https://other.example", description: "nothing" };
if (s.rank(other, "zzzz", []) !== null) process.exit(4);
console.log("ok");
""")
    assert out.strip() == "ok"
