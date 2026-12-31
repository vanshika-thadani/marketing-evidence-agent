"""Deterministic verification of answers against the evidence ledger.

Runs before any answer or report reaches the user. For every number in the
answer text it checks that the same value (allowing only the rounding the
answer displays) appears in tool or SQL output:

* findings: the figure must be in the evidence the finding cites;
* summary / client message / gaps / next steps: in any client-data evidence;
* public context: in the cited web results, never the other way round.

It also checks that every finding cites existing evidence, that cause labels
are valid, and that web results are not used as support for client findings.
Errors are sent back to the model for correction (up to AGENT_MAX_REVISIONS);
anything still unresolved is visibly flagged in the rendered answer.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from .ledger import Ledger

LABELS = {"supported", "ruled_out", "cannot_be_determined"}
KINDS = {"cause", "observation"}

_MONTHS = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
STRIP_PATTERNS = [
    re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ][\d:.]+(?:Z|[+-]\d{2}:?\d{2})?)?"),           # ISO dates/times
    re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\s*(?:am|pm|utc|z)?\b", re.I),               # clock times
    re.compile(r"\b(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])\b(?!\s?%)"),               # 12-01 (no year)
    re.compile(r"\b(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12]\d|3[01])(?:/\d{2,4})?\b(?!\s?%)"),  # 12/01, 12/01/2026
    re.compile(rf"\b{_MONTHS}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?\b", re.I),   # Nov 30, 2026
    re.compile(rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTHS}(?:\s+\d{{4}})?\b", re.I),      # 30 Nov 2026
    re.compile(r"\[(?:E\d+(?:\.\w+)?(?:\s*[,;/]\s*E\d+(?:\.\w+)?)*)\]"),                # [E4, E5] citations
    re.compile(r"`[^`]*`"),                                                           # inline code / ids
    re.compile(r"\b[A-Za-z]+[_\-][A-Za-z0-9_\-]*\d[A-Za-z0-9_\-]*"),                    # ids like acme-ch-0012
    re.compile(r"\bE\d+\b"),                                                          # bare evidence ids
    re.compile(r"(?:\b(?:id|ID|Id)|#)\s*:?\s*[\w\-]*\d[\w\-]*"),                                # "id 1002", "#12"
    re.compile(r"\b(?:Q[1-4]|H[12]|W\d{1,2})\b"),
]
NUM_RE = re.compile(
    r"(?<![\w.])(?P<sign>[-−+])?(?P<cur>[$€£₹¥])?\s?"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?P<suf>\s?(?:k|K|m|M|bn)(?![A-Za-z]))?"
    r"(?P<pct>\s?%|\s?pp\b|\s?percentage points?)?")
COUNT_WORDS = re.compile(r"^\s*(?:days?|weeks?|months?|hours?|campaigns?|keywords?|events?|segments?|devices?|"
                         r"changes?|times|of|out of|steps?|drivers?|sources?|findings?)\b", re.I)


@dataclass
class Figure:
    text: str
    value: float
    decimals: int
    is_pct: bool
    multiplier: float
    soft: bool          # small counts etc.: unmatched => warning, not error
    context: str


def _context(text: str, start: int, end: int, width: int = 40) -> str:
    a, b = max(0, start - width), min(len(text), end + width)
    return ("…" if a else "") + text[a:b].replace("\n", " ") + ("…" if b < len(text) else "")


def extract_figures(text: str) -> list[Figure]:
    if not text:
        return []
    masked = text
    for pat in STRIP_PATTERNS:
        masked = pat.sub(lambda m: " " * len(m.group(0)), masked)
    out: list[Figure] = []
    for m in NUM_RE.finditer(masked):
        raw = m.group("num")
        try:
            val = float(raw.replace(",", ""))
        except ValueError:
            continue
        dec = len(raw.split(".")[1]) if "." in raw else 0
        suf = (m.group("suf") or "").strip().lower()
        mult = {"k": 1e3, "m": 1e6, "bn": 1e9}.get(suf, 1.0)
        is_pct = bool(m.group("pct"))
        has_cur = bool(m.group("cur"))
        after = masked[m.end():m.end() + 20]
        is_year = dec == 0 and not has_cur and not is_pct and 1990 <= val <= 2100 and "," not in raw
        if is_year:
            continue
        small = dec == 0 and not has_cur and not is_pct and mult == 1 and (
            val <= 10 or (val <= 60 and COUNT_WORDS.match(after) is not None))
        out.append(Figure(text=m.group(0).strip(), value=val * mult, decimals=dec, is_pct=is_pct,
                          multiplier=mult, soft=small, context=_context(text, m.start(), m.end())))
    return out


def figure_matches(f: Figure, values: Iterable[float]) -> bool:
    tol = 0.5 * (10 ** -f.decimals) * f.multiplier + 1e-9
    target = abs(f.value)
    for v in values:
        av = abs(v)
        if abs(av - target) <= tol:
            return True
        if f.is_pct and abs(av * 100 - target) <= tol:
            return True
    return False


def _nearest(f: Figure, values: list[float], k: int = 3) -> list[float]:
    uniq = sorted(set(round(abs(v), 6) for v in values), key=lambda v: abs(v - abs(f.value)))
    return uniq[:k]


@dataclass
class Report:
    ok: bool = True
    checked: int = 0
    matched: int = 0
    issues: list[dict] = field(default_factory=list)

    def error(self, **kw: Any) -> None:
        self.ok = False
        self.issues.append({"severity": "error", **kw})

    def warn(self, **kw: Any) -> None:
        self.issues.append({"severity": "warning", **kw})

    @property
    def errors(self) -> list[dict]:
        return [i for i in self.issues if i["severity"] == "error"]

    def summary(self) -> dict:
        return {"ok": self.ok, "figures_checked": self.checked, "figures_matched": self.matched,
                "errors": len(self.errors), "warnings": len(self.issues) - len(self.errors),
                "issues": self.issues}


class Verifier:
    def __init__(self, ledger: Ledger):
        self.ledger = ledger
        self._vals: dict[str, list[float]] = {}

    def values(self, ids: Iterable[str]) -> list[float]:
        out: list[float] = []
        for i in ids:
            ev = self.ledger.get(i)
            if ev is None:
                continue
            if ev.id not in self._vals:
                self._vals[ev.id] = ev.numbers()
            out.extend(self._vals[ev.id])
        return out

    def ids_of(self, *types: str) -> list[str]:
        return [e.id for e in self.ledger.entries.values() if e.source_type in types]

    def where(self, f: Figure, ids: Iterable[str]) -> list[str]:
        return [i for i in ids if figure_matches(f, self.values([i]))]

    def check_text(self, rep: Report, text: str, location: str, allowed_ids: list[str],
                   fallback_ids: list[str] | None = None, autocite: list[str] | None = None) -> None:
        """autocite: if given, an exact figure found in other evidence gets that evidence added
        to the citation (recorded as a note) instead of failing the whole answer."""
        allowed_vals = self.values(allowed_ids)
        for f in extract_figures(text):
            rep.checked += 1
            if figure_matches(f, allowed_vals):
                rep.matched += 1
                continue
            elsewhere = self.where(f, fallback_ids or [])
            precise = f.decimals > 0 or abs(f.value) >= 100      # too specific to match by coincidence
            if elsewhere and autocite is not None and precise:
                if elsewhere[0] not in autocite:
                    autocite.append(elsewhere[0])
                allowed_vals = allowed_vals + self.values([elsewhere[0]])
                rep.matched += 1
                rep.warn(location=location, figure=f.text,
                         message=f"figure {f.text} comes from {elsewhere[0]}; citation added automatically")
                continue
            if elsewhere:
                rep.error(location=location, figure=f.text, context=f.context,
                          message=f"figure {f.text} is not in the cited evidence {allowed_ids} but appears in "
                                  f"{elsewhere[:3]}; cite that evidence")
                continue
            kw = dict(location=location, figure=f.text, context=f.context,
                      nearest_tool_values=_nearest(f, allowed_vals or self.values(fallback_ids or [])),
                      message=f"figure {f.text} does not appear in any tool or code output"
                              + (" (small count; check it)" if f.soft else
                                 "; use the tool's value or compute it with run_sql_query"))
            (rep.warn if f.soft else rep.error)(**kw)

    def verify_answer(self, ans: dict) -> Report:
        rep = Report()
        client = self.ids_of("client_data", "code", "meta")
        web = self.ids_of("public_web")
        known = set(self.ledger.entries)
        if not str(ans.get("summary") or "").strip():
            rep.error(location="summary", message="summary is empty: answer the question in 2-3 sentences")
        for key in ("summary", "client_message"):
            if re.search(r'<parameter name=|</?(?:summary|findings|client_message|gaps_and_assumptions|'
                         r'recommended_next_steps|comparison|public_context|contribution_evidence_ids|parameter|'
                         r'submit_answer|invoke)>', str(ans.get(key) or "")):
                rep.error(location=key, message="tool-call markup inside the text; resend submit_answer with each "
                                                "field as its own argument")
        if ans.get("findings") is not None and not isinstance(ans.get("findings"), list):
            rep.error(location="findings", message="findings must be a JSON array of objects")
        findings = ans.get("findings") or []
        if not isinstance(findings, list):
            rep.error(location="findings", message="findings must be a list")
            findings = []
        for n, fd in enumerate(findings, 1):
            loc = f"finding {n}"
            if not isinstance(fd, dict):
                rep.error(location=loc, message="finding must be an object")
                continue
            ids = [str(i).strip().upper() for i in (fd.get("evidence_ids") or [])]
            unknown = [i for i in ids if i not in known]
            if unknown:
                rep.error(location=loc, message=f"cites unknown evidence {unknown}")
            ids = [i for i in ids if i in known]
            if not ids:
                rep.error(location=loc, message="finding cites no evidence; every finding needs an evidence ID")
            web_only = ids and all(i in web for i in ids)
            if web_only:
                rep.error(location=loc, message="client finding is supported only by public web results; move it "
                                                "to public_context or cite client data")
            kind = fd.get("kind", "cause" if fd.get("label") in LABELS else "observation")
            if kind not in KINDS:
                rep.error(location=loc, message=f"kind must be one of {sorted(KINDS)}")
            if kind == "cause" and fd.get("label") not in LABELS:
                rep.error(location=loc, message=f"cause findings need label in {sorted(LABELS)}")
            text = f"{fd.get('claim', '')}\n{fd.get('evidence_summary', '')}"
            added: list[str] = []
            self.check_text(rep, text, loc, [i for i in ids if i not in web], client, autocite=added)
            if added:
                fd["evidence_ids"] = list(dict.fromkeys(list(fd.get("evidence_ids") or []) + added))
        for key in ("summary", "client_message"):
            self.check_text(rep, str(ans.get(key) or ""), key, client)
        for key in ("gaps_and_assumptions", "recommended_next_steps"):
            for j, t in enumerate(ans.get(key) or [], 1):
                self.check_text(rep, str(t), f"{key} {j}", client)
        comp = ans.get("comparison") or {}
        if isinstance(comp, dict):
            self.check_text(rep, str(comp.get("scope_filters") or ""), "comparison", client)
        for j, pc in enumerate(ans.get("public_context") or [], 1):
            loc = f"public_context {j}"
            ids = [str(i).strip().upper() for i in ((pc or {}).get("evidence_ids") or [])]
            if not ids or any(i not in web for i in ids):
                rep.error(location=loc, message="public context must cite web_search evidence only")
            self.check_text(rep, str((pc or {}).get("note") or ""), loc, [i for i in ids if i in web])
        for cid in ans.get("contribution_evidence_ids") or []:
            ev = self.ledger.get(str(cid))
            if ev is None or ev.tool != "decompose_change":
                rep.error(location="contribution_evidence_ids",
                          message=f"{cid} is not a decompose_change result")
        return rep

    def verify_text(self, text: str, location: str = "reply") -> Report:
        rep = Report()
        self.check_text(rep, text, location, self.ids_of("client_data", "code", "meta"))
        return rep
