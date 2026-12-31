"""Map raw fixture rows onto canonical field names.

The brief says evaluation data shares the layout and schema of fixtures.zip.
To be robust to small naming differences (e.g. `campaign` vs `campaign_name`,
`change_date_time` vs `timestamp`) each canonical field accepts a list of
aliases. Unknown fields are kept unchanged, so they stay available to
run_sql_query. Run `python scripts/check_schema.py` to see how a data directory maps.
"""
from __future__ import annotations

from typing import Any

DATASET_FILES = {
    "meta": "meta.json",
    "ads_campaign_daily": "ads_campaign_daily.json",
    "ads_keyword_daily": "ads_keyword_daily.json",
    "ads_change_history": "ads_change_history.json",
    "ga4_source_medium": "ga4_source_medium.json",
    "ga4_landing_page": "ga4_landing_page.json",
}

_COMMON_ADS = {
    "row_id": ["row_id", "id", "rowId"],
    "date": ["date", "day", "segments_date", "segments.date"],
    "customer_id": ["customer_id", "customerId", "ads_customer_id", "account_id"],
    "campaign_id": ["campaign_id", "campaignId", "campaign.id"],
    "campaign_name": ["campaign_name", "campaign", "campaignName", "campaign.name"],
    "campaign_type": ["campaign_type", "advertising_channel_type", "channel_type",
                      "campaign_channel_type", "campaign.advertising_channel_type"],
    "device": ["device", "segments_device", "segments.device"],
    "impressions": ["impressions", "metrics.impressions"],
    "clicks": ["clicks", "metrics.clicks"],
    "cost": ["cost", "spend", "cost_account_currency", "metrics.cost"],
    "conversions": ["conversions", "metrics.conversions"],
    "conversion_value": ["conversion_value", "conversions_value", "conv_value",
                         "metrics.conversions_value"],
}

ALIASES: dict[str, dict[str, list[str]]] = {
    "ads_campaign_daily": dict(_COMMON_ADS),
    "ads_keyword_daily": {
        **_COMMON_ADS,
        "ad_group_id": ["ad_group_id", "adgroup_id", "adGroupId", "ad_group.id"],
        "ad_group_name": ["ad_group_name", "ad_group", "adgroup_name", "ad_group.name"],
        "keyword_id": ["keyword_id", "criterion_id", "ad_group_criterion_id", "keywordId"],
        "keyword_text": ["keyword_text", "keyword", "keyword.text", "keywordText"],
        "match_type": ["match_type", "keyword_match_type", "matchType", "keyword.match_type"],
    },
    "ads_change_history": {
        "change_event_id": ["change_event_id", "event_id", "changeEventId", "id", "row_id"],
        "timestamp": ["timestamp_utc", "change_date_time", "timestamp", "change_timestamp", "changed_at",
                      "date_time", "datetime", "change_time", "event_time"],
        "customer_id": ["customer_id", "customerId", "account_id"],
        "resource_type": ["change_resource_type", "resource_type", "resource", "entity_type"],
        "operation": ["resource_change_operation", "operation", "change_type", "action"],
        "changed_fields": ["changed_fields", "field", "fields", "changed_field"],
        "old_value": ["old_value", "old", "old_resource", "before", "previous_value"],
        "new_value": ["new_value", "new", "new_resource", "after", "current_value"],
        "user_email": ["user_email", "user", "changed_by", "actor"],
        "client_type": ["client_type", "source", "tool"],
        "campaign_id": ["campaign_id", "campaignId", "campaign.id"],
        "campaign_name": ["campaign_name", "campaign", "campaignName", "resource_name"],
        "ad_group_id": ["ad_group_id", "adgroup_id"],
        "ad_group_name": ["ad_group_name", "ad_group"],
        "keyword_id": ["keyword_id", "criterion_id"],
        "keyword_text": ["keyword_text", "keyword"],
        "description": ["description", "summary", "details"],
    },
    "ga4_source_medium": {
        "row_id": ["row_id", "id"],
        "date": ["date", "day"],
        "property_id": ["property_id", "ga4_property_id", "property"],
        "source": ["source", "session_source", "sessionSource"],
        "medium": ["medium", "session_medium", "sessionMedium"],
        "source_medium": ["source_medium", "sessionSourceMedium", "session_source_medium"],
        "sessions": ["sessions"],
        "key_event_conversions": ["key_event_conversions", "key_events", "keyEvents",
                                  "conversions"],
        "revenue": ["revenue", "total_revenue", "purchase_revenue", "totalRevenue"],
    },
}
ALIASES["ga4_landing_page"] = {
    **ALIASES["ga4_source_medium"],
    "landing_page": ["landing_page", "landing_page_plus_query_string", "landingPage",
                     "page", "landing_page_path"],
}

