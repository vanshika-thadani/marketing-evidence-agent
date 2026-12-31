"""draft_client_report: save a reviewable markdown draft.

The file path is built in code from the session's client ID (the model cannot
choose where to write). The draft is verified like an answer; if figures do
not match tool output, it is NOT saved and the issues go back to the model.
After the retry limit it is saved but clearly marked as failing verification.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from ..render import LABEL_TEXT, _cites, _flag, decomposition_tables, source_line, verification_block
from ..verify import Verifier
from .base import ToolContext, tool

FINDING = {"type": "object", "properties": {
    "claim": {"type": "string"},
    "kind": {"type": "string", "enum": ["cause", "observation"]},
    "label": {"type": "string", "enum": ["supported", "ruled_out", "cannot_be_determined"]},
    "evidence_summary": {"type": "string"},
    "evidence_ids": {"type": "array", "items": {"type": "string"}}},
    "required": ["claim", "evidence_ids"]}


@tool("draft_client_report",
      "Save a draft of the client-report explanation as a markdown file for a reviewer to approve. Use findings "
      "already established in this session. The draft is verified against tool output before it is saved; it "
      "includes a short summary, labelled findings, the contribution table(s), caveats and a source list.",
      {"type": "object", "properties": {
          "title": {"type": "string"},
          "period": {"type": "string", "description": "e.g. '2026-11-30 to 2026-12-06 vs 2026-11-23 to 2026-11-29'"},
          "summary": {"type": "string", "description": "3-5 sentences in client-friendly language"},
          "findings": {"type": "array", "items": FINDING},
          "contribution_evidence_ids": {"type": "array", "items": {"type": "string"}},
          "caveats": {"type": "array", "items": {"type": "string"}},
          "next_steps": {"type": "array", "items": {"type": "string"}}},
       "required": ["title", "period", "summary", "findings"]})
def draft_client_report(ctx: ToolContext, title: str, period: str, summary: str, findings: list,
                        contribution_evidence_ids: list | None = None, caveats: list | None = None,
                        next_steps: list | None = None) -> dict:
    ans = {"summary": summary, "findings": findings, "contribution_evidence_ids": contribution_evidence_ids or [],
           "gaps_and_assumptions": caveats or [], "recommended_next_steps": next_steps or []}
    rep = Verifier(ctx.ledger).verify_answer(ans).summary()
    attempts = ctx.state.setdefault("report_attempts", [])
    attempts.append(rep)
    limit = ctx.settings.agent_max_revisions + 1
    if not rep["ok"] and len(attempts) < limit:
        return {"saved": False, "verification": rep,
                "instruction": "Fix the listed figures/citations (use only tool output) and call "
                               "draft_client_report again."}
    meta = ctx.data.meta()
    issues = rep["issues"]
    status = "DRAFT — awaiting reviewer approval" if rep["ok"] else \
        "DRAFT — FAILED VERIFICATION, do not send until the ⚠️ items are fixed"
    md = [f"# {title}", "",
          f"**Client:** {meta.get('client_name') or ctx.scope.client_id} (`{ctx.scope.client_id}`)  ",
          f"**Period:** {period}  ",
          f"**Status:** {status}  ",
          f"**Prepared:** {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())} by the investigation agent, "
          f"session `{ctx.session_id}`", "",
          "## Summary", _flag(summary, issues, "summary"), "", "## What we found"]
    for n, f in enumerate(findings, 1):
        lab = f.get("label")
        head = f"**{LABEL_TEXT[lab]}:** " if lab in LABEL_TEXT else ""
        md.append(f"{n}. {head}{_flag(f.get('claim', ''), issues, f'finding {n}')} {_cites(f.get('evidence_ids') or [])}")
        if f.get("evidence_summary"):
            md.append(f"   - Evidence: {_flag(f['evidence_summary'], issues, f'finding {n}')}")
    for cid in contribution_evidence_ids or []:
        ev = ctx.ledger.get(str(cid))
        if ev is not None and ev.tool == "decompose_change":
            md += ["", decomposition_tables(ev)]
    if caveats:
        md += ["", "## Caveats and data gaps"] + [f"- {_flag(c, issues, f'gaps_and_assumptions {j}')}"
                                                  for j, c in enumerate(caveats, 1)]
    if next_steps:
        md += ["", "## Next steps"] + [f"- {_flag(x, issues, f'recommended_next_steps {j}')}"
                                       for j, x in enumerate(next_steps, 1)]
    ids = []
    for f in findings:
        ids += [str(i).upper() for i in f.get("evidence_ids") or []]
    ids += [str(i).upper() for i in contribution_evidence_ids or []]
    md += ["", "## Sources", "Every figure above comes from these tool runs (full records in the session folder):"]
    for i in dict.fromkeys(ids):
        ev = ctx.ledger.get(i)
        if ev is not None:
            md.append(source_line(ev, ctx.session_id))
    md += ["", verification_block(attempts).replace("### Verification", "## Verification"), "",
           "## Reviewer checklist",
           "- [ ] Periods and filters match what the client asked about",
           "- [ ] Each 'Supported' cause has timing and size evidence; nothing is stated as fact without a source",
           "- [ ] Caveats (Ads vs GA4, tracking edits, time zone) are acceptable to share",
           "- [ ] Approved by: ____________  Date: ________"]
    folder = Path(ctx.settings.reports_dir) / ctx.scope.client_id
    folder.mkdir(parents=True, exist_ok=True)
    safe_sid = re.sub(r"[^A-Za-z0-9_\-]", "_", ctx.session_id)
    path = folder / f"{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-{safe_sid}.md"
    path.write_text("\n".join(md) + "\n", encoding="utf-8")
    (path.with_suffix(".evidence.json")).write_text(json.dumps(
        {i: ctx.ledger.get(i).__dict__ for i in dict.fromkeys(ids) if ctx.ledger.get(i)}, default=str, indent=2))
    ctx.state["report_attempts"] = []
    eid = ctx.record("draft_client_report", {"title": title}, {"path": str(path), "verification": rep},
                     source_type="meta", description="saved report draft")
    return {"saved": True, "path": str(path), "verified": rep["ok"], "evidence_id": eid,
            "figures_checked": rep["figures_checked"]}
