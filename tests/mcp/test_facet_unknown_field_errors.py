"""A facet filter with an unknown field name or broken JSON is an error, not "no filter" (#193)."""

from __future__ import annotations

import pytest

from caselinker_mcp.facet_local import _parse_constraints, _parse_include_facets


def test_unknown_or_malformed_facet_filter_raises():
    # "platform" is the case-ids filter name; the facet tree field is "platforms_used".
    with pytest.raises(ValueError, match="Unknown facet_constraints field"):
        _parse_constraints('{"platform":["Snapchat"]}')
    with pytest.raises(ValueError, match="must be a JSON object"):
        _parse_constraints("notjson")
    with pytest.raises(ValueError, match="Unknown include_facets field"):
        _parse_include_facets("platform")
    # Empty input still means no filter / default order.
    assert _parse_constraints("") == {}
    assert _parse_include_facets("") is None
