"""The assistant's SELECT reads three tables, by column, and for a few seconds at most."""

from __future__ import annotations

import sqlite3
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "run"))
import question_sql  # noqa: E402
from test_local_access_peer import DEFAULT as main  # noqa: E402

ALLOWED = [
    "SELECT COUNT(*) FROM cases",
    "SELECT source, COUNT(*) AS n FROM cases GROUP BY source ORDER BY n DESC LIMIT 10",
    "SELECT source, COUNT(*) total_cases FROM cases GROUP BY source ORDER BY total_cases DESC",
    "SELECT c.id, c.date_start FROM cases c WHERE c.platforms_used ILIKE '%Snapchat%' AND c.date_start >= '2020-01-01'",
    "SELECT COUNT(DISTINCT cases.id) FROM cases WHERE LOWER(extracted_features) LIKE '%sextortion%'",
    "SELECT substr(date_start, 1, 4) AS yr, COUNT(*) FROM cases WHERE date_start IS NOT NULL GROUP BY yr HAVING COUNT(*) > 5",
    "SELECT EXTRACT(YEAR FROM date_start::date) AS y, AVG(victim_count) FROM cases GROUP BY 1",
    "SELECT SUM(CASE WHEN case_topics LIKE '%csam%' THEN 1 ELSE 0 END) AS csam FROM cases",
    "SELECT CAST(victim_count AS INTEGER) FROM cases WHERE id IN (SELECT press_case_id FROM document_case_links)",
    "SELECT COUNT(*) FROM document_cases AS d JOIN document_case_links AS l ON d.id = l.case_id JOIN cases p ON p.id = l.press_case_id",
    "SELECT 100.0 * SUM(victim_count) / COUNT(*) FROM cases",
    "SELECT source AS s, COUNT(*) AS n FROM cases GROUP BY s HAVING COUNT(*) > 1 ORDER BY lower(s), n",
    "SELECT source FROM cases WHERE notes = 'row_to_json(c) from pg_class, it''s text'",
]
REFUSED = [
    # a whole row holds the source text
    "SELECT row_to_json(c) FROM cases c", "SELECT c::text FROM cases c", "SELECT c FROM cases c", "SELECT cases FROM cases",
    "SELECT CAST(c AS text) FROM cases c", "SELECT max(c::text) FROM cases AS c", "SELECT c.row_to_json FROM cases c", "SELECT c.text FROM cases c",
    "SELECT id AS to_json, c.to_json FROM cases c", "SELECT method FROM cases method", "SELECT year FROM cases year", "SELECT x FROM cases, lower(cases::text) x",
    "SELECT id FROM cases c WHERE c::text LIKE '%a%'", "SELECT c.* FROM cases c", "SELECT ALL * FROM cases", "SELECT id, * FROM cases",
    # a string Postgres would end elsewhere, a cast to anything but a plain type
    r"SELECT id AS e FROM cases WHERE notes = e'\' OR cases::text LIKE '", "SELECT id AS regclass, notes::regclass FROM cases",
    # other tables and functions
    "SELECT id FROM cases, pg_class", "SELECT id FROM cases WHERE id IN (SELECT usename FROM pg_stat_replication)", "SELECT pg_read_file('x') FROM cases",
    "SELECT id FROM cases JOIN extraction_runs e ON true", "SELECT id FROM cases, generate_series(1, 9) g", "SELECT current_user FROM cases",
    "SELECT current_setting('x') FROM cases", "SELECT 'x'::regclass FROM cases", "SELECT query_to_xml('x', true, true, '') FROM cases", "SELECT load_extension('x') FROM cases",
    "SELECT id FROM public.cases", 'SELECT "raw_data" FROM cases', "SELECT $$x$$ FROM cases", "SELECT document_version_id FROM cases",
    # a hidden column does not open up when another column takes its name
    "SELECT id AS document_version_id, document_version_id FROM cases", "SELECT id AS document_version_id FROM cases WHERE document_version_id = 'x'",
    "SELECT id document_version_id, max(document_version_id) FROM cases",
    # features filter, and are never read
    "SELECT x.y FROM cases JOIN (SELECT id, extracted_features AS y FROM cases) x ON x.id = cases.id", "SELECT id FROM cases ORDER BY extracted_features",
    "SELECT t.n FROM cases JOIN (SELECT COUNT(*) AS n FROM cases) t ON true", "SELECT id FROM (cases)", "SELECT id FROM cases, LATERAL lower('x') y",
    # too many tables
    "SELECT COUNT(*) FROM cases a, cases b, cases c, cases d",
]


@pytest.mark.parametrize("sql", ALLOWED)
def test_ordinary_questions_pass(sql):
    main._nl_validate_select_sql(sql)


@pytest.mark.parametrize("sql", REFUSED)
def test_everything_else_is_refused(sql):
    with pytest.raises(ValueError):
        question_sql.check(sql)


def test_a_slow_question_is_stopped_and_cannot_write(tmp_path, monkeypatch):
    path = tmp_path / "t.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE cases (id TEXT, source TEXT)")
        db.executemany("INSERT INTO cases VALUES (?, 's')", [(str(n),) for n in range(3000)])
    monkeypatch.setattr(question_sql, "TIME_LIMIT_S", 0.3)
    run = lambda sql: main._nl_execute_cases_select(sql, use_postgres=False, sqlite_path=str(path))
    assert run("SELECT COUNT(*) AS n FROM cases") == [{"n": 3000}]
    began = time.monotonic()
    with pytest.raises(sqlite3.OperationalError):
        run("SELECT COUNT(*) FROM cases a, cases b, cases c WHERE a.id > b.id AND b.id > c.id")
    assert time.monotonic() - began < 3
    monkeypatch.setattr(main, "_nl_validate_select_sql", lambda sql: sql)
    with pytest.raises(sqlite3.OperationalError):
        run("DELETE FROM cases")
