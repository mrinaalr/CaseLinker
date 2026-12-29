"""Words we use in place of a document's own.

Statutes, charging documents and press releases say "child pornography". The field says child sexual abuse
material, because the material is a record of abuse. Stored values and quoted passages keep the words of their
source, so they can be checked against it. Graph labels and pages say CSAM.
"""

import re

_CSAM = re.compile(r"\bchild\s+porn(?:ography|ographic\s+(?:images?|material|videos?))?\b", re.I)


def csam(text: str) -> str:
    """The text with CSAM for "child pornography" and "child porn"."""
    return _CSAM.sub("CSAM", text)
