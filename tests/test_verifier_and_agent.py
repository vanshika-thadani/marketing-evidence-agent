"""Requirement 7 (verification catches a wrong figure), follow-ups and redirects."""
import asyncio
import json

from app.agent import Agent
from app.permissions import AuditLog
from app.session import Session
from app.verify import Verifier
from tests.conftest import ScriptedLLM


def _cpa_evidence(led):
    return next(e for e in led.entries.values() if e.tool == "decompose_change")


def test_verifier_catches_wrong_figure(call):
    call("acme", "decompose_change", {"metric": "cost_per_conversion", "dimension": "campaign",
                                      "campaign_type": "SEARCH"})
    ev = _cpa_evidence(call.ledger)
    cur = ev.result["segment_decomposition"]["current_value"]
    ok = {"summary": "x", "findings": [{"kind": "observation", "claim": f"CPA is now {cur}", "evidence_ids": [ev.id]}]}
    bad = {"summary": "x", "findings": [{"kind": "observation", "claim": f"CPA is now {cur + 1.37:.2f}",
                                         "evidence_ids": [ev.id]}]}
    assert Verifier(call.ledger).verify_answer(ok).ok
    rep = Verifier(call.ledger).verify_answer(bad)
    assert not rep.ok and "does not appear" in rep.errors[0]["message"]


def test_verifier_rejects_uncited_and_bad_labels(call):
    v = Verifier(call.ledger)
    assert not v.verify_answer({"summary": "s", "findings": [{"kind": "cause", "claim": "c", "evidence_ids": []}]}).ok


def _agent(settings, store, llm, tmp_path):
    return Agent(settings, store, llm, AuditLog(tmp_path / "a.jsonl"))


def test_agent_loop_verifier_catches_then_corrects(settings, store, tmp_path):
    def submit(led, delta):
        ev = _cpa_evidence(led)
        cur = ev.result["segment_decomposition"]["current_value"] + delta
        return {"summary": f"Search CPA is {cur:.2f}.", "contribution_evidence_ids": [ev.id],
                "findings": [{"kind": "observation", "claim": f"Search CPA is {cur:.2f}", "evidence_ids": [ev.id]}]}
    llm = ScriptedLLM([
        [("decompose_change", {"metric": "cost_per_conversion", "dimension": "campaign", "campaign_type": "SEARCH"})],
        [("submit_answer", lambda led: submit(led, 2.5))],     # wrong figure -> rejected
        [("submit_answer", lambda led: submit(led, 0.0))],     # corrected -> accepted
    ])
    s = Session("t1", "acme", settings.sessions_dir)
    llm.ledger = s.ledger
    events = []
    md = asyncio.run(_agent(settings, store, llm, tmp_path).run_turn(s, "what happened?", events.append))
    ver = [e for e in events if e["type"] == "verification"]
    assert not ver[0]["ok"] and ver[1]["ok"]
    assert "Pass 1 caught" in md and "| **Total** |" in md


def test_follow_up_reuses_context(settings, store, tmp_path):
    llm = ScriptedLLM([
        [("decompose_change", {"metric": "cost_per_conversion", "dimension": "campaign", "campaign_type": "SEARCH"})],
        [("submit_answer", {"summary": "done", "findings": []})],
        [("get_evidence", {"evidence_id": "E1"})],
        [("submit_answer", {"summary": "reused E1", "findings": []})],
    ])
    s = Session("t2", "acme", settings.sessions_dir)
    llm.ledger = s.ledger
    ag = _agent(settings, store, llm, tmp_path)
    asyncio.run(ag.run_turn(s, "q1", lambda e: None))
    asyncio.run(ag.run_turn(s, "was it the bid change?", lambda e: None))
    assert len([e for e in s.ledger.entries.values() if e.tool == "decompose_change"]) == 1
    assert any(m["role"] == "user" and m["content"] == "q1" for m in ag.llm_messages(s))


def test_redirect_mid_task_is_injected(settings, store, tmp_path):
    seen = {}

    class Spy(ScriptedLLM):
        async def chat(self, messages, tools, model=None, on_wait=None):
            if self.calls == 1:
                seen["msgs"] = [m.get("content") for m in messages]
            return await super().chat(messages, tools, model, on_wait)
    llm = Spy([[("get_client_info", {})], [("submit_answer", {"summary": "ok", "findings": []})]])
    s = Session("t3", "acme", settings.sessions_dir)
    s.inbox.put_nowait("Actually focus on mobile only")
    llm.ledger = s.ledger
    asyncio.run(_agent(settings, store, llm, tmp_path).run_turn(s, "q", lambda e: None))
    assert any("focus on mobile" in (c or "") for c in seen["msgs"])
