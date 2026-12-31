"""Should-haves 8 and 9: a reviewable report draft, and web search kept away from client data."""
import json
from pathlib import Path


def test_report_draft_is_saved_with_summary_sources_and_checks(call, settings):
    d = json.loads(call("acme", "decompose_change", {"metric": "cost_per_conversion", "dimension": "campaign",
                                                     "campaign_type": "SEARCH"})["content"])
    seg = d["segment_decomposition"]
    r = json.loads(call("acme", "draft_client_report", {
        "title": "Weekly report: Search cost per conversion", "period": "last week vs the week before",
        "summary": f"Search cost per conversion moved from {seg['baseline_value']} to {seg['current_value']}.",
        "findings": [{"kind": "observation", "claim": f"Total change {seg['total_change']}.",
                      "evidence_ids": [d["evidence_id"]]}],
        "contribution_evidence_ids": [d["evidence_id"]]})["content"])
    assert r["saved"] and r["verified"]
    text = Path(r["path"]).read_text()
    assert Path(r["path"]).parent == Path(settings.reports_dir) / "acme"       # path built from the session client
    for part in ("## Summary", "## Sources", "## Reviewer checklist", "| **Total** |", d["evidence_id"]):
        assert part in text


def test_report_draft_with_invented_figure_is_not_saved(call):
    d = json.loads(call("acme", "decompose_change", {"metric": "cost_per_conversion", "dimension": "campaign",
                                                     "campaign_type": "SEARCH"})["content"])
    r = json.loads(call("acme", "draft_client_report", {
        "title": "t", "period": "p", "summary": "CPA is 12345.67.",
        "findings": [{"kind": "observation", "claim": "x", "evidence_ids": [d["evidence_id"]]}]})["content"])
    assert r["saved"] is False


def test_web_search_never_sends_client_name_ids_or_figures(call, store):
    meta = store.scoped("acme").meta()
    for q in (f"{meta['client_name']} outage", f"{meta['ads_customer_id']} google ads", "cpc rose to $2.15 why"):
        assert call("acme", "web_search", {"query": q})["refused"], q


def test_web_search_results_cannot_support_client_findings(call):
    from app.verify import Verifier
    ev = call.ledger.add("web_search", {"query": "google ads outage"}, {"results": [{"snippet": "CPC up 38.5%"}]},
                         source_type="public_web")
    rep = Verifier(call.ledger).verify_answer({"summary": "x", "findings": [
        {"kind": "observation", "claim": "CPC rose 38.5%", "evidence_ids": [ev.id]}]})
    assert not rep.ok
