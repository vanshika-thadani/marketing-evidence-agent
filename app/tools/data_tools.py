"""Google Ads + GA4 tools and the pre-built analysis tools.

Every tool records its full output as evidence (with source row IDs) and
returns an `evidence_id` the answer must cite.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from .. import analytics as A
from .base import ToolContext, ToolError, check_range, tool

# ---------------------------------------------------------------- schemas
OPT_CUSTOMER = {"customer_id": {"type": "string", "description":
                "Optional Google Ads customer ID. Must belong to this session's client (checked in code)."}}
OPT_PROPERTY = {"property_id": {"type": "string", "description":
                "Optional GA4 property ID. Must belong to this session's client (checked in code)."}}
DATES = {"start_date": {"type": "string", "description": "YYYY-MM-DD, inclusive"},
         "end_date": {"type": "string", "description": "YYYY-MM-DD, inclusive"}}
PERIODS = {
    "current_start": {"type": "string", "description": "YYYY-MM-DD"},
    "current_end": {"type": "string", "description": "YYYY-MM-DD"},
    "baseline_start": {"type": "string", "description": "YYYY-MM-DD"},
    "baseline_end": {"type": "string", "description": "YYYY-MM-DD"},
}
SCOPE = {
    "campaign_type": {"type": "string", "description": "e.g. SEARCH, PERFORMANCE_MAX, DISPLAY. Omit for all."},
    "campaigns": {"type": "array", "items": {"type": "string"}, "description": "Campaign IDs or exact names"},
    "devices": {"type": "array", "items": {"type": "string"}, "description": "e.g. MOBILE, DESKTOP, TABLET"},
}
TRAFFIC = {"traffic_filter": {"type": "string", "enum": list(A.TRAFFIC_FILTERS),
                              "description": "Separate paid from organic: google_ads | paid | paid_other | "
                                             "non_paid | organic_search | all (default all, with channel split)"}}

ADS_DIMS = {
    "campaign": ["campaign_id", "campaign_name", "campaign_type"],
    "device": ["device"],
    "date": ["date"],
    "campaign_type": ["campaign_type"],
    "keyword": ["keyword_id", "keyword_text", "match_type", "campaign_name"],
    "match_type": ["match_type"],
    "ad_group": ["ad_group_id", "ad_group_name", "campaign_name"],
    "campaign_device": ["campaign_id", "campaign_name", "device"],
}
GA4_DIMS = {"source_medium": ["source_medium"], "date": ["date"], "landing_page": ["landing_page"],
            "channel_group": ["_channel"]}


# ---------------------------------------------------------------- helpers
def _ckey(r: dict) -> str:
    return str(r.get("campaign_id") or r.get("campaign_name") or "")


def _label(key: dict) -> str:
    if "keyword_text" in key or "keyword_id" in key:
        return (f"'{key.get('keyword_text')}' [{key.get('match_type')}] in {key.get('campaign_name')}"
                f" (keyword id {key.get('keyword_id')})")
    if "campaign_name" in key and "campaign_id" in key:
        s = f"{key.get('campaign_name')} (id {key.get('campaign_id')})"
        if "device" in key:
            s += f" / {key['device']}"
        return s
    vals = [str(v) for k, v in key.items() if v is not None and k != "_channel"] or \
           [str(v) for v in key.values() if v is not None]
    return " / ".join(vals) or "(all)"


def _search_campaign_keys(ctx: ToolContext) -> set[str]:
    return {_ckey(r) for r in ctx.data.rows("ads_keyword_daily")}


def scope_ads_rows(ctx: ToolContext, rows: list[dict], campaign_type: str | None,
                   campaigns: list | None, devices: list | None) -> tuple[list[dict], list[str]]:
    filters: list[str] = []
    if campaign_type:
        ct = campaign_type.strip().upper()
        if any(r.get("campaign_type") for r in rows):
            rows = [r for r in rows if ct in str(r.get("campaign_type") or "")]
            filters.append(f"campaign_type contains '{ct}'")
        elif ct == "SEARCH":
            keys = _search_campaign_keys(ctx)
            rows = [r for r in rows if _ckey(r) in keys]
            filters.append("Search campaigns = campaigns present in ads_keyword_daily "
                           "(campaign_type field not in data)")
        else:
            raise ToolError("the data has no campaign_type field; only SEARCH can be inferred")
    if campaigns:
        wanted = {str(c).strip().lower() for c in campaigns}
        rows = [r for r in rows if str(r.get("campaign_id", "")).lower() in wanted
                or str(r.get("campaign_name", "")).strip().lower() in wanted]
        filters.append(f"campaign in {sorted(wanted)}")
    if devices:
        dv = {str(d).strip().upper() for d in devices}
        rows = [r for r in rows if str(r.get("device", "")).upper() in dv]
        filters.append(f"device in {sorted(dv)}")
    if not filters:
        filters.append("no campaign/device filter (all campaigns)")
    return rows, filters


def _data_range_note(ctx: ToolContext, start: str, end: str) -> list[str]:
    m = ctx.data.meta()
    notes = []
    if m.get("data_start") and start < str(m["data_start"]):
        notes.append(f"requested start {start} is before data starts ({m['data_start']})")
    if m.get("data_end") and end > str(m["data_end"]):
        notes.append(f"requested end {end} is after data ends ({m['data_end']})")
    return notes


_CH_CACHE: dict[tuple, str] = {}


def _channel(r: dict) -> str:
    k = (r.get("source", ""), r.get("medium", ""))
    if k not in _CH_CACHE:
        _CH_CACHE[k] = A.channel_group(*k)
    return _CH_CACHE[k]


def ga4_rows(ctx: ToolContext, dataset: str, start: str, end: str, traffic_filter: str | None,
             landing_pages: list | None = None) -> tuple[list[dict], list[str]]:
    rows = [dict(r, _channel=_channel(r)) for r in A.in_range(ctx.data.rows(dataset), start, end)]
    tf = traffic_filter or "all"
    allowed = A.TRAFFIC_FILTERS[tf]
    if allowed is not None:
        rows = [r for r in rows if r["_channel"] in allowed]
    filters = [f"traffic_filter={tf}: {A.TRAFFIC_FILTER_TEXT[tf]}"]
    if landing_pages:
        lp = [str(x).lower() for x in landing_pages]
        rows = [r for r in rows if any(x in str(r.get("landing_page", "")).lower() for x in lp)]
        filters.append(f"landing_page contains any of {lp}")
    return rows, filters


def channel_breakdown(ctx: ToolContext, dataset: str, start: str, end: str) -> dict:
    rows = [dict(r, _channel=_channel(r)) for r in A.in_range(ctx.data.rows(dataset), start, end)]
    g = A.aggregate(rows, ["_channel"], A.GA4_ADDITIVE)
    out = {}
    for (ch,), t in sorted(g.items(), key=lambda kv: -kv[1]["sessions"]):
        out[ch] = {"paid": ch in ("google_ads", "paid_other"), **A.present(t, "ga4")}
    return out


def _parse_ts(s: str) -> datetime | None:
    if not s:
        return None
    s2 = s.strip().replace("Z", "+00:00").replace(" ", "T", 1)
    try:
        d = datetime.fromisoformat(s2)
    except ValueError:
        try:
            d = datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _local_date(ctx: ToolContext, ts: str) -> tuple[str | None, str]:
    d = _parse_ts(ts)
    if d is None:
        return None, "timestamp could not be parsed"
    tz = ctx.data.meta().get("time_zone")
    if tz:
        try:
            from zoneinfo import ZoneInfo
            loc = d.astimezone(ZoneInfo(str(tz)))
            return loc.date().isoformat(), f"UTC timestamp converted to account time zone {tz}"
        except Exception:
            pass
    return d.date().isoformat(), "account time zone unknown; UTC date used (daily rows may be in account time)"


def _short(v: Any, n: int = 240) -> Any:
    s = v if isinstance(v, str) else (None if v is None else str(v))
    if s is not None and len(s) > n:
        return s[:n] + "..."
    return v


def _event_view(ctx: ToolContext, ev: dict) -> dict:
    ld, note = _local_date(ctx, ev.get("timestamp", ""))
    cats = A.categorize_change(ev)
    return {
        "change_event_id": ev.get("change_event_id"), "timestamp_utc": ev.get("timestamp"),
        "account_local_date": ld, "resource_type": ev.get("resource_type"), "operation": ev.get("operation"),
        "campaign_id": ev.get("campaign_id"), "campaign_name": ev.get("campaign_name"),
        "ad_group_name": ev.get("ad_group_name"), "keyword_text": ev.get("keyword_text"),
        "changed_fields": ev.get("changed_fields"),
        "old_value": _short(ev.get("old_value")), "new_value": _short(ev.get("new_value")),
        "user_email": ev.get("user_email"), "categories": cats,
        "tracking_related": "tracking" in cats, "_tz_note": note,
    }


# ================================================================== Google Ads
@tool("ads_campaign_metrics",
      "Google Ads campaign metrics for a date range: spend (cost, account currency), clicks, impressions, "
      "conversions, cost per conversion, CPC, CTR, conversion rate and impression share if present. "
      "Group by campaign, device, date, campaign_type or campaign_device.",
      {"type": "object", "properties": {**DATES, **SCOPE, **OPT_CUSTOMER,
       "group_by": {"type": "string", "enum": ["campaign", "device", "date", "campaign_type", "campaign_device"]}},
       "required": ["start_date", "end_date"]})
def ads_campaign_metrics(ctx: ToolContext, start_date: str, end_date: str, group_by: str = "campaign",
                         campaign_type: str | None = None, campaigns: list | None = None,
                         devices: list | None = None, customer_id: str | None = None) -> dict:
    s, e = check_range(start_date, end_date)
    rows, filters = scope_ads_rows(ctx, A.in_range(ctx.data.rows("ads_campaign_daily"), s, e),
                                   campaign_type, campaigns, devices)
    return _ads_table(ctx, "ads_campaign_metrics", "ads_campaign_daily", rows, s, e, group_by, filters,
                      {"start_date": s, "end_date": e, "group_by": group_by, "campaign_type": campaign_type,
                       "campaigns": campaigns, "devices": devices})


@tool("ads_keyword_metrics",
      "Google Ads keyword metrics (Search campaigns only) for a date range: cost, clicks, impressions, "
      "conversions, cost per conversion. Group by keyword, campaign, device, date, match_type or ad_group. "
      "Sorted by cost, capped at `limit` rows.",
      {"type": "object", "properties": {**DATES, **SCOPE, **OPT_CUSTOMER,
       "group_by": {"type": "string", "enum": ["keyword", "campaign", "device", "date", "match_type", "ad_group"]},
       "limit": {"type": "integer", "description": "max rows, default 25"}},
       "required": ["start_date", "end_date"]})
def ads_keyword_metrics(ctx: ToolContext, start_date: str, end_date: str, group_by: str = "keyword",
                        campaign_type: str | None = None, campaigns: list | None = None,
                        devices: list | None = None, limit: int = 25, customer_id: str | None = None) -> dict:
    s, e = check_range(start_date, end_date)
    rows, filters = scope_ads_rows(ctx, A.in_range(ctx.data.rows("ads_keyword_daily"), s, e),
                                   None, campaigns, devices)
    return _ads_table(ctx, "ads_keyword_metrics", "ads_keyword_daily", rows, s, e, group_by, filters,
                      {"start_date": s, "end_date": e, "group_by": group_by, "campaigns": campaigns,
                       "devices": devices, "limit": limit}, limit=max(1, min(int(limit or 25), 100)))


def _ads_table(ctx, tool_name, dataset, rows, s, e, group_by, filters, params, limit=60) -> dict:
    g = A.aggregate(rows, ADS_DIMS[group_by], A.ADS_ADDITIVE)
    items = sorted(g.values(), key=(lambda t: t["key"].get("date") or "") if group_by == "date"
                   else (lambda t: -t["cost"]))
    out_rows = [{**{k: v for k, v in t["key"].items()}, **A.present(t), "source_row_count": len(t["row_ids"]),
                 "_row_ids": t["row_ids"]} for t in items]
    tot = A.totals(rows, A.ADS_ADDITIVE)
    result = {"query": params, "period": [s, e], "filters_applied": filters,
              "notes": _data_range_note(ctx, s, e),
              "totals": A.present(tot), "rows": out_rows[:limit], "group_count": len(out_rows),
              "truncated": len(out_rows) > limit, "source_dataset": dataset, "source_row_count": len(rows)}
    eid = ctx.record(tool_name, params, result, source_rows={dataset: [r.get("row_id") for r in rows]},
                     description=f"{dataset} {s}..{e} grouped by {group_by}; {'; '.join(filters)}")
    result["evidence_id"] = eid
    return result


@tool("ads_change_history",
      "Google Ads account change history (bid, budget, keyword, ad, status, targeting and conversion-tracking "
      "edits) between two dates (UTC), with old and new values and change_event_id. Each event is "
      "categorised and tracking-related edits are flagged.",
      {"type": "object", "properties": {**DATES, **OPT_CUSTOMER,
       "campaigns": SCOPE["campaigns"],
       "categories": {"type": "array", "items": {"type": "string", "enum": [
           "tracking", "bidding", "budget", "status", "keyword", "ad", "landing_page", "targeting", "other"]}}},
       "required": ["start_date", "end_date"]})
def ads_change_history(ctx: ToolContext, start_date: str, end_date: str, campaigns: list | None = None,
                       categories: list | None = None, customer_id: str | None = None) -> dict:
    s, e = check_range(start_date, end_date)
    evs = [x for x in ctx.data.rows("ads_change_history") if s <= (x.get("date") or "") <= e]
    if campaigns:
        wanted = {str(c).strip().lower() for c in campaigns}
        evs = [x for x in evs if str(x.get("campaign_id", "")).lower() in wanted
               or str(x.get("campaign_name", "")).strip().lower() in wanted]
    views = [_event_view(ctx, x) for x in sorted(evs, key=lambda x: x.get("timestamp", ""))]
    if categories:
        views = [v for v in views if set(v["categories"]) & set(categories)]
    params = {"start_date": s, "end_date": e, "campaigns": campaigns, "categories": categories}
    result = {"query": params, "period_utc": [s, e], "event_count": len(views),
              "tracking_related_event_ids": [v["change_event_id"] for v in views if v["tracking_related"]],
              "time_zone_note": views[0]["_tz_note"] if views else None,
              "events": views}
    eid = ctx.record("ads_change_history", params, result,
                     change_event_ids=[v["change_event_id"] for v in views],
                     description=f"change history {s}..{e} (UTC)")
    result["evidence_id"] = eid
    return result


# ================================================================== GA4
@tool("ga4_source_medium",
      "GA4 sessions, key-event conversions and revenue by source/medium for a date range. Always returns a "
      "channel_breakdown that separates paid (google_ads, paid_other) from non-paid traffic. Use "
      "traffic_filter to restrict before aggregating.",
      {"type": "object", "properties": {**DATES, **TRAFFIC, **OPT_PROPERTY,
       "group_by": {"type": "string", "enum": ["source_medium", "channel_group", "date"]}},
       "required": ["start_date", "end_date"]})
def ga4_source_medium(ctx: ToolContext, start_date: str, end_date: str, traffic_filter: str = "all",
                      group_by: str = "source_medium", property_id: str | None = None) -> dict:
    s, e = check_range(start_date, end_date)
    rows, filters = ga4_rows(ctx, "ga4_source_medium", s, e, traffic_filter)
    return _ga4_table(ctx, "ga4_source_medium", "ga4_source_medium", rows, s, e, group_by, filters,
                      {"start_date": s, "end_date": e, "traffic_filter": traffic_filter, "group_by": group_by})


@tool("ga4_landing_page",
      "GA4 sessions, key-event conversions and revenue by landing page (and source/medium) for a date range. "
      "Use traffic_filter to separate paid from organic.",
      {"type": "object", "properties": {**DATES, **TRAFFIC, **OPT_PROPERTY,
       "group_by": {"type": "string", "enum": ["landing_page", "source_medium", "date", "channel_group"]},
       "landing_pages": {"type": "array", "items": {"type": "string"}, "description": "substring filters"},
       "limit": {"type": "integer"}},
       "required": ["start_date", "end_date"]})
def ga4_landing_page(ctx: ToolContext, start_date: str, end_date: str, traffic_filter: str = "all",
                     group_by: str = "landing_page", landing_pages: list | None = None, limit: int = 25,
                     property_id: str | None = None) -> dict:
    s, e = check_range(start_date, end_date)
    rows, filters = ga4_rows(ctx, "ga4_landing_page", s, e, traffic_filter, landing_pages)
    res = _ga4_table(ctx, "ga4_landing_page", "ga4_landing_page", rows, s, e, group_by, filters,
                     {"start_date": s, "end_date": e, "traffic_filter": traffic_filter, "group_by": group_by,
                      "landing_pages": landing_pages}, limit=max(1, min(int(limit or 25), 100)), record=False)
    # consistency check: landing-page file should add up to the source/medium file
    sm_rows, _ = ga4_rows(ctx, "ga4_source_medium", s, e, traffic_filter)
    if not landing_pages:
        a = A.totals(rows, A.GA4_ADDITIVE)
        b = A.totals(sm_rows, A.GA4_ADDITIVE)
        diff = {k: A.r(a[k] - b[k]) for k in A.GA4_ADDITIVE}
        res["consistency_vs_source_medium"] = {"difference": diff,
                                               "consistent": all(abs(v or 0) < 0.5 for v in diff.values())}
    eid = ctx.record("ga4_landing_page", res["query"], res,
                     source_rows={"ga4_landing_page": [r.get("row_id") for r in rows]},
                     description=f"ga4_landing_page {s}..{e} grouped by {group_by}; {'; '.join(filters)}")
    res["evidence_id"] = eid
    return res


def _ga4_table(ctx, tool_name, dataset, rows, s, e, group_by, filters, params, limit=60, record=True) -> dict:
    g = A.aggregate(rows, GA4_DIMS[group_by], A.GA4_ADDITIVE)
    items = sorted(g.values(), key=(lambda t: t["key"].get("date") or "") if group_by == "date"
                   else (lambda t: -t["sessions"]))
    out_rows = []
    for t in items:
        key = {("channel_group" if k == "_channel" else k): v for k, v in t["key"].items()}
        if "source_medium" in key:
            src, _, med = key["source_medium"].partition(" / ")
            key["channel_group"] = A.channel_group(src, med)
        out_rows.append({**key, **A.present(t, "ga4"), "source_row_count": len(t["row_ids"]),
                         "_row_ids": t["row_ids"]})
    result = {"query": params, "period": [s, e], "filters_applied": filters,
              "notes": _data_range_note(ctx, s, e),
              "totals_for_filter": A.present(A.totals(rows, A.GA4_ADDITIVE), "ga4"),
              "channel_breakdown_all_traffic": channel_breakdown(ctx, dataset, s, e),
              "rows": out_rows[:limit], "group_count": len(out_rows), "truncated": len(out_rows) > limit,
              "source_dataset": dataset, "source_row_count": len(rows)}
    if record:
        eid = ctx.record(tool_name, params, result, source_rows={dataset: [r.get("row_id") for r in rows]},
                         description=f"{dataset} {s}..{e} grouped by {group_by}; {'; '.join(filters)}")
        result["evidence_id"] = eid
    return result


# ================================================================== analysis
METRIC_ENUM = ["cost_per_conversion", "cpc", "conversion_rate_pct", "ctr_pct", "cost", "conversions",
               "clicks", "impressions", "roas", "sessions", "key_event_conversions", "revenue",
               "ga4_conversion_rate_pct", "revenue_per_session"]
GA4_METRICS = {"sessions", "key_event_conversions", "revenue", "ga4_conversion_rate_pct", "revenue_per_session"}


def _periods(ctx: ToolContext, cs, ce, bs, be) -> tuple[str, str, str, str]:
    if not all([cs, ce, bs, be]):
        meta = ctx.data.meta()
        end = meta.get("data_end") or max((r.get("date") or "" for r in ctx.data.rows("ads_campaign_daily")),
                                          default="")
        if not end:
            raise ToolError("periods not given and data end date unknown")
        p = A.standard_periods(str(end))
        cs, ce = cs or p["last_week"][0], ce or p["last_week"][1]
        bs, be = bs or p["week_before"][0], be or p["week_before"][1]
    cs, ce = check_range(cs, ce, "current_")
    bs, be = check_range(bs, be, "baseline_")
    return cs, ce, bs, be


def decompose(ctx: ToolContext, metric: str, cs: str, ce: str, bs: str, be: str, dimension: str,
              campaign_type=None, campaigns=None, devices=None, traffic_filter=None, top_n=12) -> dict:
    is_ga4 = metric in GA4_METRICS
    if is_ga4:
        dims = {"source_medium": ["source_medium"], "channel_group": ["_channel"],
                "landing_page": ["landing_page"], "date": ["date"]}
        if dimension not in dims:
            raise ToolError("GA4 metrics decompose by source_medium, channel_group or landing_page")
        ds = "ga4_landing_page" if dimension == "landing_page" else "ga4_source_medium"
        r0, f0 = ga4_rows(ctx, ds, bs, be, traffic_filter)
        r1, _ = ga4_rows(ctx, ds, cs, ce, traffic_filter)
        filters = f0
        adds, kind, keys = A.GA4_ADDITIVE, "ga4", dims[dimension]
    else:
        if dimension not in ADS_DIMS or dimension == "date":
            raise ToolError(f"dimension must be one of {[d for d in ADS_DIMS if d != 'date']}")
        ds = "ads_keyword_daily" if dimension in ("keyword", "match_type", "ad_group") else "ads_campaign_daily"
        src = ctx.data.rows(ds)
        r0, filters = scope_ads_rows(ctx, A.in_range(src, bs, be), campaign_type if ds == "ads_campaign_daily" else None,
                                     campaigns, devices)
        r1, _ = scope_ads_rows(ctx, A.in_range(src, cs, ce), campaign_type if ds == "ads_campaign_daily" else None,
                               campaigns, devices)
        adds, kind, keys = A.ADS_ADDITIVE, "ads", ADS_DIMS[dimension]
    g0, g1 = A.aggregate(r0, keys, adds), A.aggregate(r1, keys, adds)
    lab = lambda k: _label(dict(zip(keys, k)))  # noqa: E731
    seg = A.segment_decomposition(g0, g1, metric, lab, top_n=top_n)
    t0, t1 = A.totals(r0, adds), A.totals(r1, adds)
    res: dict[str, Any] = {
        "metric": metric, "dimension": dimension, "source_dataset": ds,
        "current_period": [cs, ce], "baseline_period": [bs, be],
        "filters_applied": filters,
        "totals": {"baseline": A.present(t0, kind), "current": A.present(t1, kind)},
        "segment_decomposition": seg,
    }
    if not is_ga4 and metric in ("cost_per_conversion", "cost", "conversions"):
        res["driver_decomposition"] = A.driver_decomposition(t0, t1, metric)
    if ds == "ads_keyword_daily":
        camp = ctx.data.rows("ads_campaign_daily")
        c0, _ = scope_ads_rows(ctx, A.in_range(camp, bs, be), "SEARCH", campaigns, devices)
        c1, _ = scope_ads_rows(ctx, A.in_range(camp, cs, ce), "SEARCH", campaigns, devices)
        ct0, ct1 = A.totals(c0, adds), A.totals(c1, adds)
        res["keyword_coverage"] = {
            "keyword_cost_share_of_search_campaign_cost_pct": {
                "baseline": A.r(t0["cost"] / ct0["cost"] * 100) if ct0["cost"] else None,
                "current": A.r(t1["cost"] / ct1["cost"] * 100) if ct1["cost"] else None},
            "note": "If well below 100, keyword-level figures do not cover all Search spend."}
    params = {"metric": metric, "dimension": dimension, "current": [cs, ce], "baseline": [bs, be],
              "campaign_type": campaign_type, "campaigns": campaigns, "devices": devices,
              "traffic_filter": traffic_filter}
    rows_all = [x.get("row_id") for x in r0 + r1]
    eid = ctx.record("decompose_change", params, res, source_rows={ds: rows_all},
                     description=f"{metric} change by {dimension}, {cs}..{ce} vs {bs}..{be}; {'; '.join(filters)}")
    res["evidence_id"] = eid
    return res


@tool("decompose_change",
      "Compare two periods and split the change in a metric into contributions by segment (campaign, device, "
      "keyword, match_type, ad_group, campaign_device for Ads; source_medium, channel_group, landing_page for "
      "GA4). Contributions sum exactly to the total change; rounding remainder is reported. For cost per "
      "conversion / cost / conversions it also returns a driver split (e.g. CPC vs conversion rate). "
      "Periods default to last full week vs the week before.",
      {"type": "object", "properties": {
          "metric": {"type": "string", "enum": METRIC_ENUM}, **PERIODS,
          "dimension": {"type": "string", "enum": ["campaign", "device", "keyword", "match_type", "ad_group",
                                                   "campaign_device", "campaign_type", "source_medium",
                                                   "channel_group", "landing_page"]},
          **SCOPE, **TRAFFIC, **OPT_CUSTOMER},
       "required": ["metric", "dimension"]})
def decompose_change(ctx: ToolContext, metric: str, dimension: str, current_start=None, current_end=None,
                     baseline_start=None, baseline_end=None, campaign_type=None, campaigns=None, devices=None,
                     traffic_filter=None, customer_id=None) -> dict:
    cs, ce, bs, be = _periods(ctx, current_start, current_end, baseline_start, baseline_end)
    return decompose(ctx, metric, cs, ce, bs, be, dimension, campaign_type, campaigns, devices, traffic_filter)


def crosscheck(ctx: ToolContext, cs, ce, bs, be, campaign_type=None) -> dict:
    out: dict[str, Any] = {"current_period": [cs, ce], "baseline_period": [bs, be]}
    camp = ctx.data.rows("ads_campaign_daily")
    per = {}
    exact: dict[str, dict] = {}
    row_ids: dict[str, list] = {"ads_campaign_daily": [], "ga4_source_medium": []}
    for name, (s, e) in (("baseline", (bs, be)), ("current", (cs, ce))):
        all_rows = A.in_range(camp, s, e)
        scoped, _ = scope_ads_rows(ctx, all_rows, campaign_type, None, None) if campaign_type else (all_rows, [])
        ga_paid, _ = ga4_rows(ctx, "ga4_source_medium", s, e, "google_ads")
        ga_np, _ = ga4_rows(ctx, "ga4_source_medium", s, e, "non_paid")
        ta, ts_ = A.totals(all_rows, A.ADS_ADDITIVE), A.totals(scoped, A.ADS_ADDITIVE)
        tg, tn = A.totals(ga_paid, A.GA4_ADDITIVE), A.totals(ga_np, A.GA4_ADDITIVE)
        row_ids["ads_campaign_daily"] += [x.get("row_id") for x in all_rows]
        row_ids["ga4_source_medium"] += [x.get("row_id") for x in ga_paid + ga_np]
        exact[name] = {
            "ads_conversions_all_campaigns": ta["conversions"], "ads_clicks_all_campaigns": ta["clicks"],
            **({f"ads_conversions_{campaign_type.lower()}_only": ts_["conversions"]} if campaign_type else {}),
            "ga4_google_ads_sessions": tg["sessions"], "ga4_google_ads_key_events": tg["key_event_conversions"],
            "ga4_google_ads_revenue": tg["revenue"], "ga4_non_paid_sessions": tn["sessions"],
            "ga4_non_paid_key_events": tn["key_event_conversions"],
            "ga4_key_events_per_ads_conversion": A.div(tg["key_event_conversions"], ta["conversions"]),
        }
        per[name] = {
            "ads_conversions_all_campaigns": A.r(ta["conversions"]),
            "ads_clicks_all_campaigns": A.r(ta["clicks"]),
            **({f"ads_conversions_{campaign_type.lower()}_only": A.r(ts_["conversions"])} if campaign_type else {}),
            "ga4_google_ads_sessions": A.r(tg["sessions"]),
            "ga4_google_ads_key_events": A.r(tg["key_event_conversions"]),
            "ga4_google_ads_revenue": A.r(tg["revenue"]),
            "ga4_non_paid_sessions": A.r(tn["sessions"]),
            "ga4_non_paid_key_events": A.r(tn["key_event_conversions"]),
            "ga4_key_events_per_ads_conversion": A.r(A.div(tg["key_event_conversions"], ta["conversions"]), 4),
        }
    ch = {}
    for k in per["current"]:
        ch[k + "_change_pct"] = A.r(A.pct_change(exact["baseline"][k], exact["current"][k]))
    # Split the Ads conversion change (log terms, sums to 100): the part GA4 also sees vs the part only
    # Ads reports. A tracking edit in Ads can explain at most the Ads-only part.
    import math
    a0, a1 = exact["baseline"]["ads_conversions_all_campaigns"], exact["current"]["ads_conversions_all_campaigns"]
    g0, g1 = exact["baseline"]["ga4_google_ads_key_events"], exact["current"]["ga4_google_ads_key_events"]
    split = None
    if all(v and v > 0 for v in (a0, a1, g0, g1)) and abs(math.log(a1 / a0)) > 1e-9:
        la, lg = math.log(a1 / a0), math.log(g1 / g0)
        split = {"also_seen_in_ga4_pct": A.r(lg / la * 100), "ads_only_pct": A.r((la - lg) / la * 100),
                 "method": "log split of the Ads conversion change: ln(Ads ratio) = ln(GA4 ratio) + ln(Ads/GA4 "
                           "ratio); shares sum to 100",
                 "reading": "an Ads-side tracking or counting edit can explain at most ads_only_pct of the Ads "
                            "conversion change; the also_seen_in_ga4 part happened in GA4 too"}
    ads_ch = ch.get("ads_conversions_all_campaigns_change_pct")
    ga_ch = ch.get("ga4_google_ads_key_events_change_pct")
    gap = A.r(ads_ch - ga_ch) if ads_ch is not None and ga_ch is not None else None
    out.update({"by_period": per, "changes": ch, "ads_conversion_change_split": split,
                "ads_vs_ga4_change_gap_pp": gap,
                "agreement": None if gap is None else ("agree" if abs(gap) <= 15 else "disagree"),
                "rule": "'disagree' when the % change in Ads conversions (all campaigns) and GA4 google/cpc "
                        "key events differ by more than 15 percentage points",
                "filters_applied": [
                    "Ads side: all campaigns (GA4 google / cpc cannot be split by campaign in this data)",
                    f"GA4 paid side: {A.TRAFFIC_FILTER_TEXT['google_ads']}",
                    f"GA4 non-paid side: {A.TRAFFIC_FILTER_TEXT['non_paid']}"],
                "caveats": ["Ads and GA4 count conversions differently (conversion actions vs key events, "
                            "attribution model, Ads credits the click date). Levels need not match; compare "
                            "the direction and size of change."]})
    params = {"current": [cs, ce], "baseline": [bs, be], "campaign_type": campaign_type}
    eid = ctx.record("crosscheck_ads_vs_ga4", params, out, source_rows=row_ids,
                     description="Ads conversions vs GA4 google/cpc key events, paid and non-paid separated")
    out["evidence_id"] = eid
    return out


@tool("crosscheck_ads_vs_ga4",
      "Cross-check Google Ads conversions against GA4 key events from google / cpc traffic for two periods, "
      "with non-paid GA4 traffic shown separately. Flags whether the two systems agree on the direction and "
      "size of the change.",
      {"type": "object", "properties": {**PERIODS, "campaign_type": SCOPE["campaign_type"], **OPT_CUSTOMER,
                                        **OPT_PROPERTY}})
def crosscheck_ads_vs_ga4(ctx: ToolContext, current_start=None, current_end=None, baseline_start=None,
                          baseline_end=None, campaign_type=None, customer_id=None, property_id=None) -> dict:
    cs, ce, bs, be = _periods(ctx, current_start, current_end, baseline_start, baseline_end)
    return crosscheck(ctx, cs, ce, bs, be, campaign_type)


def _compact_seg(d: dict, n: int = 8) -> dict:
    """Shorter view of a decomposition for the investigate pack."""
    seg = d.get("segment_decomposition", {})
    if not seg.get("decomposable"):
        return {"evidence_id": d.get("evidence_id"), "decomposable": False, "reason": seg.get("reason")}
    segs = seg["segments"]
    keep = segs[:n]
    if len(segs) > n:
        keep = keep + [{"segment": f"(+{len(segs) - n} more in {d['evidence_id']})",
                        "contribution": A.r(sum(x["contribution"] or 0 for x in segs[n:]))}]
    return {"evidence_id": d["evidence_id"], "filters_applied": d["filters_applied"],
            "total_change": seg["total_change"], "sum_of_contributions": seg["sum_of_contributions"],
            "rounding_remainder": seg["rounding_remainder"],
            "segments": [{k: v for k, v in x.items() if k in (
                "segment", "baseline", "current", "contribution", "share_of_change_pct", "rate_effect",
                "mix_effect", "note")} for x in keep],
            **({"keyword_coverage": d["keyword_coverage"]} if "keyword_coverage" in d else {})}


@tool("investigate_metric_change",
      "Run the standard investigation for a metric change in one call: headline totals, driver split, "
      "contribution by campaign / device / keyword, daily trend, change history (from a week before the "
      "baseline to the end of the current period), the Ads-vs-GA4 cross-check and data-quality flags. "
      "Each part is recorded as its own evidence ID. Use this first, then drill down with other tools.",
      {"type": "object", "properties": {
          "metric": {"type": "string", "enum": ["cost_per_conversion", "cpc", "conversion_rate_pct", "cost",
                                                "conversions", "ctr_pct", "roas"]},
          **PERIODS, "campaign_type": SCOPE["campaign_type"], **OPT_CUSTOMER},
       "required": ["metric"]})
def investigate_metric_change(ctx: ToolContext, metric: str, current_start=None, current_end=None,
                              baseline_start=None, baseline_end=None, campaign_type=None,
                              customer_id=None) -> dict:
    cs, ce, bs, be = _periods(ctx, current_start, current_end, baseline_start, baseline_end)
    ctx.emit({"type": "status", "message": f"Comparing {cs}..{ce} with {bs}..{be}"})
    by_campaign = decompose(ctx, metric, cs, ce, bs, be, "campaign", campaign_type)
    ctx.emit({"type": "status", "message": f"Contribution by campaign recorded ({by_campaign['evidence_id']})"})
    by_device = decompose(ctx, metric, cs, ce, bs, be, "device", campaign_type)
    pack: dict[str, Any] = {
        "periods": {"current": [cs, ce], "baseline": [bs, be]},
        "headline": {"evidence_id": by_campaign["evidence_id"], "metric": metric,
                     "filters_applied": by_campaign["filters_applied"],
                     "baseline": by_campaign["totals"]["baseline"], "current": by_campaign["totals"]["current"],
                     "total_change": by_campaign["segment_decomposition"].get("total_change"),
                     "total_change_pct": by_campaign["segment_decomposition"].get("total_change_pct")},
        "driver_decomposition": {"evidence_id": by_campaign["evidence_id"],
                                 **by_campaign.get("driver_decomposition", {"decomposable": False})},
        "by_campaign": _compact_seg(by_campaign),
        "by_device": _compact_seg(by_device),
    }
    search_scope = (campaign_type or "").upper() in ("", "SEARCH") and ctx.data.rows("ads_keyword_daily")
    if search_scope:
        by_kw = decompose(ctx, metric, cs, ce, bs, be, "keyword", None, None, None, top_n=15)
        pack["by_keyword"] = _compact_seg(by_kw, n=8)
        ctx.emit({"type": "status", "message": f"Keyword contribution recorded ({by_kw['evidence_id']})"})
    # daily trend across both periods
    first, last = min(bs, cs), max(be, ce)
    rows, filt = scope_ads_rows(ctx, A.in_range(ctx.data.rows("ads_campaign_daily"), first, last),
                                campaign_type, None, None)
    daily = _ads_table(ctx, "ads_campaign_metrics", "ads_campaign_daily", rows, first, last, "date", filt,
                       {"start_date": first, "end_date": last, "group_by": "date", "campaign_type": campaign_type})
    pack["daily_trend"] = {"evidence_id": daily["evidence_id"],
                           "days": [{k: d.get(k) for k in ("date", "cost", "clicks", "conversions",
                                                           "cost_per_conversion", "cpc", "conversion_rate_pct")}
                                    for d in daily["rows"]]}
    # change history from a week before the baseline
    ch_start = (A.parse_date(first) - timedelta(days=7)).isoformat()
    hist = ads_change_history(ctx, ch_start, last)
    pack["change_history"] = {"evidence_id": hist["evidence_id"], "window_utc": [ch_start, last],
                              "event_count": hist["event_count"],
                              "tracking_related_event_ids": hist["tracking_related_event_ids"],
                              "time_zone_note": hist["time_zone_note"],
                              "events": [{k: v for k, v in e.items() if not k.startswith("_")}
                                         for e in hist["events"]][:40]}
    ctx.emit({"type": "status", "message": f"Change history recorded ({hist['evidence_id']}, "
                                           f"{hist['event_count']} events)"})
    xc = crosscheck(ctx, cs, ce, bs, be, campaign_type)
    pack["ads_vs_ga4"] = {k: xc[k] for k in ("evidence_id", "by_period", "changes", "ads_vs_ga4_change_gap_pp",
                                             "ads_conversion_change_split",
                                             "agreement", "rule", "filters_applied", "caveats")}
    # data-quality flags (facts, not conclusions)
    flags = []
    if xc.get("agreement") == "disagree":
        flags.append(f"Ads and GA4 disagree on the conversion change (gap {xc['ads_vs_ga4_change_gap_pp']} pp, "
                     f"{xc['evidence_id']}).")
    cur_tracking = [e for e in hist["events"] if e["tracking_related"]]
    sp = xc.get("ads_conversion_change_split")
    if cur_tracking and sp:
        flags.append(f"A tracking edit overlaps the change, but GA4 also shows {sp['also_seen_in_ga4_pct']}% of the "
                     f"Ads conversion change; the edit can explain at most {sp['ads_only_pct']}% "
                     f"({xc['evidence_id']}).")
    if cur_tracking:
        flags.append("Tracking-related change events in the window: " +
                     ", ".join(f"{e['change_event_id']} ({e['timestamp_utc']})" for e in cur_tracking) +
                     f" ({hist['evidence_id']}). Conversion counts around these dates may not be comparable.")
    for name, d in (("campaign", by_campaign), ("device", by_device)):
        sd = d["segment_decomposition"]
        if sd.get("decomposable"):
            z = [s["segment"] for s in sd["segments"] if s.get("note")]
            if z:
                flags.append(f"Segments with zero conversions in one period ({name}): {z[:5]} ({d['evidence_id']}).")
        else:
            flags.append(f"{name} decomposition not possible: {sd.get('reason')}")
    if search_scope and "keyword_coverage" in pack.get("by_keyword", {}):
        cov = pack["by_keyword"]["keyword_coverage"]["keyword_cost_share_of_search_campaign_cost_pct"]
        if any(v is not None and v < 95 for v in cov.values()):
            flags.append(f"Keyword data covers only part of Search spend: {cov} (%).")
    pack["data_quality_flags"] = flags or ["none detected by automatic checks"]
    pack["next_steps_hint"] = ("Label each suspected cause supported / ruled_out / cannot_be_determined. "
                               "Use event_impact for a specific change event, ga4_landing_page for landing-page "
                               "issues, run_sql_query for anything else.")
    return pack


@tool("event_impact",
      "Test whether a specific change event (by change_event_id) explains a metric change: compares the "
      "affected campaign before vs after the event (event day excluded) against the unaffected campaigns of "
      "the same type, lists other changes on the same campaign in the window (confounders) and tracking "
      "edits account-wide.",
      {"type": "object", "properties": {
          "change_event_id": {"type": "string"},
          "metric": {"type": "string", "enum": ["cost_per_conversion", "cpc", "conversion_rate_pct", "ctr_pct",
                                                "cost", "conversions", "clicks", "impressions"]},
          "days_before": {"type": "integer"}, "days_after": {"type": "integer"}, **OPT_CUSTOMER},
       "required": ["change_event_id"]})
def event_impact(ctx: ToolContext, change_event_id: str, metric: str = "cost_per_conversion",
                 days_before: int = 7, days_after: int = 7, customer_id=None) -> dict:
    evs = ctx.data.rows("ads_change_history")
    ev = next((x for x in evs if str(x.get("change_event_id")) == str(change_event_id)), None)
    if ev is None:
        raise ToolError(f"change_event_id {change_event_id!r} not found for this client")
    view = _event_view(ctx, ev)
    day = view["account_local_date"] or ev.get("date")
    d = A.parse_date(day)
    meta = ctx.data.meta()
    camp = ctx.data.rows("ads_campaign_daily")
    dmin = meta.get("data_start") or min(r["date"] for r in camp)
    dmax = meta.get("data_end") or max(r["date"] for r in camp)
    b0 = max((d - timedelta(days=int(days_before))).isoformat(), str(dmin))
    b1 = (d - timedelta(days=1)).isoformat()
    a0 = (d + timedelta(days=1)).isoformat()
    a1 = min((d + timedelta(days=int(days_after))).isoformat(), str(dmax))
    if a0 > a1:
        raise ToolError("no data after the event day")
    target = {str(ev.get("campaign_id") or "").lower(), str(ev.get("campaign_name") or "").strip().lower()} - {""}
    names = {str(r.get("campaign_name") or "").strip().lower() for r in camp} - {""}
    ids = {str(r.get("campaign_id") or "").lower() for r in camp} - {""}
    scope_note = "affected = the campaign named in the event; control = other campaigns of the same type"
    if target and not (target & (names | ids)):
        # the event names an ad, ad group or conversion action, not a campaign: look for one campaign whose
        # distinctive word appears in that name (e.g. 'Generic RSA #1' -> 'Search - Generic')
        label = " ".join(sorted(target))
        hits = [n for n in names if (n.split(" - ")[-1] if " - " in n else n) and
                re.search(r"(?<![a-z0-9])" + re.escape(n.split(" - ")[-1] if " - " in n else n) + r"(?![a-z0-9])", label)]
        if len(hits) == 1:
            target = {hits[0]}
            scope_note = (f"the event names '{label}', not a campaign; affected campaign inferred as '{hits[0]}' from "
                          "that name; control = other campaigns of the same type")
        else:
            target = set()
    if not target:
        scope_note = ("event is account-level or does not name a campaign (e.g. a conversion action); affected = all "
                      "campaigns, no control group. Use crosscheck_ads_vs_ga4 for tracking edits")
    is_t = lambda r: (str(r.get("campaign_id", "")).lower() in target or  # noqa: E731
                      str(r.get("campaign_name", "")).strip().lower() in target) if target else True
    ctype = next((r.get("campaign_type") for r in camp if is_t(r) and r.get("campaign_type")), None)

    def stats(rows):
        t = A.totals(rows, A.ADS_ADDITIVE)
        days = len({r["date"] for r in rows}) or 1
        p = A.present(t)
        p["days"] = days
        return t, p

    res: dict[str, Any] = {"event": {k: v for k, v in view.items() if not k.startswith("_")},
                           "time_zone_note": view["_tz_note"], "scope": scope_note,
                           "windows": {"before": [b0, b1], "event_day_excluded": day, "after": [a0, a1]},
                           "windows_note": "These are windows around the event, not the calendar weeks, so figures "
                                           "here differ from week-on-week figures for the same campaigns. Both are "
                                           "correct for their own periods."}
    groups = {"affected": [r for r in camp if is_t(r)]}
    if target:
        groups["control"] = [r for r in camp if not is_t(r) and (ctype is None or r.get("campaign_type") == ctype)]
    row_ids: list = []
    for gname, rows in groups.items():
        rb, ra = A.in_range(rows, b0, b1), A.in_range(rows, a0, a1)
        row_ids += [x.get("row_id") for x in rb + ra]
        tb, pb = stats(rb)
        ta, pa = stats(ra)
        # percentages come from exact totals, not from the rounded figures shown
        xb, xa = {**tb, **A.ads_derived(tb)}, {**ta, **A.ads_derived(ta)}
        vb, va = xb.get(metric), xa.get(metric)
        res[gname] = {"before": pb, "after": pa,
                      f"{metric}_change_pct": A.r(A.pct_change(vb, va)) if vb is not None and va is not None else None,
                      "cpc_change_pct": A.r(A.pct_change(xb.get("cpc"), xa.get("cpc"))),
                      "conversion_rate_change_pct": A.r(A.pct_change(xb.get("conversion_rate_pct"),
                                                                     xa.get("conversion_rate_pct")))}
        if gname == "control":
            res[gname]["campaign_type"] = ctype
    if "control" in res and res["affected"].get(f"{metric}_change_pct") is not None and \
            res["control"].get(f"{metric}_change_pct") is not None:
        res["difference_in_change_pp"] = A.r(res["affected"][f"{metric}_change_pct"] -
                                             res["control"][f"{metric}_change_pct"])
    # confounders
    others = []
    for x in evs:
        if x is ev:
            continue
        xd = x.get("date") or ""
        if b0 <= xd <= a1:
            v = _event_view(ctx, x)
            same = bool(target) and (str(x.get("campaign_id", "")).lower() in target or
                                     str(x.get("campaign_name", "")).strip().lower() in target)
            if same or v["tracking_related"]:
                others.append({k: v[k] for k in ("change_event_id", "timestamp_utc", "campaign_name",
                                                  "categories", "changed_fields", "tracking_related")}
                              | {"same_campaign": same})
    res["other_events_in_window"] = others
    res["reading_guide"] = ("Supported needs: the affected campaign moves after the event, the control does not "
                            "move the same way, no confounding event on the same campaign or tracking edit, and the "
                            "campaign accounts for a material share of the total change (see decompose_change).")
    params = {"change_event_id": change_event_id, "metric": metric, "days_before": days_before,
              "days_after": days_after}
    eid = ctx.record("event_impact", params, res, source_rows={"ads_campaign_daily": row_ids},
                     change_event_ids=[change_event_id] + [o["change_event_id"] for o in others],
                     description=f"before/after test for change event {change_event_id}")
    res["evidence_id"] = eid
    return res


# ================================================================== meta
@tool("get_client_info",
      "Client metadata for this session (name, Ads customer ID, GA4 property, currency, time zone, data range) "
      "and the standard comparison periods (last full Monday-Sunday week and the week before).",
      {"type": "object", "properties": {}})
def get_client_info(ctx: ToolContext) -> dict:
    meta = ctx.data.meta()
    end = meta.get("data_end") or max((r.get("date") or "" for r in ctx.data.rows("ads_campaign_daily")), default="")
    camp = ctx.data.rows("ads_campaign_daily")
    types = sorted({str(r.get("campaign_type")) for r in camp if r.get("campaign_type")})
    res = {"client_id": ctx.scope.client_id, "meta": meta,
           "standard_periods": A.standard_periods(str(end)) if end else None,
           "campaign_types": types,
           "campaigns": sorted({f"{r.get('campaign_name')} (id {r.get('campaign_id')}, {r.get('campaign_type')})"
                                for r in camp})[:50],
           "row_counts": {ds: len(ctx.data.rows(ds)) for ds in
                          ("ads_campaign_daily", "ads_keyword_daily", "ads_change_history",
                           "ga4_source_medium", "ga4_landing_page")}}
    res["evidence_id"] = ctx.record("get_client_info", {}, res, source_type="meta", description="client metadata")
    return res


@tool("get_evidence",
      "Re-read a stored evidence record (E-number) from earlier in this session instead of re-querying. "
      "Use for follow-up questions.",
      {"type": "object", "properties": {"evidence_id": {"type": "string"}}, "required": ["evidence_id"]})
def get_evidence(ctx: ToolContext, evidence_id: str) -> dict:
    ev = ctx.ledger.get(evidence_id)
    if ev is None:
        raise ToolError(f"no evidence {evidence_id} in this session; known: {list(ctx.ledger.entries)[-20:]}")
    return {"evidence_id": ev.id, "tool": ev.tool, "params": ev.params, "source_type": ev.source_type,
            "description": ev.description, "result": ev.result, "code": ev.code}
