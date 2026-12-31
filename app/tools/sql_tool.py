"""Read-only SQL for questions no pre-built tool answers.

Why it cannot leak: each query runs on a new in-memory SQLite database built from
this session's ScopedStore, so other clients' rows are never loaded. An authorizer
allows only reading (no ATTACH, PRAGMA, VACUUM, writes or extensions), so a query
cannot open files. This needs no OS sandbox and works the same on every platform.

Why a query cannot launder an invented number into evidence: the query also runs
on a scrambled copy of the data (each numeric column scaled by its own factor and
every row duplicated). A numeric output column that comes out identical on both
copies does not depend on the data (e.g. `SELECT 1999.98/2`), so its values are
returned unchanged but listed in `not_evidence_columns`, and the verifier will not
accept them as support for a figure. Real values are never altered.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time

from .base import ToolContext, ToolError, tool

TABLES = ["ads_campaign_daily", "ads_keyword_daily", "ads_change_history",
          "ga4_source_medium", "ga4_landing_page"]
ALLOWED = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
NONDETERMINISTIC = {"random", "randomblob"}          # would defeat the scrambled-copy comparison
NOW_RE = re.compile(r"'\s*now\s*'", re.I)            # time-varying date functions, same reason
MAX_ROWS = 200


def _cell(v):
    return json.dumps(v) if isinstance(v, (dict, list)) else v


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _build(data, scramble: bool = False) -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    for t_i, name in enumerate(TABLES):
        rows = data.rows(name)
        cols = list(dict.fromkeys(k for r in rows for k in r)) or ["row_id"]
        quoted = ", ".join('"' + c.replace('"', '""') + '"' for c in cols)
        con.execute(f"CREATE TABLE {name} ({quoted})")
        if scramble:
            # irregular factor per column AND per row, so totals, shares, averages and ratios
            # all change; each row appears twice so counts change too
            def f(j: int, i: int) -> float:
                return 1.0 + 0.1 * ((7 * t_i + 13 * j) % 17 + 1) + 0.37 * ((i * 7919 + j * 104729) % 23) / 23
            vals = [[(v * f(j, i) if _is_num(v) else _cell(v)) for j, c in enumerate(cols) for v in [r.get(c)]]
                    for i, r in enumerate(rows + rows)]
        else:
            vals = [[_cell(r.get(c)) for c in cols] for r in rows]
        con.executemany(f"INSERT INTO {name} VALUES ({','.join('?' * len(cols))})", vals)
    con.commit()
    return con


def _execute(con: sqlite3.Connection, sql: str, timeout: float) -> tuple[list[str], list[tuple], set[str]]:
    tables_read: set[str] = set()

    def authorize(action, arg1, arg2, *_):
        if action == sqlite3.SQLITE_READ and arg1 in TABLES:
            tables_read.add(arg1)
        if action == sqlite3.SQLITE_FUNCTION and str(arg2).lower() in NONDETERMINISTIC:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK if action in ALLOWED else sqlite3.SQLITE_DENY

    deadline = time.monotonic() + timeout
    con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000)
    con.set_authorizer(authorize)
    con.set_progress_handler(lambda: time.monotonic() > deadline, 1000)
    try:
        cur = con.execute(sql)
        cols = [d[0] for d in cur.description or []]
        rows = cur.fetchmany(MAX_ROWS + 1)
    except (sqlite3.Error, sqlite3.Warning) as e:
        hint = ""
        if "no such column" in str(e) or "no such table" in str(e):
            schema = {t: [r[1] for r in con.execute(f"PRAGMA table_info({t})")] for t in TABLES} \
                if con.set_authorizer(None) is None else {}
            hint = " Available columns: " + "; ".join(f"{t}({', '.join(c)})" for t, c in schema.items())
        raise ToolError(f"query rejected: {e}.{hint}")
    finally:
        con.close()
    return cols, rows, tables_read


def run_sql(data, sql: str, timeout: float = 5.0) -> dict:
    if NOW_RE.search(sql):
        raise ToolError("query rejected: use explicit dates instead of 'now'")
    cols, rows, tables_read = _execute(_build(data), sql, timeout)
    if not tables_read:
        raise ToolError("query must read from at least one data table")
    _, rows2, _ = _execute(_build(data, scramble=True), sql, timeout)
    not_evidence = []
    for i, c in enumerate(cols):
        real = {round(float(r[i]), 9) for r in rows if _is_num(r[i])}
        if not real:
            continue
        other = {round(float(r[i]), 9) for r in rows2 if _is_num(r[i])}
        if real <= other:          # same values whatever the data is: not derived from the data
            not_evidence.append(c)
    out = [{c: (round(v, 6) if isinstance(v, float) else v) for c, v in zip(cols, r)} for r in rows[:MAX_ROWS]]
    res = {"rows": out, "truncated": len(rows) > MAX_ROWS, "tables_read": sorted(tables_read),
           "not_evidence_columns": not_evidence}
    if not_evidence:
        res["note"] = (f"Columns {not_evidence} do not depend on the data (constants, typed numbers or counts of "
                       "distinct values), so they cannot be cited as evidence for a figure.")
    return res


@tool("run_sql_query",
      "Run one read-only SQLite SELECT for calculations no other tool covers. The database holds only this "
      "client's data. Tables: ads_campaign_daily (date, campaign_name, campaign_type, device, impressions, "
      "clicks, cost, conversions, conversion_value, row_id), ads_keyword_daily (same plus keyword_text, "
      "match_type), ads_change_history (change_event_id, timestamp, date, resource_type, campaign_name, "
      "operation, old_value, new_value), ga4_source_medium (date, source, medium, sessions, "
      "key_event_conversions, revenue, row_id), ga4_landing_page (same plus landing_page). Use explicit dates. "
      "Give columns clear names and state the filters in `purpose`.",
      {"type": "object", "properties": {"sql": {"type": "string"}, "purpose": {"type": "string"}},
       "required": ["sql", "purpose"]})
def run_sql_query(ctx: ToolContext, sql: str, purpose: str) -> dict:
    if len(sql) > 5000:
        raise ToolError("query too long")
    ctx.emit({"type": "status", "message": f"Running query: {purpose}"})
    res = {"purpose": purpose, **run_sql(ctx.data, sql)}
    res["evidence_id"] = ctx.record("run_sql_query", {"purpose": purpose}, res, source_type="code", code=sql,
                                    description=f"SQL: {purpose}")
    return res
