"""Tools the agent can call. Each ClientTools object is locked to one client."""
from collections import defaultdict
from datetime import date, datetime
from zoneinfo import ZoneInfo

from . import data
from .data import PermissionDenied

ADS_SUMS = ["impressions", "clicks", "cost", "conversions", "conversions_value"]
GA4_SUMS = ["sessions", "engaged_sessions", "key_event_conversions", "purchase_revenue"]


def _ratio(a, b):
    return a / b if b else None


def _round(x, n=4):
    return None if x is None else round(x, n)


class ClientTools:
    def __init__(self, client_id: str):
        self.meta = data.load_meta(client_id)
        self.client_id = client_id

    def call(self, name: str, args: dict) -> dict:
        """Single entry point for the agent. Permission is checked here, in code."""
        args = dict(args)
        asked = args.pop("client_id", None)
        if asked is not None and asked != self.client_id:
            raise PermissionDenied(f"This session can only access '{self.client_id}'")
        allowed = {
            "get_campaign_metrics": self.get_campaign_metrics,
            "get_keyword_metrics": self.get_keyword_metrics,
            "get_change_history": self.get_change_history,
            "get_ga4_metrics": self.get_ga4_metrics,
            "explain_cpa_change": self.explain_cpa_change,
        }
        if name not in allowed:
            raise ValueError(f"Unknown tool: {name}")
        return allowed[name](**args)

    # ---------- helpers ----------
    def _rows(self, table, start, end, **filters):
        date.fromisoformat(start), date.fromisoformat(end)
        return [r for r in data.load_rows(self.client_id, table)
                if start <= r["date"] <= end
                and all(r.get(k) == v for k, v in filters.items() if v is not None)]

    def _group(self, rows, keys, sums):
        groups = defaultdict(list)
        for r in rows:
            groups[tuple(r[k] for k in keys)].append(r)
        out = []
        for key, items in sorted(groups.items()):
            g = dict(zip(keys, key))
            g.update({s: _round(sum(r[s] for r in items)) for s in sums})
            g["row_ids"] = [r["row_id"] for r in items]
            out.append(g)
        return out

    def _ads(self, table, start, end, group_by, filters):
        groups = self._group(self._rows(table, start, end, **filters), group_by, ADS_SUMS)
        for g in groups:
            g["cost_per_conversion"] = _round(_ratio(g["cost"], g["conversions"]))
            g["cpc"] = _round(_ratio(g["cost"], g["clicks"]))
            g["conversion_rate"] = _round(_ratio(g["conversions"], g["clicks"]), 6)
            g["ctr"] = _round(_ratio(g["clicks"], g["impressions"]), 6)
        return groups

    def _source(self, tool, **params):
        return {"tool": tool, "client_id": self.client_id, "params": params}

    # ---------- tools ----------
    def get_campaign_metrics(self, start, end, group_by=("campaign_name",), campaign_type=None,
                             campaign_name=None, device=None):
        f = dict(campaign_type=campaign_type, campaign_name=campaign_name, device=device)
        return {"source": self._source("get_campaign_metrics", start=start, end=end, group_by=list(group_by), **f),
                "rows": self._ads("campaign", start, end, list(group_by), f)}

    def get_keyword_metrics(self, start, end, group_by=("campaign_name", "keyword", "match_type"),
                            campaign_name=None, device=None):
        f = dict(campaign_name=campaign_name, device=device)
        return {"source": self._source("get_keyword_metrics", start=start, end=end, group_by=list(group_by), **f),
                "rows": self._ads("keyword", start, end, list(group_by), f)}

    def get_change_history(self, start, end):
        """Dates are in the account's time zone; stored timestamps are UTC."""
        tz = ZoneInfo(self.meta["timezone"])
        events = []
        for e in data.load_rows(self.client_id, "changes"):
            local = datetime.fromisoformat(e["timestamp_utc"].replace("Z", "+00:00")).astimezone(tz)
            if start <= local.date().isoformat() <= end:
                events.append({**e, "account_local_time": local.strftime("%a %Y-%m-%d %H:%M")})
        return {"source": self._source("get_change_history", start=start, end=end), "rows": events}

    def get_ga4_metrics(self, start, end, table="source_medium", session_source=None, session_medium=None):
        if table not in ("source_medium", "landing_page"):
            raise ValueError("table must be source_medium or landing_page")
        keys = ["session_source", "session_medium"] + (["landing_page"] if table == "landing_page" else [])
        f = dict(session_source=session_source, session_medium=session_medium)
        return {"source": self._source("get_ga4_metrics", start=start, end=end, table=table, **f),
                "rows": self._group(self._rows(table, start, end, **f), keys, GA4_SUMS)}

    def explain_cpa_change(self, before_start, before_end, after_start, after_end,
                           dimension="campaign_name", campaign_type="SEARCH"):
        """Split the change in cost per conversion into parts that add up to the total."""
        if dimension not in ("campaign_name", "device"):
            raise ValueError("dimension must be campaign_name or device")
        f = dict(campaign_type=campaign_type)
        before_rows = self._rows("campaign", before_start, before_end, **f)
        after_rows = self._rows("campaign", after_start, after_end, **f)

        def total(rows, k):
            return sum(r[k] for r in rows)

        C0, V0, K0 = (total(before_rows, k) for k in ("cost", "conversions", "clicks"))
        C1, V1, K1 = (total(after_rows, k) for k in ("cost", "conversions", "clicks"))
        if not V0 or not V1:
            return {"error": "A period has zero conversions; cost per conversion cannot be determined"}
        cpa0, cpa1 = C0 / V0, C1 / V1
        change = cpa1 - cpa0

        parts = []
        for name in sorted({r[dimension] for r in before_rows + after_rows}):
            b = [r for r in before_rows if r[dimension] == name]
            a = [r for r in after_rows if r[dimension] == name]
            c0, v0, c1, v1 = total(b, "cost"), total(b, "conversions"), total(a, "cost"), total(a, "conversions")
            s0, s1 = v0 / V0, v1 / V1
            contribution = c1 / V1 - c0 / V0 - cpa0 * (s1 - s0)
            part = {dimension: name, "contribution": _round(contribution),
                    "before_cpa": _round(_ratio(c0, v0)), "after_cpa": _round(_ratio(c1, v1)),
                    "own_cost_effect": None, "mix_effect": None}
            if v0 and v1:
                part["own_cost_effect"] = _round(s1 * (c1 / v1 - c0 / v0))
                part["mix_effect"] = _round((s1 - s0) * (c0 / v0 - cpa0))
            parts.append(part)

        result = {
            "source": self._source("explain_cpa_change", before=[before_start, before_end],
                                   after=[after_start, after_end], dimension=dimension, campaign_type=campaign_type),
            "before": {"cost": _round(C0), "conversions": _round(V0), "clicks": K0, "cost_per_conversion": _round(cpa0)},
            "after": {"cost": _round(C1), "conversions": _round(V1), "clicks": K1, "cost_per_conversion": _round(cpa1)},
            "change": _round(change),
            "change_pct": _round(100 * change / cpa0, 2) if cpa0 else None,
            "parts": parts,
            "unexplained_remainder": _round(change - sum(p["contribution"] for p in parts), 3),
            "row_ids": {"before": [r["row_id"] for r in before_rows], "after": [r["row_id"] for r in after_rows]},
        }
        if K0 and K1:
            cpc0, cpc1, cvr0, cvr1 = C0 / K0, C1 / K1, V0 / K0, V1 / K1
            result["click_price_effect"] = _round((cpc1 - cpc0) / cvr0)
            result["conversion_rate_effect"] = _round(cpc1 * (1 / cvr1 - 1 / cvr0))
        return result
