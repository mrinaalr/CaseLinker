import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "collector"))

from resolve_press_urls import clean_doj_api_body


def test_list_items_are_kept_in_order():
    html = "<p>Sentenced:</p><ul><li>A, 120 months.</li><li>B, 60 months.</li></ul>"
    assert clean_doj_api_body(html) == "Sentenced:\n\nA, 120 months.\n\nB, 60 months."


def test_headings_are_kept_in_order():
    html = "<h2>Sentencing</h2><p>A was sentenced.</p>"
    assert clean_doj_api_body(html) == "Sentencing\n\nA was sentenced."


def test_blockquotes_are_kept_in_order():
    html = "<p>He wrote:</p><blockquote>Send it.</blockquote>"
    assert clean_doj_api_body(html) == "He wrote:\n\nSend it."


def test_bare_div_text_around_paragraph_is_kept():
    html = "<div>Before.<p>A was sentenced.</p>After.</div>"
    assert clean_doj_api_body(html) == "Before.\n\nA was sentenced.\n\nAfter."


def test_nested_list_items_are_kept_without_duplication():
    html = "<p>Charges:</p><ul><li>A<ul><li>Count 1</li></ul></li></ul>"
    assert clean_doj_api_body(html) == "Charges:\n\nA\n\nCount 1"


def test_paragraph_inside_list_item_is_not_duplicated():
    html = "<p>Sentenced:</p><ul><li><p>A, 120 months.</p></li></ul>"
    assert clean_doj_api_body(html) == "Sentenced:\n\nA, 120 months."


def test_list_inside_paragraph_stays_single_block():
    html = "<p>Sentenced:<ul><li>A, 120 months.</li></ul></p>"
    assert clean_doj_api_body(html) == "Sentenced: A, 120 months."


def test_list_inside_table_cell_is_not_duplicated():
    html = "<p>X</p><table><tr><td>A</td><td><ul><li>Count 1</li></ul></td></tr></table>"
    assert clean_doj_api_body(html) == "X\n\nA | Count 1"


def test_plain_text_with_br_uses_fallback():
    html = "A was sentenced.<br>The FBI investigated."
    assert clean_doj_api_body(html) == "A was sentenced.\nThe FBI investigated."
