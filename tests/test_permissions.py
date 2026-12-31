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


@pytest.mark.parametrize("sql", [
    "VACUUM INTO '/tmp/stolen.db'",
    "SELECT * FROM pragma_database_list",
    "ATTACH DATABASE 'fixtures/glo' || 'bex.db' AS g",
    "SELECT random() FROM ads_campaign_daily",
    "SELECT julianday('now') FROM ads_campaign_daily",
    "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT max(x) FROM c",
    "SELECT count(*) FROM ads_keyword_daily a, ads_keyword_daily b, ads_keyword_daily c",
])
def test_more_unsafe_queries_are_rejected(call, sql):
    assert not _sql(call, sql)["ok"]


def _verifies(call, value, eid):
    from app.verify import Verifier
    return Verifier(call.ledger).verify_answer({"summary": "x", "findings": [
        {"kind": "observation", "claim": f"the figure is {value}", "evidence_ids": [eid]}]}).ok


@pytest.mark.parametrize("sql", [
    "SELECT 999.99 AS cpa FROM ads_campaign_daily LIMIT 1",
    "SELECT 1999.98/2 AS cpa FROM ads_campaign_daily LIMIT 1",
    "SELECT 999.99 + sum(cost)*0 AS cpa FROM ads_campaign_daily",
])
def test_invented_number_cannot_become_evidence(call, sql):
    out = json.loads(_sql(call, sql)["content"])
    assert out["rows"][0]["cpa"] == 999.99            # shown unchanged ...
    assert out["not_evidence_columns"] == ["cpa"]     # ... but flagged
    assert not _verifies(call, "999.99", out["evidence_id"])


def test_real_values_are_never_altered_even_if_they_equal_a_typed_number(call):
    sql = ("SELECT round(100.0*sum(cost)/(SELECT sum(cost) FROM ads_campaign_daily WHERE date >= '2026-11-30'), 2) "
           "AS share_pct, round(100.0*sum(CASE WHEN campaign_type='SEARCH' THEN cost END)/sum(cost), 2) AS search_pct "
           "FROM ads_campaign_daily WHERE date >= '2026-11-30'")
    out = json.loads(_sql(call, sql)["content"])
    assert out["rows"][0]["share_pct"] == 100.0       # the old check replaced this with None
    assert "search_pct" not in out["not_evidence_columns"]
    assert _verifies(call, out["rows"][0]["search_pct"], out["evidence_id"])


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
