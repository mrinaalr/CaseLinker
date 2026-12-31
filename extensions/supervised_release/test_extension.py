"""supervised_release: now a stored core field, so the rehearsal extension is retired.

Imposed supervised-release terms are stored as `supervised_release`; the
statutory ceiling is not. See `extensions/README.md`. The extension copy is
kept as a regression check that the manifest gate refuses to re-declare a
field that CaseLinker already gates.
"""
from caselinker_mcp import repair_expand

SAMPLE = (
    "He was sentenced to 5 years of supervised release. "
    "The charge carries a maximum of 3 years of supervised release."
)


def test_stored_field_is_refused_by_the_extension_gate():
    out = repair_expand.rehearse_extension("supervised_release", [{"case_id": "sample", "text": SAMPLE}])
    assert out["kept"] == []
    assert "supervised_release is already gated by CaseLinker; leave it out of FIELDS" in out["errors"]
