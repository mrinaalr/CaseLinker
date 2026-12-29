"""Relative links in tracked Markdown files resolve against git ls-files (#206)."""

from __future__ import annotations

import posixpath
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]

_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
_REF_LINK_RE = re.compile(r"^\s*\[[^\]]+\]:\s*(\S+)", re.MULTILINE)
_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


def _without_fenced_blocks(text: str) -> str:
    kept: list[str] = []
    fence: str | None = None
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            marker = stripped[:3]
            if fence is None:
                fence = marker
            elif marker == fence:
                fence = None
            continue
        if fence is None:
            kept.append(line)
    return "\n".join(kept)


def _link_targets(text: str) -> list[str]:
    targets = [m.group(1).strip() for m in _LINK_RE.finditer(text)]
    targets.extend(m.group(1).strip() for m in _REF_LINK_RE.finditer(text))
    cleaned = []
    for target in targets:
        if target.startswith("<") and ">" in target:
            cleaned.append(target[1 : target.index(">")])
        elif target:
            cleaned.append(target.split()[0])
    return cleaned


def test_relative_links_in_tracked_markdown_files_resolve():
    tracked = set(
        subprocess.run(
            ["git", "-c", "core.quotepath=false", "ls-files", "-z"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        ).stdout.split("\0")
    ) - {""}
    tracked_dirs = set()
    for path in tracked:
        parts = path.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            tracked_dirs.add("/".join(parts[:i]))

    broken: list[tuple[str, str]] = []
    for md in sorted(p for p in tracked if p.lower().endswith(".md")):
        text = _without_fenced_blocks((ROOT / md).read_text(encoding="utf-8"))
        for target in _link_targets(text):
            if not target or target.startswith(("#", "//")) or _SCHEME_RE.match(target):
                continue
            path_part = unquote(urlsplit(target).path)
            if not path_part or path_part.startswith("/"):
                continue
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(md), path_part))
            if resolved not in tracked and resolved not in tracked_dirs:
                broken.append((md, target))

    assert not broken, f"dead relative links (markdown file, target): {broken}"
