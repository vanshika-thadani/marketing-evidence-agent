"""Render answers and reports. Contribution tables and the source list are
built from the evidence ledger by code, so every number in them is tool output
verbatim; the model only writes the prose around them (which is verified).
"""
from __future__ import annotations

import json
import re
from typing import Any

from .ledger import Evidence, Ledger

LABEL_TEXT = {"supported": "Supported", "ruled_out": "Ruled out", "cannot_be_determined": "Cannot be determined"}
LABEL_MARK = {"supported": "✅", "ruled_out": "❌", "cannot_be_determined": "❔"}


def fmt(v: Any) -> str:
    if v is None:
        return "–"
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, float):
        return f"{v:,.2f}" if abs(v - round(v)) > 1e-9 or abs(v) < 1e6 else f"{v:,.0f}"
    return str(v)


def _cites(ids: list[str]) -> str:
    return "[" + ", ".join(ids) + "]" if ids else ""


def _flag(text: str, issues: list[dict], location: str) -> str:
    """Mark figures the verifier could not match, so a reader sees them."""
    for i in issues:
        if i.get("severity") == "error" and i.get("location") == location and i.get("figure"):
            fig = i["figure"]
            pat = re.compile(r"(?<![\d.])" + re.escape(fig) + r"(?![\d])")
            if f"{fig} ⚠️" not in text:
                text = pat.sub(lambda m: m.group(0) + " ⚠️*unverified*", text, count=1)
    return text


def decomposition_tables(ev: Evidence, seen: set | None = None) -> str:
    res = ev.result
    out = []
    seg = res.get("segment_decomposition", {})
    metric = res.get("metric", "")
    if seg.get("decomposable"):
        out.append(f"**Change in {metric} by {res.get('dimension')}** — {res['baseline_period'][0]} to "
                   f"{res['baseline_period'][1]} vs {res['current_period'][0]} to {res['current_period'][1]} "
                   f"[{ev.id}]  \nFilters: {'; '.join(res.get('filters_applied', []))}\n")
        out.append("| Segment | Baseline | Current | Contribution | Share of change |")
        out.append("|---|---:|---:|---:|---:|")
        for s in seg["segments"]:
            b, c = s.get("baseline"), s.get("current")
            bv = b.get(metric) if isinstance(b, dict) else b
            cv = c.get(metric) if isinstance(c, dict) else c
            share = s.get("share_of_change_pct")
            out.append(f"| {s['segment']} | {fmt(bv)} | {fmt(cv)} | {fmt(s['contribution'])} | "
                       f"{fmt(share) + '%' if share is not None else '–'} |")
        out.append(f"| **Total** | **{fmt(seg['baseline_value'])}** | **{fmt(seg['current_value'])}** | "
                   f"**{fmt(seg['total_change'])}** | |")
        out.append(f"\nSum of contributions {fmt(seg['sum_of_contributions'])}; total change "
                   f"{fmt(seg['total_change'])} ({fmt(seg.get('total_change_pct'))}%); unexplained remainder "
                   f"{fmt(seg['method_remainder'])} (method) and {fmt(seg['rounding_remainder'])} (display "
                   f"rounding). Method: {seg['method']}.\n")
    elif seg:
        out.append(f"Segment decomposition not possible [{ev.id}]: {seg.get('reason')}\n")
    drv = res.get("driver_decomposition") or {}
    key = (metric, str(res.get("current_period")), str(res.get("baseline_period")), str(res.get("filters_applied")))
    if seen is not None:
        if key in seen:
            drv = {}
        seen.add(key)
    if drv.get("decomposable"):
        out.append(f"**Driver split of {metric}** [{ev.id}]\n")
        out.append("| Driver | Baseline | Current | Driver change | Contribution | Share of change |")
        out.append("|---|---:|---:|---:|---:|---:|")
        for d in drv["drivers"]:
            out.append(f"| {d['description']} | {fmt(d['baseline'])} | {fmt(d['current'])} | "
                       f"{fmt(d['driver_change_pct'])}% | {fmt(d['contribution'])} | "
                       f"{fmt(d['share_of_change_pct'])}% |")
        out.append(f"\nSum {fmt(drv['sum_of_contributions'])} = total change {fmt(drv['total_change'])}; "
                   f"remainder {fmt(drv['method_remainder'])} (method), {fmt(drv['rounding_remainder'])} "
                   f"(rounding). Method: {drv['method']}.\n")
    return "\n".join(out)


