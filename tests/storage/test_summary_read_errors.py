"""Postgres summary reads return pooled connections when a query fails."""

from unittest.mock import Mock

import psycopg2
import pytest

from caselinker.storage import storage_postgres


@pytest.mark.parametrize(
    ("method", "args"),
    [("get_cases_slim_chunk", (0, 10)), ("get_cases_by_ids", (["synthetic_case"],)), ("get_all_cases", ())],
)
@pytest.mark.parametrize("cursor_fails", [False, True])
def test_summary_error_returns_postgres_connection(monkeypatch, method, args, cursor_fails):
    store = storage_postgres.CaseStorage.__new__(storage_postgres.CaseStorage)
    connection = Mock()
    cursor = connection.cursor.return_value
    failure = psycopg2.OperationalError("synthetic database read failure")
    if cursor_fails:
        connection.cursor.side_effect = failure
    else:
        cursor.execute.side_effect = failure
    return_connection = Mock()
    monkeypatch.setattr(storage_postgres, "get_connection", lambda: connection)
    monkeypatch.setattr(storage_postgres, "return_connection", return_connection)

    with pytest.raises(psycopg2.OperationalError) as raised:
        getattr(store, method)(*args)

    assert raised.value is failure
    return_connection.assert_called_once_with(connection)
    if not cursor_fails:
        cursor.close.assert_called_once_with()
