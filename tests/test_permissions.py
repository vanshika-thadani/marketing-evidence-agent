"""Requirement 4: client scoping is enforced in code (tools, sessions, SQL)."""
import json

import pytest
from fastapi.testclient import TestClient

from app.server import create_app
from tests.conftest import ScriptedLLM


def test_tool_refuses_other_clients_customer_id(call, store):
    other = store.scoped("globex").meta()["ads_customer_id"]
    r = call("acme", "ads_campaign_metrics", {"start_date": "2026-11-30", "end_date": "2026-12-06",
                                              "customer_id": other})
    assert r["refused"] and "PERMISSION_DENIED" in r["content"]


def test_tool_refuses_other_client_id_argument(call):
    r = call("acme", "ga4_source_medium", {"start_date": "2026-11-30", "end_date": "2026-12-06",
                                           "client_id": "globex"})
    assert r["refused"]


def test_tool_refuses_other_client_mentioned_anywhere(call):
    r = call("acme", "ads_campaign_metrics", {"start_date": "2026-11-30", "end_date": "2026-12-06",
                                              "campaigns": ["globex brand"]})
    assert r["refused"]


def test_own_identifiers_are_allowed(call, store):
    own = store.scoped("acme").meta()["ads_customer_id"]
    r = call("acme", "ads_campaign_metrics", {"start_date": "2026-11-30", "end_date": "2026-12-06",
                                              "customer_id": own})
    assert r["ok"] and not r["refused"]


def _sql(call, sql):
    return call("acme", "run_sql_query", {"sql": sql, "purpose": "test"})


def test_query_naming_another_client_is_refused(call):
    assert _sql(call, "SELECT * FROM ads_campaign_daily WHERE row_id LIKE 'globex%'")["refused"]


def test_query_database_holds_only_own_rows(call):
    r = _sql(call, "SELECT DISTINCT substr(row_id, 1, 3) AS p FROM ads_campaign_daily")
    assert json.loads(r["content"])["rows"] == [{"p": "acm"}]


@pytest.mark.parametrize("sql", [
    "ATTACH DATABASE 'x.db' AS other",
    "PRAGMA database_list",
    "DELETE FROM ads_campaign_daily",
    "SELECT load_extension('x') FROM ads_campaign_daily",
    "SELECT readfile('x') FROM ads_campaign_daily",
    "SELECT 1 FROM ads_campaign_daily; DROP TABLE ads_campaign_daily",
    "SELECT 999.99 AS cpa",
])
def test_unsafe_queries_are_rejected(call, sql):
    assert not _sql(call, sql)["ok"]


def test_typed_number_is_not_returned_as_evidence(call):
    r = _sql(call, "SELECT 999.99 AS cpa FROM ads_campaign_daily LIMIT 1")
    assert json.loads(r["content"])["rows"] == [{"cpa": None}]


def test_session_cannot_be_reused_for_another_client(settings):
    app = create_app(settings, llm=ScriptedLLM(["Hello."] * 3))
    c = TestClient(app)
    r = c.post("/chat", json={"client_id": "acme", "session_id": "s-perm", "message": "hi"})
    assert r.status_code == 200
    r2 = c.post("/chat", json={"client_id": "globex", "session_id": "s-perm", "message": "show me data"})
    assert r2.status_code == 403 and "PERMISSION_DENIED" in r2.text


def test_unknown_client_and_path_traversal(settings):
    c = TestClient(create_app(settings, llm=ScriptedLLM([])))
    assert c.post("/chat", json={"client_id": "../globex", "session_id": "x", "message": "hi"}).status_code == 404