def source_line(ev: Evidence, session_id: str) -> str:
    params = {k: v for k, v in (ev.params or {}).items() if v not in (None, [], "")}
    line = f"- **{ev.id}** `{ev.tool}` {json.dumps(params, default=str)}"
    if ev.description:
        line += f" — {ev.description}"
    for ds, ids in (ev.source_rows or {}).items():
        ids = [i for i in ids if i]
        if ids:
            sample = ", ".join(map(str, ids[:4]))
            line += f"\n  - source rows: `{ds}` {len(ids)} rows ({sample}{', …' if len(ids) > 4 else ''})"
    if ev.change_event_ids:
        ce = [str(i) for i in ev.change_event_ids if i]
        line += f"\n  - change events: {', '.join(ce[:12])}{' …' if len(ce) > 12 else ''}"
    if ev.source_type == "public_web":
        for r in (ev.result or {}).get("results", [])[:5]:
            line += f"\n  - {r.get('title')} — {r.get('url')}"
    if ev.code:
        out = (ev.result or {}).get("stdout", "")
        resj = (ev.result or {}).get("rows")
        line += "\n\n  ```sql\n" + "\n".join("  " + l for l in ev.code.strip().splitlines()) + "\n  ```"
        if resj is not None:
            line += f"\n  - result rows: `{json.dumps(resj, default=str)[:600]}`"
        if out.strip():
            line += f"\n  - stdout: `{out.strip()[:300]}`"
        ne = (ev.result or {}).get("not_evidence_columns")
        if ne:
            line += f"\n  - not counted as evidence (do not depend on the data): {', '.join(ne)}"
    line += f"\n  - full record: `sessions/{session_id}/evidence/{ev.id}.json`"
    return line


def _cited_ids(ans: dict) -> list[str]:
    ids: list[str] = []
    for f in ans.get("findings") or []:
        ids += [str(i).upper() for i in (f or {}).get("evidence_ids") or []]
    ids += [str(i).upper() for i in ans.get("contribution_evidence_ids") or []]
    for p in ans.get("public_context") or []:
        ids += [str(i).upper() for i in (p or {}).get("evidence_ids") or []]
    return list(dict.fromkeys(ids))


def verification_block(attempts: list[dict]) -> str:
    if not attempts:
        return ""
    last = attempts[-1]
    lines = ["### Verification"]
    if last["ok"]:
        lines.append(f"✓ {last['figures_matched']} of {last['figures_checked']} figures matched tool or code "
                     f"output (checked by deterministic code before sending).")
    else:
        lines.append(f"⚠️ {last['errors']} figure(s) or citation(s) could not be verified after "
                     f"{len(attempts)} passes; they are marked ⚠️ above. Do not use them without checking.")
    for n, a in enumerate(attempts[:-1], 1):
        errs = [i for i in a["issues"] if i["severity"] == "error"]
        if errs:
            lines.append(f"- Pass {n} caught {len(errs)} issue(s) and sent them back for correction: " +
                         "; ".join(f"{e.get('location')}: {e['message']}" for e in errs[:4]))
    warns = [i for i in last["issues"] if i["severity"] == "warning"]
    for w in warns[:5]:
        lines.append(f"- Note ({w.get('location')}): {w['message']}")
    return "\n".join(lines)


def render_answer(ans: dict, ledger: Ledger, attempts: list[dict], session_id: str) -> str:
    issues = attempts[-1]["issues"] if attempts else []
    md: list[str] = []
    md.append(_flag(str(ans.get("summary", "")).strip(), issues, "summary"))
    comp = ans.get("comparison") or {}
    if comp:
        md.append(f"\n**Compared:** {comp.get('current_period', '?')} vs {comp.get('baseline_period', '?')}"
                  + (f" — {comp.get('scope_filters')}" if comp.get("scope_filters") else ""))
    if ans.get("client_message"):
        md.append("\n### What to tell the client")
        md.append("> " + _flag(str(ans["client_message"]), issues, "client_message").replace("\n", "\n> "))
    findings = ans.get("findings") or []
    if findings:
        md.append("\n### Findings")
        for n, f in enumerate(findings, 1):
            lab = f.get("label")
            head = f"{LABEL_MARK[lab]} **{LABEL_TEXT[lab]}** — " if lab in LABEL_TEXT else ""
            claim = _flag(str(f.get("claim", "")), issues, f"finding {n}")
            ev = _flag(str(f.get("evidence_summary", "")), issues, f"finding {n}")
            md.append(f"{n}. {head}{claim} {_cites(f.get('evidence_ids') or [])}"
                      + (f"\n   *Evidence:* {ev}" if ev else ""))
    gaps = ans.get("gaps_and_assumptions") or []
    if gaps:
        md.append("\n### Gaps and assumptions")
        md += [f"- {_flag(str(g), issues, f'gaps_and_assumptions {j}')}" for j, g in enumerate(gaps, 1)]
    nxt = ans.get("recommended_next_steps") or []
    if nxt:
        md.append("\n### Recommended next steps")
        md += [f"- {_flag(str(x), issues, f'recommended_next_steps {j}')}" for j, x in enumerate(nxt, 1)]
    pub = ans.get("public_context") or []
    if pub:
        md.append("\n### Public context (web search — not client data)")
        for p in pub:
            md.append(f"- {p.get('note', '')} {_cites(p.get('evidence_ids') or [])}")
    seen: set = set()
    for cid in ans.get("contribution_evidence_ids") or []:
        ev = ledger.get(str(cid))
        if ev is not None and ev.tool == "decompose_change":
            md.append("\n" + decomposition_tables(ev, seen))
    ids = _cited_ids(ans)
    if ids:
        md.append("\n### Sources")
        for i in ids:
            ev = ledger.get(i)
            if ev is not None:
                md.append(source_line(ev, session_id))
    vb = verification_block(attempts)
    if vb:
        md.append("\n" + vb)
    return "\n".join(md).strip() + "\n"


def render_plain(text: str, rep: dict | None) -> str:
    out = text.strip()
    if rep:
        out += "\n\n" + verification_block([rep])
    return out + "\n"
