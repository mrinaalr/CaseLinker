"""Every repo("...") link on the crash-course page must name a file or folder in the repository."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "visualization" / "crash-course.html"


def _targets():
    targets = re.findall(r'repo\("([^"]+)"', PAGE.read_text(encoding="utf-8"))
    assert targets, "no repo() links found on the crash-course page"
    return targets


def _heading_slugs(md_path):
    """GitHub-style anchor slugs for the headings in a Markdown file."""
    slugs = set()
    for line in md_path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"#{1,6}\s+(.*)", line)
        if m:
            text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", m.group(1).strip())
            text = re.sub(r"[^\w\- ]", "", text.lower())
            slugs.add(text.replace(" ", "-"))
    return slugs


def test_every_crash_course_repo_link_exists():
    targets = _targets()
    missing = sorted({t for t in targets
                      if not (ROOT / t.split("#", 1)[0]).exists()})
    assert not missing, f"repo links point to missing repository paths: {missing}"


def test_every_crash_course_repo_anchor_is_a_heading():
    missing = []
    for t in _targets():
        path, _, anchor = t.partition("#")
        md = ROOT / path
        if anchor and md.is_file() and anchor not in _heading_slugs(md):
            missing.append(t)
    assert not missing, f"repo anchors name headings that do not exist: {sorted(set(missing))}"
