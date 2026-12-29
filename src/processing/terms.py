"""What we call child sexual abuse material, and what each document calls it.

Statutes, charging documents and many press releases say "child pornography". We say CSAM, because the material
is a record of abuse. Stored values and quoted passages keep the words of their source; graph labels and pages
say CSAM. ``wording`` counts what a document itself says, so the change of words can always be accounted for.
"""

from __future__ import annotations

import re
from typing import Dict

_PORNOGRAPHY = r"child(?:ren)?\s+porn(?:ography|ographic\s+(?:images?|materials?|videos?))?|kiddie\s+porn(?:ography)?"
_CSAM = re.compile(rf"\b(?:{_PORNOGRAPHY})\b", re.I)

_CHILD, _FILE = r"(?:child(?:ren)?|minors?|juveniles?)", r"(?:(?:visual\s+)?depictions?|images?|videos?|photo\w*|materials?|files?|content)"
_OF, _FEW = r"(?:of|depicting|involving|showing|portraying|containing)", r"(?:[\w-]+\s+){0,3}"
_WORDINGS = re.compile(
    r"\b(?:"
    r"(?P<csam>CSAM|child(?:ren)?\s+sexual(?:ly)?\s+abus(?:e|ive)\s+materials?)|"
    rf"(?P<child_pornography>{_PORNOGRAPHY})|"
    r"(?P<exploitation_material>CSEM|child(?:ren)?\s+(?:sexual\s+)?exploitation\s+(?:materials?|images?|videos?))|"
    r"(?P<abuse_images>(?:child\s+sexual\s+abuse|child\s+(?:sex\s+)?abuse)\s+(?:images?|imagery|videos?)|(?:images?|videos?)\s+of\s+child\s+sexual\s+abuse)|"
    rf"(?P<sexually_explicit>sexually\s+explicit\s+{_FILE}\s+{_OF}\s+{_FEW}{_CHILD}|{_FILE}\s+{_OF}\s+{_FEW}{_CHILD}\s+{_FEW}(?:in\s+)?sexually\s+explicit)"
    r")\b",
    re.I,
)
WORDINGS = tuple(_WORDINGS.groupindex)


def csam(text: str) -> str:
    """The text with CSAM for "child pornography" and "child porn"."""
    return _CSAM.sub("CSAM", text)


def wording(text: str) -> Dict[str, int]:
    """How many times the text uses each way of naming the material. Names it does not use are left out."""
    counts: Dict[str, int] = {}
    for found in _WORDINGS.finditer(text or ""):
        counts[found.lastgroup] = counts.get(found.lastgroup, 0) + 1
    return counts
