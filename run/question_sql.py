"""What a question may read from the database.

The assistant writes one SELECT. Every word in it has to be known here: a table, one of that table's columns, a
function, SQL itself, or a name the query gives to something. Anything else is refused by name, so the assistant
can write a simpler query.
"""

from __future__ import annotations

import re
from typing import List, Set

MAX_TABLES = 3
TIME_LIMIT_S = 5

TABLES = {"cases", "document_cases", "document_case_links"}
COLUMNS = set(
    "id source source_url date_start date_end victim_count perpetrator_count relationship_to_victim platforms_used "
    "severity_indicators case_topics tags notes extracted_features created_at updated_at document_kind conduct "
    "case_id press_case_id method".split()
)
FUNCTIONS = set(
    "abs avg cast ceil coalesce count date date_part date_trunc extract floor instr json_array_length left length lower ltrim max "
    "min nullif replace right round row_number rtrim split_part strftime strpos substr substring sum to_char to_date total trim upper".split()
)
TYPES = set("bigint boolean date decimal float int integer interval json jsonb numeric real text timestamp varchar".split())
JOINS = set("as cross full inner join left on outer right".split())
CLAUSES = set("select from where on group order having limit offset join".split())
SQL = JOINS | CLAUSES | set(
    "all and any asc between by case century day decade desc distinct else end escape exists false filter first for hour ilike in is "
    "last like month not null nulls or over partition quarter similar then to true when year".split()
)
KNOWN = TABLES | COLUMNS | FUNCTIONS | TYPES | SQL

_TOKEN = re.compile(r"'(?:[^']|'')*'|\d+(?:\.\d+)?|[^\W\d]\w*|::|<>|[<>!=|]=?|\|\||\S")


def _word(token: str) -> bool:
    return token[:1].isalpha() or token[:1] == "_"


def check(sql: str) -> None:
    """Raise ValueError when the query uses anything a question may not."""
    tokens = [t if t.startswith("'") else t.lower() for t in _TOKEN.findall(sql)]
    if "\\" in sql or any(t in ("'", '"', "$", "`", "[", "{") for t in tokens):
        raise ValueError("Write names without quotes and text without backslashes")
    clause: List[str] = []  # the clause each token is in
    placed: Set[int] = set()  # where a table, its alias or a new column name is introduced
    rows: Set[str] = set(TABLES)  # names that stand for a whole row
    given: Set[str] = set()  # names the query gives to its own columns, for GROUP BY, HAVING and ORDER BY
    frames = [("select", True)]  # for each open parenthesis: its clause, and whether it holds a query
    count = 0
    for at, token in enumerate(tokens):
        before, after = tokens[at - 1] if at else "", tokens[at + 1] if at + 1 < len(tokens) else ""
        now, query = frames[-1]
        if token == "(":
            if now == "from":
                raise ValueError("FROM takes table names only; a subquery can go in WHERE")
            frames.append((now, after == "select"))
        elif token == ")":
            if len(frames) > 1:
                frames.pop()
            now = frames[-1][0]
        elif token in CLAUSES and (query or (now in ("from", "on") and token in ("join", "on"))):
            now = "from" if token == "join" else token
            frames[-1] = (now, query)
        elif now == "from" and _word(token) and token not in JOINS:
            named = tokens[at - 2] if before == "as" else before
            if token in TABLES and before in ("from", "join", ","):
                count += 1
            elif named in TABLES and token not in KNOWN:
                rows.add(token)
            else:
                raise ValueError(f"{token} is not a table a question can read, or not a name a table can be given")
            placed.add(at)
        elif (before == "::" or before == "as" and not query) and token not in TYPES:
            raise ValueError(f"{token} is not a type a question can use")
        elif now == "select" and _word(token) and token not in KNOWN and after != "(" and (before in ("as", ")", "end") or before in COLUMNS):
            given.add(token)
            placed.add(at)
        clause.append(now)
    if count > MAX_TABLES:
        raise ValueError(f"A query can read at most {MAX_TABLES} tables")
    for at, token in enumerate(tokens):
        before, after = tokens[at - 1] if at else "", tokens[at + 1] if at + 1 < len(tokens) else ""
        if token == "*" and tokens[max(0, at - 2) : at] != ["count", "("] and not (before == ")" or before[:1].isdigit() or before in COLUMNS):
            raise ValueError("SELECT * is not allowed; name the columns")
        if not _word(token) or at in placed:
            continue
        if before == ".":  # Postgres reads row.name as name(row), so only a real column may follow
            if token not in COLUMNS:
                raise ValueError(f"{token} is not a column a question can read")
        elif token in rows:
            if after != ".":
                raise ValueError(f"Name a column of {token}, not the whole row")
        elif token not in KNOWN and not (token in given and clause[at] in ("group", "having", "order")) or after == "(" and token not in FUNCTIONS | SQL:
            raise ValueError(f"{token} is not a column, table or function a question can use")
        if token == "extracted_features" and clause[at] not in ("where", "on"):
            raise ValueError("extracted_features can filter rows (WHERE) but cannot be selected")