NUMERIC = {"impressions", "clicks", "cost", "conversions", "conversion_value",
           "sessions", "key_event_conversions", "revenue"}
UPPER = {"device", "campaign_type", "match_type"}
ID_FIELDS = {"row_id", "change_event_id", "campaign_id", "ad_group_id", "keyword_id",
             "customer_id", "property_id"}

META_ALIASES = {
    "client_id": ["client_id", "id", "client"],
    "client_name": ["client_name", "name", "clientName"],
    "ads_customer_id": ["ads_customer_id", "google_ads_customer_id", "customer_id",
                        "ads_account_id", "googleAdsCustomerId"],
    "ga4_property_id": ["ga4_property_id", "ga4_property", "property_id", "ga4PropertyId"],
    "currency": ["currency", "currency_code", "account_currency"],
    "time_zone": ["time_zone", "timezone", "account_time_zone"],
    "data_start": ["data_start", "start_date", "date_from", "data_start_date"],
    "data_end": ["data_end", "end_date", "date_to", "data_end_date"],
}


def _num(v: Any) -> float:
    if v is None or v == "":
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", ""))
    except ValueError:
        return 0.0


def _first(row: dict, names: list[str]) -> tuple[bool, Any, str | None]:
    for n in names:
        if n in row:
            return True, row[n], n
        # dotted path support: {"metrics": {"clicks": 1}}
        if "." in n:
            cur: Any = row
            ok = True
            for part in n.split("."):
                if isinstance(cur, dict) and part in cur:
                    cur = cur[part]
                else:
                    ok = False
                    break
            if ok:
                return True, cur, n
    return False, None, None


def normalize_row(dataset: str, raw: dict) -> dict:
    aliases = ALIASES.get(dataset, {})
    out: dict[str, Any] = {}
    used: set[str] = set()
    for canon, names in aliases.items():
        found, val, name = _first(raw, names)
        if found:
            out[canon] = val
            if name:
                used.add(name.split(".")[0])
    # keep every other field so nothing in the source is lost
    for k, v in raw.items():
        if k not in used and k not in out:
            out[k] = v

    if dataset.startswith("ads_") and "cost" not in out and "cost_micros" in raw:
        out["cost"] = _num(raw["cost_micros"]) / 1_000_000
    for k in NUMERIC:
        if k in out:
            out[k] = _num(out[k])
    for k in UPPER:
        if isinstance(out.get(k), str):
            out[k] = out[k].strip().upper()
    for k in ID_FIELDS:
        if k in out and out[k] is not None and not isinstance(out[k], str):
            out[k] = str(out[k])
    if "date" in out and out["date"] is not None:
        out["date"] = str(out["date"])[:10]
    if dataset.startswith("ga4_"):
        if ("source" not in out or "medium" not in out) and isinstance(out.get("source_medium"), str):
            parts = [p.strip() for p in out["source_medium"].split("/", 1)]
            out.setdefault("source", parts[0])
            out.setdefault("medium", parts[1] if len(parts) > 1 else "")
        out["source"] = str(out.get("source", "")).strip()
        out["medium"] = str(out.get("medium", "")).strip()
        out["source_medium"] = f"{out['source']} / {out['medium']}"
    if dataset == "ads_change_history":
        if isinstance(out.get("changed_fields"), str):
            out["changed_fields"] = [s.strip() for s in out["changed_fields"].split(",") if s.strip()]
        out["timestamp"] = str(out.get("timestamp") or "")
        out["date"] = out["timestamp"][:10]
    return out


def normalize_meta(raw: dict) -> dict:
    out = dict(raw)
    for canon, names in META_ALIASES.items():
        found, val, _ = _first(raw, names)
        if found:
            out[canon] = val
    return out
