"""Deterministic calculations. Every number the agent reports comes from here
(or from a read-only SQL query). The LLM never does arithmetic.

Decomposition methods (both are exact identities, so contributions always add
up to the total change; the only remainder is display rounding, reported):

* Segment contribution for a ratio metric M = N/D (e.g. CPA = cost/conversions):
      contribution_i = (n_i,cur / D_cur  -  n_i,base / D_base) * scale
  Sum over segments = M_cur - M_base exactly. Where a segment has a defined
  ratio in both periods it is further split into a rate effect
  (segment's own metric moved) and a mix effect (segment's share of the
  denominator moved), midpoint weights, which sum to the contribution exactly.

* Driver contribution (LMDI): CPA = CPC / CVR, so
      dCPA = L*ln(CPC1/CPC0) - L*ln(CVR1/CVR0),  L = logmean(CPA1, CPA0)
  which is exact. Cost = impressions * CTR * CPC and conversions = clicks * CVR
  are handled the same way.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from typing import Any, Iterable

ADS_ADDITIVE = ("impressions", "clicks", "cost", "conversions", "conversion_value")
GA4_ADDITIVE = ("sessions", "key_event_conversions", "revenue")

RATIO_METRICS: dict[str, tuple[str, str, float]] = {
    "cost_per_conversion": ("cost", "conversions", 1.0),
    "cpc": ("cost", "clicks", 1.0),
    "conversion_rate_pct": ("conversions", "clicks", 100.0),
    "ctr_pct": ("clicks", "impressions", 100.0),
    "roas": ("conversion_value", "cost", 1.0),
    "ga4_conversion_rate_pct": ("key_event_conversions", "sessions", 100.0),
    "revenue_per_session": ("revenue", "sessions", 1.0),
}
ADDITIVE_METRICS = set(ADS_ADDITIVE) | set(GA4_ADDITIVE)


# ---------------------------------------------------------------- helpers
def r(x: float | None, nd: int = 2) -> float | None:
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return None
    v = round(float(x), nd)
    return 0.0 if v == 0 else v


def div(a: float, b: float) -> float | None:
    return a / b if b else None


def pct_change(old: float | None, new: float | None) -> float | None:
    if old in (None, 0) or new is None:
        return None
    return (new - old) / abs(old) * 100.0


def parse_date(s: str) -> date:
    return datetime.strptime(s[:10], "%Y-%m-%d").date()


def in_range(rows: Iterable[dict], start: str, end: str) -> list[dict]:
    return [x for x in rows if start <= (x.get("date") or "") <= end]


def standard_periods(data_end: str) -> dict:
    """Last complete Monday-Sunday week ending on/before data_end, and the week before."""
    end = parse_date(data_end)
    last_sun = end - timedelta(days=(end.weekday() + 1) % 7)
    cur = (last_sun - timedelta(days=6), last_sun)
    base = (cur[0] - timedelta(days=7), cur[0] - timedelta(days=1))
    f = lambda d: d.isoformat()  # noqa: E731
    return {"last_week": [f(cur[0]), f(cur[1])], "week_before": [f(base[0]), f(base[1])]}


def _is_fields(rows: list[dict]) -> list[str]:
    seen: set[str] = set()
    for x in rows[:200]:
        for k, v in x.items():
            if "impression_share" in k and isinstance(v, (int, float)):
                seen.add(k)
    return sorted(seen)


# ------------------------------------------------------------- aggregation
def aggregate(rows: list[dict], keys: list[str], metrics: Iterable[str]) -> dict[tuple, dict]:
    metrics = list(metrics)
    is_fields = _is_fields(rows)
    groups: dict[tuple, dict] = {}
    for x in rows:
        k = tuple(x.get(f) for f in keys)
        g = groups.get(k)
        if g is None:
            g = {"key": dict(zip(keys, k)), "row_ids": []}
            for m in metrics:
                g[m] = 0.0
            for f in is_fields:
                g[f"_{f}_imp"] = 0.0
                g[f"_{f}_elig"] = 0.0
            groups[k] = g
        for m in metrics:
            g[m] += float(x.get(m) or 0.0)
        g["row_ids"].append(x.get("row_id"))
        for f in is_fields:
            v = x.get(f)
            imp = float(x.get("impressions") or 0.0)
            if isinstance(v, (int, float)) and v > 0 and imp > 0:
                g[f"_{f}_imp"] += imp
                g[f"_{f}_elig"] += imp / v
    for g in groups.values():
        for f in is_fields:
            imp, elig = g.pop(f"_{f}_imp"), g.pop(f"_{f}_elig")
            g[f] = (imp / elig) if elig else None
    return groups


def totals(rows: list[dict], metrics: Iterable[str]) -> dict:
    g = aggregate(rows, [], metrics)
    if not g:
        out = {m: 0.0 for m in metrics}
        out["row_ids"] = []
        return out
    return next(iter(g.values()))


def ads_derived(t: dict) -> dict:
    cost, clk, imp, conv = (t.get(k, 0.0) for k in ("cost", "clicks", "impressions", "conversions"))
    val = t.get("conversion_value", 0.0)
    ctr = div(clk, imp)
    cvr = div(conv, clk)
    return {
        "cost_per_conversion": div(cost, conv),
        "cpc": div(cost, clk),
        "ctr_pct": ctr * 100 if ctr is not None else None,
        "conversion_rate_pct": cvr * 100 if cvr is not None else None,
        "roas": div(val, cost) if val else None,
    }


def ga4_derived(t: dict) -> dict:
    cr = div(t.get("key_event_conversions", 0.0), t.get("sessions", 0.0))
    return {
        "ga4_conversion_rate_pct": cr * 100 if cr is not None else None,
        "revenue_per_session": div(t.get("revenue", 0.0), t.get("sessions", 0.0)),
    }


def present(t: dict, kind: str = "ads") -> dict:
    """Round a totals dict for display. Rounded values are the canonical figures."""
    out: dict[str, Any] = {}
    adds = ADS_ADDITIVE if kind == "ads" else GA4_ADDITIVE
    for m in adds:
        if m in t:
            v = t[m]
            out[m] = int(round(v)) if m in ("impressions", "clicks", "sessions") and abs(v - round(v)) < 1e-9 else r(v)
    der = ads_derived(t) if kind == "ads" else ga4_derived(t)
    for k, v in der.items():
        if v is not None or k in ("cost_per_conversion",):
            out[k] = r(v)
    for k, v in t.items():
        if "impression_share" in k:
            out[k] = r(v, 4)
    return out


# ---------------------------------------------------------- decompositions
def segment_decomposition(base: dict[Any, dict], cur: dict[Any, dict], metric: str,
                          label: callable, top_n: int = 12) -> dict:
    keys = list(dict.fromkeys(list(base.keys()) + list(cur.keys())))
    zero: dict = {}
    if metric in ADDITIVE_METRICS:
        tot0 = sum(base[k].get(metric, 0.0) for k in base)
        tot1 = sum(cur[k].get(metric, 0.0) for k in cur)
        total_exact = tot1 - tot0
        segs = []
        for k in keys:
            v0 = base.get(k, zero).get(metric, 0.0)
            v1 = cur.get(k, zero).get(metric, 0.0)
            segs.append({"segment": label(k), "baseline": v0, "current": v1, "contribution": v1 - v0,
                         "row_ids": (base.get(k, zero).get("row_ids", []) + cur.get(k, zero).get("row_ids", []))})
        m0, m1 = tot0, tot1
        method = "difference of segment totals"
    else:
        num, den, scale = RATIO_METRICS[metric]
        N0 = sum(g.get(num, 0.0) for g in base.values()); D0 = sum(g.get(den, 0.0) for g in base.values())
        N1 = sum(g.get(num, 0.0) for g in cur.values()); D1 = sum(g.get(den, 0.0) for g in cur.values())
        if not D0 or not D1:
            return {"decomposable": False,
                    "reason": f"total {den} is zero in {'baseline' if not D0 else 'current'} period"}
        m0, m1 = N0 / D0 * scale, N1 / D1 * scale
        total_exact = m1 - m0
        segs = []
        for k in keys:
            g0, g1 = base.get(k, zero), cur.get(k, zero)
            n0, d0 = g0.get(num, 0.0), g0.get(den, 0.0)
            n1, d1 = g1.get(num, 0.0), g1.get(den, 0.0)
            c = (n1 / D1 - n0 / D0) * scale
            s0 = n0 / d0 * scale if d0 else None
            s1 = n1 / d1 * scale if d1 else None
            w0, w1 = d0 / D0, d1 / D1
            if s0 is not None and s1 is not None:
                rate = (w0 + w1) / 2 * (s1 - s0)
                mix = (s0 + s1) / 2 * (w1 - w0)
            else:
                rate = mix = None
            segs.append({
                "segment": label(k),
                "baseline": {num: n0, den: d0, metric: s0},
                "current": {num: n1, den: d1, metric: s1},
                "contribution": c, "rate_effect": rate, "mix_effect": mix,
                "note": None if (s0 is not None and s1 is not None) else
                f"{den} = 0 in {'baseline' if s0 is None else 'current'} period; whole contribution is spend without {den}",
                "row_ids": g0.get("row_ids", []) + g1.get("row_ids", []),
            })
        method = (f"contribution_i = ({num}_i,cur/{den}_total,cur - {num}_i,base/{den}_total,base)"
                  f"{' * 100' if scale == 100 else ''}; rate_effect + mix_effect = contribution (midpoint weights)")

    segs.sort(key=lambda s: -abs(s["contribution"]))
    shown, rest = segs[:top_n], segs[top_n:]
    if rest:
        shown.append({"segment": f"All other segments ({len(rest)})",
                      "contribution": sum(s["contribution"] for s in rest),
                      "rate_effect": None, "mix_effect": None, "baseline": None, "current": None,
                      "row_ids": [i for s in rest for i in s["row_ids"]]})
    sum_exact = sum(s["contribution"] for s in segs)

    def fmt(v: Any) -> Any:
        if isinstance(v, dict):
            return {k: r(x) if isinstance(x, (int, float)) else x for k, x in v.items()}
        return r(v) if isinstance(v, (int, float)) else v

    total_display = r((r(m1) or 0) - (r(m0) or 0))
    out_segs = []
    for s in shown:
        out_segs.append({
            "segment": s["segment"],
            "baseline": fmt(s.get("baseline")), "current": fmt(s.get("current")),
            "contribution": r(s["contribution"]),
            "share_of_change_pct": r(s["contribution"] / total_exact * 100) if total_exact else None,
            "rate_effect": r(s.get("rate_effect")), "mix_effect": r(s.get("mix_effect")),
            **({"note": s["note"]} if s.get("note") else {}),
            "source_row_count": len([i for i in s["row_ids"] if i is not None]),
            "_row_ids": [i for i in s["row_ids"] if i is not None],
        })
    sum_display = r(sum(x["contribution"] or 0 for x in out_segs))
    return {
        "decomposable": True,
        "metric": metric,
        "baseline_value": r(m0), "current_value": r(m1),
        "total_change": total_display,
        "total_change_pct": r(pct_change(m0, m1)),
        "segments": out_segs,
        "sum_of_contributions": sum_display,
        "method_remainder": r(total_exact - sum_exact, 6),
        "rounding_remainder": r((total_display or 0) - (sum_display or 0)),
        "method": method,
    }


def _logmean(a: float, b: float) -> float:
    if a <= 0 or b <= 0:
        raise ValueError("non-positive")
    return a if abs(a - b) < 1e-12 else (b - a) / math.log(b / a)


def driver_decomposition(t0: dict, t1: dict, metric: str) -> dict:
    """LMDI split of a metric change into multiplicative drivers."""
    d0, d1 = ads_derived(t0), ads_derived(t1)
    if metric == "cost_per_conversion":
        y0, y1 = d0["cost_per_conversion"], d1["cost_per_conversion"]
        factors = [("cpc", d0["cpc"], d1["cpc"], +1, "cost per click"),
                   ("conversion_rate_pct", d0["conversion_rate_pct"], d1["conversion_rate_pct"], -1,
                    "conversion rate (clicks to conversions; higher CVR lowers CPA)")]
    elif metric == "cost":
        y0, y1 = t0["cost"], t1["cost"]
        factors = [("impressions", t0["impressions"], t1["impressions"], +1, "impression volume"),
                   ("ctr_pct", d0["ctr_pct"], d1["ctr_pct"], +1, "click-through rate"),
                   ("cpc", d0["cpc"], d1["cpc"], +1, "cost per click")]
    elif metric == "conversions":
        y0, y1 = t0["conversions"], t1["conversions"]
        factors = [("clicks", t0["clicks"], t1["clicks"], +1, "click volume"),
                   ("conversion_rate_pct", d0["conversion_rate_pct"], d1["conversion_rate_pct"], +1,
                    "conversion rate")]
    else:
        return {"decomposable": False, "reason": f"no driver model for {metric}"}
    vals = [y0, y1] + [f[1] for f in factors] + [f[2] for f in factors]
    if any(v is None or v <= 0 for v in vals):
        return {"decomposable": False, "reason": "a driver is zero or undefined in one period"}
    L = _logmean(y0, y1)
    drivers = []
    for name, a, b, sign, desc in factors:
        drivers.append({"driver": name, "description": desc, "baseline": r(a), "current": r(b),
                        "driver_change_pct": r(pct_change(a, b)),
                        "contribution": sign * L * math.log(b / a)})
    total_exact = y1 - y0
    sum_exact = sum(d["contribution"] for d in drivers)
    for d in drivers:
        d["share_of_change_pct"] = r(d["contribution"] / total_exact * 100) if total_exact else None
        d["contribution"] = r(d["contribution"])
    total_display = r((r(y1) or 0) - (r(y0) or 0))
    sum_display = r(sum(d["contribution"] for d in drivers))
    return {
        "decomposable": True, "metric": metric,
        "baseline_value": r(y0), "current_value": r(y1),
        "total_change": total_display, "total_change_pct": r(pct_change(y0, y1)),
        "drivers": drivers, "sum_of_contributions": sum_display,
        "method_remainder": r(total_exact - sum_exact, 6),
        "rounding_remainder": r((total_display or 0) - (sum_display or 0)),
        "method": "LMDI (log-mean Divisia): exact additive split of a product/ratio of drivers",
    }


# ---------------------------------------------------------------- GA4 channels
PAID_MEDIA = {"cpc", "ppc", "paid", "paidsearch", "paid_search", "paid-search", "cpm", "cpv", "cpa",
              "paid_social", "paidsocial", "paid-social", "display", "banner", "retargeting",
              "remarketing", "paid_video", "shopping"}


def channel_group(source: str, medium: str) -> str:
    s, m = (source or "").strip().lower(), (medium or "").strip().lower()
    if m in PAID_MEDIA or m.startswith("paid") or m.startswith("cp"):
        if "google" in s and m in {"cpc", "ppc", "paidsearch", "paid_search", "cpm", "display", "shopping", "cpv"}:
            return "google_ads"
        return "paid_other"
    if m == "organic":
        return "organic_search"
    if s in ("(direct)", "direct") and m in ("(none)", "none", "", "(not set)"):
        return "direct"
    if m in ("email", "e-mail", "e_mail", "newsletter"):
        return "email"
    if m == "referral":
        return "referral"
    if "social" in m or m in ("sm",):
        return "organic_social"
    return "other_non_paid"


TRAFFIC_FILTERS = {
    "all": None,
    "google_ads": {"google_ads"},
    "paid": {"google_ads", "paid_other"},
    "paid_other": {"paid_other"},
    "non_paid": {"organic_search", "direct", "email", "referral", "organic_social", "other_non_paid"},
    "organic_search": {"organic_search"},
}

TRAFFIC_FILTER_TEXT = {
    "all": "all traffic (paid and non-paid shown separately in channel_breakdown)",
    "google_ads": "Google Ads only: source contains 'google' AND medium in {cpc, ppc, paidsearch, cpm, display, shopping, cpv}",
    "paid": "all paid: Google Ads plus other paid media (e.g. bing / cpc, paid social)",
    "paid_other": "paid traffic that is not Google Ads (e.g. bing / cpc, paid social)",
    "non_paid": "non-paid only: organic search, direct, email, referral, organic social, other",
    "organic_search": "organic search only: medium = organic",
}


# ---------------------------------------------------------------- change history
TRACKING_WORDS = ("conversion_action", "conversion_goal", "conversiongoal", "primary_for_goal",
                  "include_in_conversions", "counting_type", "attribution", "tracking_url",
                  "url_custom_parameters", "auto_tagging", "autotagging", "key_event", "gclid",
                  "conversion_tracking", "tag_snippet", "enhanced_conversion")
TRACKING_RESOURCES = ("conversion", "goal", "tag", "key_event")


def categorize_change(ev: dict) -> list[str]:
    """Classify a change event. Structural text (resource type, operation, changed
    field names) decides most categories, so a bid strategy *value* such as
    MAXIMIZE_CONVERSIONS is not mistaken for a tracking edit."""
    res = str(ev.get("resource_type", "")).lower()
    fields = " ".join(map(str, ev.get("changed_fields") or [])).lower() if isinstance(
        ev.get("changed_fields"), list) else str(ev.get("changed_fields", "")).lower()
    desc = str(ev.get("description", "")).lower()
    op = str(ev.get("operation", "")).lower()          # e.g. CPC_BID, BIDDING_STRATEGY, FINAL_URL
    struct = f"{res} {fields} {desc} {op}"
    values = f"{ev.get('old_value', '')} {ev.get('new_value', '')}".lower()
    cats = []
    if any(w in res for w in TRACKING_RESOURCES) or any(w in struct for w in TRACKING_WORDS):
        cats.append("tracking")
    if any(w in struct for w in ("bid", "target_cpa", "target_roas", "bidding", "tcpa", "troas")) or \
            any(w in values for w in ("target_cpa", "target_roas", "maximize_clicks", "maximize_conversion",
                                      "manual_cpc", "enhanced_cpc")):
        cats.append("bidding")
    if "budget" in struct or "amount_micros" in struct:
        cats.append("budget")
    if "status" in fields:
        cats.append("status")
    if "criterion" in res or "keyword" in struct or "negative" in struct:
        cats.append("keyword")
    if res in ("ad", "ad_group_ad", "asset", "ad_group_asset") or any(
            w in struct for w in ("headline", "final_url", "responsive_search_ad", "ad_copy")):
        cats.append("ad")
    if "final_url" in struct or "landing_page" in struct:
        cats.append("landing_page")
    if any(w in struct for w in ("location", "geo_target", "audience", "ad_schedule", "language",
                                 "device_modifier", "bid_modifier")):
        cats.append("targeting")
    return cats or ["other"]
