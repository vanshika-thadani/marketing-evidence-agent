"""Fixes from reviewing a live run (globex): date false positives, misplaced warning
markers, missing citations bouncing answers, float noise, and the tracking-edit split."""
import json

from app.render import _flag
from app.verify import Verifier, extract_figures


def test_dates_without_year_are_not_figures():
    t = "CVR stepped down on 12-01 after the 11-20 bid change; flat 11-30 to 12-06, and 12/01/2026"
    assert extract_figures(t) == []
    assert [f.text for f in extract_figures("CTR rose 10-12% on 12-01")] == ["10", "12%"]   # a % range is still checked


def test_warning_marks_the_exact_figure_not_a_longer_number():
    txt = "Generic 10.96 (64.85% of change); mobile 4.85 (28.7%)"
    out = _flag(txt, [{"severity": "error", "location": "f", "figure": "4.85"}], "f")
    assert "64.85%" in out and "mobile 4.85 ⚠️" in out


def test_exact_figure_from_uncited_evidence_is_cited_automatically(call):
    camp = json.loads(call("acme", "decompose_change", {"metric": "cost_per_conversion", "dimension": "campaign",
                                                        "campaign_type": "SEARCH"})["content"])
    dev = json.loads(call("acme", "decompose_change", {"metric": "cost_per_conversion", "dimension": "device",
                                                       "campaign_type": "SEARCH"})["content"])
    d = dev["segment_decomposition"]["segments"][0]["contribution"]
    ans = {"summary": "x", "findings": [{"kind": "observation", "evidence_ids": [camp["evidence_id"]],
                                         "claim": f"top device contributed {d:.2f}"}]}
    rep = Verifier(call.ledger).verify_answer(ans)
    assert rep.ok
    assert dev["evidence_id"] in ans["findings"][0]["evidence_ids"]         # citation added ...
    assert any("citation added" in i["message"] for i in rep.issues)       # ... and reported


def test_invented_figure_is_still_rejected(call):
    camp = json.loads(call("acme", "decompose_change", {"metric": "cost_per_conversion", "dimension": "campaign",
                                                        "campaign_type": "SEARCH"})["content"])
    ans = {"summary": "x", "findings": [{"kind": "observation", "evidence_ids": [camp["evidence_id"]],
                                         "claim": "CPA rose by 12345.67"}]}
    assert not Verifier(call.ledger).verify_answer(ans).ok


def test_sql_rows_have_no_float_noise(call):
    out = json.loads(call("acme", "run_sql_query", {"purpose": "t", "sql":
        "SELECT date, sum(cost) AS cost FROM ads_campaign_daily GROUP BY date"})["content"])
    assert all(len(repr(r["cost"]).split(".")[-1]) <= 6 for r in out["rows"])


def test_tracking_split_shows_how_much_ga4_also_saw(call):
    out = json.loads(call("initech", "crosscheck_ads_vs_ga4", {})["content"])
    sp = out["ads_conversion_change_split"]
    assert abs(sp["also_seen_in_ga4_pct"] + sp["ads_only_pct"] - 100) <= 0.02
    assert sp["ads_only_pct"] > 50          # initech: the drop is mostly Ads-only (tracking edit)
    g = json.loads(call("globex", "crosscheck_ads_vs_ga4", {})["content"])["ads_conversion_change_split"]
    assert g["also_seen_in_ga4_pct"] > 50   # globex: GA4 sees the decline too
