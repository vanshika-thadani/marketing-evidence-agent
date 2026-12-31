"""Requirement 6: contributions add up; real cause found on the planted scenario."""
import json


def test_contributions_sum_to_total(call):
    for dim in ("campaign", "device", "keyword"):
        r = json.loads(call("acme", "decompose_change", {"metric": "cost_per_conversion", "dimension": dim,
                                                         "campaign_type": "SEARCH"})["content"])
        seg = r["segment_decomposition"]
        assert abs(seg["method_remainder"]) < 1e-6
        assert abs(seg["total_change"] - seg["sum_of_contributions"] - seg["rounding_remainder"]) < 1e-6
        drv = r["driver_decomposition"]
        assert abs(drv["method_remainder"]) < 1e-6


def test_investigation_points_at_generic_campaign_and_bid_change(call):
    r = json.loads(call("acme", "investigate_metric_change", {"metric": "cost_per_conversion",
                                                              "campaign_type": "SEARCH"})["content"])
    top = r["by_campaign"]["segments"][0]["segment"]
    assert "Generic" in top
    ids = [e["change_event_id"] for e in r["change_history"]["events"] if "bidding" in e["categories"]]
    assert "acm-chg-0003" in ids
    imp = json.loads(call("acme", "event_impact", {"change_event_id": "acm-chg-0003"})["content"])
    assert imp["difference_in_change_pp"] > 20


def test_tracking_edit_and_ga4_disagreement_flagged(call):
    r = json.loads(call("initech", "investigate_metric_change", {"metric": "cost_per_conversion",
                                                                 "campaign_type": "SEARCH"})["content"])
    assert r["ads_vs_ga4"]["agreement"] == "disagree"
    assert r["change_history"]["tracking_related_event_ids"]


def test_ga4_separates_paid_and_non_paid(call):
    r = json.loads(call("acme", "ga4_source_medium", {"start_date": "2026-11-30", "end_date": "2026-12-06",
                                                      "traffic_filter": "non_paid"})["content"])
    assert all(row["channel_group"] not in ("google_ads", "paid_other") for row in r["rows"])
    assert "google_ads" in r["channel_breakdown_all_traffic"]
