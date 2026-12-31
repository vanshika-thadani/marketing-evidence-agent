"""Read-only SQL for questions no pre-built tool answers.

Why it cannot leak: each query runs on a new in-memory database that holds ONLY
this session's client. Other clients' rows are never loaded. An authorizer
allows reading only (no ATTACH, PRAGMA or writes), so the query cannot open files.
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
MAX_ROWS = 200


def _cell(v):
    return json.dumps(v) if isinstance(v, (dict, list)) else v


def _build(data) -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    for name in TABLES:
        rows = data.rows(name)
        cols = list(dict.fromkeys(k for r in rows for k in r)) or ["row_id"]
        quoted = ", ".join('"' + c.replace('"', '""') + '"' for c in cols)
        con.execute(f"CREATE TABLE {name} ({quoted})")
        con.executemany(f"INSERT INTO {name} VALUES ({','.join('?' * len(cols))})",
                        [[_cell(r.get(c)) for c in cols] for r in rows])
    con.commit()
    return con


def run_sql(data, sql: str, timeout: float = 5.0) -> dict:
    con = _build(data)
    tables_read: set[str] = set()

    def authorize(action, arg1, *_):
        if action == sqlite3.SQLITE_READ and arg1 in TABLES:
            tables_read.add(arg1)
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
        raise ToolError(f"query rejected: {e}")
    finally:
        con.close()
    if not tables_read:
        raise ToolError("query must read from at least one data table")
    # A number typed into the query is not evidence, so never return it as a result.
    typed = {float(x) for x in re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])", sql) if float(x) > 10}
    out = [{c: (None if isinstance(v, (int, float)) and float(v) in typed else v)
            for c, v in zip(cols, r)} for r in rows[:MAX_ROWS]]
    return {"rows": out, "truncated": len(rows) > MAX_ROWS, "tables_read": sorted(tables_read)}


@tool("run_sql_query",
      "Run one read-only SQLite SELECT for calculations no other tool covers. The database holds only this "
      "client's data. Tables: ads_campaign_daily (date, campaign_name, campaign_type, device, impressions, "
      "clicks, cost, conversions, conversion_value, row_id), ads_keyword_daily (same plus keyword_text, "
      "match_type), ads_change_history (change_event_id, timestamp, date, resource_type, campaign_name, "
      "operation, old_value, new_value), ga4_source_medium (date, source, medium, sessions, "
      "key_event_conversions, revenue, row_id), ga4_landing_page (same plus landing_page). Give columns "
      "clear names and state the filters in `purpose`.",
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
