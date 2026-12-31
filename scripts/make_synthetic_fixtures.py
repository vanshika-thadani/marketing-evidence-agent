"""Generate synthetic practice fixtures in the brief's layout.

    python scripts/make_synthetic_fixtures.py [out_dir]   (default ./fixtures_synthetic)

Scenarios (planted so tests and demos have known answers):
  acme    - REAL CAUSE: Tue 2026-12-01 14:05 UTC the Generic Search campaign moved from
            Target CPA to Maximize Clicks -> CPC up, CVR down, Search CPA up. Red herrings:
            Brand budget raise (baseline week), Competitor ad edit, Brand negative keyword.
  globex  - CANNOT BE DETERMINED: from 2026-11-30 conversion rate falls on every campaign,
            device and keyword, and in GA4 organic too. No Search change lines up.
  initech - TRACKING EDIT: 2026-12-02 09:30 UTC a conversion action is removed from the
            Conversions column -> Ads conversions drop, GA4 key events do not. There is
            also a small tCPA change on Tue 2026-12-01 (the "bidding change on Tuesday").
Data covers 2026-10-12 .. 2026-12-06. GA4 landing-page rows add up to source/medium rows.
"""
from __future__ import annotations

import json
import random
import sys
from datetime import date, timedelta
from pathlib import Path

START, END = date(2026, 10, 12), date(2026, 12, 6)
DEVICES = [("MOBILE", 0.56, 0.92, 0.80), ("DESKTOP", 0.37, 1.10, 1.30), ("TABLET", 0.07, 0.95, 0.90)]
#            name    impr share  cpc x  cvr x


def days():
    d = START
    while d <= END:
        yield d
        d += timedelta(days=1)


CLIENTS = {
    "acme": {
        "meta": {"client_id": "acme", "client_name": "Acme Outdoor Gear", "ads_customer_id": "482-193-7750",
                 "ga4_property_id": "properties/318842201", "currency": "USD", "time_zone": "America/New_York"},
        "aov": 95.0,
        "campaigns": [
            ("1001", "Brand | Search", "SEARCH", 4000, .18, .55, .11, .93,
             [("k1001a", "acme outdoor", "EXACT", .55), ("k1001b", "acme gear", "PHRASE", .30),
              ("k1001c", "acme boots", "BROAD", .15)]),
            ("1002", "Generic | Hiking Boots | Search", "SEARCH", 30000, .045, 1.9, .035, .55,
             [("k1002a", "hiking boots", "BROAD", .40), ("k1002b", "waterproof hiking boots", "PHRASE", .25),
              ("k1002c", "best hiking boots", "PHRASE", .20), ("k1002d", "mens hiking boots", "EXACT", .15)]),
            ("1003", "Competitor Terms | Search", "SEARCH", 8000, .03, 2.6, .02, .35,
             [("k1003a", "trailpeak boots", "EXACT", .6), ("k1003b", "summitco hiking", "PHRASE", .4)]),
            ("1004", "PMax | All Products", "PERFORMANCE_MAX", 60000, .012, .8, .025, None, None),
            ("1005", "Display | Remarketing", "DISPLAY", 90000, .004, .45, .012, None, None),
        ],
        "events": [
            ("2026-11-18T13:02:44Z", "CAMPAIGN_BUDGET", "UPDATE", "1004", ["amount"], {"amount": 400.0},
             {"amount": 450.0}),
            ("2026-11-25T16:20:05Z", "CAMPAIGN_BUDGET", "UPDATE", "1001", ["amount"], {"amount": 120.0},
             {"amount": 160.0}),
            ("2026-12-01T14:05:12Z", "CAMPAIGN", "UPDATE", "1002", ["bidding_strategy_type", "target_cpa"],
             {"bidding_strategy_type": "TARGET_CPA", "target_cpa": 45.0},
             {"bidding_strategy_type": "MAXIMIZE_CLICKS", "target_cpa": None}),
            ("2026-12-02T10:12:31Z", "AD_GROUP_CRITERION", "CREATE", "1001", ["negative", "keyword.text"],
             None, {"negative": True, "keyword.text": "acme jobs"}),
            ("2026-12-03T11:40:00Z", "AD_GROUP_AD", "UPDATE", "1003", ["responsive_search_ad.headlines"],
             {"headlines": ["Better Than TrailPeak", "Free Shipping"]},
             {"headlines": ["Switch & Save 15%", "Free Shipping"]}),
        ],
    },
    "globex": {
        "meta": {"client_id": "globex", "client_name": "Globex Home Services", "ads_customer_id": "731-550-2048",
                 "ga4_property_id": "properties/327710093", "currency": "USD", "time_zone": "America/Chicago"},
        "aov": 180.0,
        "campaigns": [
            ("2001", "Brand - Search", "SEARCH", 3000, .16, .9, .14, .9,
             [("k2001a", "globex plumbing", "EXACT", .6), ("k2001b", "globex home services", "PHRASE", .4)]),
            ("2002", "Services - Plumbing - Search", "SEARCH", 22000, .05, 4.2, .06, .5,
             [("k2002a", "plumber near me", "BROAD", .45), ("k2002b", "emergency plumber", "PHRASE", .35),
              ("k2002c", "drain cleaning", "EXACT", .20)]),
            ("2003", "Services - HVAC - Search", "SEARCH", 15000, .045, 5.1, .05, .45,
             [("k2003a", "hvac repair", "BROAD", .5), ("k2003b", "furnace repair", "PHRASE", .3),
              ("k2003c", "ac tune up", "EXACT", .2)]),
            ("2004", "PMax - Leads", "PERFORMANCE_MAX", 40000, .01, 1.4, .03, None, None),
        ],
        "events": [
            ("2026-11-16T20:11:09Z", "AD_GROUP_AD", "UPDATE", "2002", ["responsive_search_ad.descriptions"],
             {"descriptions": ["Same-day service"]}, {"descriptions": ["Same-day service. Licensed & insured."]}),
            ("2026-11-24T15:00:41Z", "AD_GROUP_CRITERION", "CREATE", "2003", ["keyword.text", "keyword.match_type"],
             None, {"keyword.text": "emergency hvac repair", "keyword.match_type": "EXACT"}),
            ("2026-12-02T18:30:00Z", "CAMPAIGN_BUDGET", "UPDATE", "2004", ["amount"], {"amount": 300.0},
             {"amount": 340.0}),
        ],
    },
    "initech": {
        "meta": {"client_id": "initech", "client_name": "Initech Software", "ads_customer_id": "264-908-1137",
                 "ga4_property_id": "properties/341209876", "currency": "USD", "time_zone": "Europe/London"},
        "aov": 0.0,
        "campaigns": [
            ("3001", "Brand Search", "SEARCH", 2500, .2, 1.1, .12, .95,
             [("k3001a", "initech", "EXACT", .7), ("k3001b", "initech crm", "PHRASE", .3)]),
            ("3002", "Non-Brand - CRM Software", "SEARCH", 18000, .035, 6.5, .04, .4,
             [("k3002a", "crm software", "BROAD", .5), ("k3002b", "crm for small business", "PHRASE", .3),
              ("k3002c", "best crm", "EXACT", .2)]),
            ("3003", "Non-Brand - Invoicing", "SEARCH", 9000, .04, 4.8, .045, .5,
             [("k3003a", "invoicing software", "PHRASE", .6), ("k3003b", "online invoice tool", "BROAD", .4)]),
            ("3004", "Display - Prospecting", "DISPLAY", 70000, .003, .9, .008, None, None),
        ],
        "events": [
            ("2026-11-20T09:15:00Z", "CAMPAIGN", "UPDATE", "3003", ["status"], {"status": "PAUSED"},
             {"status": "ENABLED"}),
            ("2026-12-01T10:02:17Z", "CAMPAIGN", "UPDATE", "3002", ["target_cpa"], {"target_cpa": 160.0},
             {"target_cpa": 150.0}),
            ("2026-12-02T09:30:00Z", "CONVERSION_ACTION", "UPDATE", None,
             ["include_in_conversions_metric"],
             {"name": "Demo request form submit", "include_in_conversions_metric": True},
             {"name": "Demo request form submit", "include_in_conversions_metric": False}),
        ],
    },
}

GA4_OTHER = {  # (source, medium, sessions/day, key-event rate)
    "acme": [("google", "organic", 2600, .022), ("(direct)", "(none)", 1500, .03), ("newsletter", "email", 400, .05),
             ("bing", "cpc", 350, .03), ("facebook", "paid_social", 600, .012), ("blog.trailtalk.com", "referral", 150, .02)],
    "globex": [("google", "organic", 1800, .04), ("(direct)", "(none)", 900, .05), ("bing", "cpc", 250, .045),
               ("nextdoor", "referral", 120, .06)],
    "initech": [("google", "organic", 2200, .015), ("(direct)", "(none)", 1100, .02), ("linkedin", "paid_social", 500, .01),
                ("newsletter", "email", 300, .03), ("bing", "cpc", 200, .025)],
}
PAGES = {
    "acme": [("/", .30, 1.0), ("/hiking-boots", .35, 1.3), ("/sale", .15, 1.1), ("/brand/acme", .12, 0.9), ("/blog/boot-guide", .08, 0.3)],
    "globex": [("/", .35, 1.0), ("/plumbing", .30, 1.3), ("/hvac", .25, 1.2), ("/contact", .10, 0.6)],
    "initech": [("/", .30, 0.8), ("/crm", .30, 1.3), ("/invoicing", .20, 1.1), ("/pricing", .12, 1.4), ("/blog", .08, 0.2)],
}


def effects(client: str, cid: str, d: date) -> dict:
    e = {"impr": 1.0, "ctr": 1.0, "cpc": 1.0, "cvr": 1.0, "is": 1.0, "ads_conv": 1.0, "site_cvr": 1.0}
    if date(2026, 11, 27) <= d <= date(2026, 11, 28):     # Black Friday weekend demand
        e["impr"] *= 1.2
        e["cvr"] *= 1.08
        e["site_cvr"] *= 1.08
    if client == "acme" and cid == "1002":
        if d == date(2026, 12, 1):
            k = 0.6                                         # change made 09:05 local; partial day
        elif d > date(2026, 12, 1):
            k = 1.0
        else:
            k = 0.0
        e["cpc"] *= 1 + 0.6 * k
        e["impr"] *= 1 + 0.12 * k
        e["is"] *= 1 + 0.24 * k
        e["cvr"] *= 1 - 0.15 * k
    if client == "globex" and d >= date(2026, 11, 30):
        e["cvr"] *= 0.76
        e["site_cvr"] *= 0.78
    if client == "initech" and d >= date(2026, 12, 2):
        e["ads_conv"] *= 0.55 if d > date(2026, 12, 2) else 0.75
    if client == "initech" and cid == "3002" and d >= date(2026, 12, 1):
        e["cpc"] *= 0.98
    return e


def gen(client: str, cfg: dict, out: Path) -> None:
    rng = random.Random(sum(map(ord, client)) * 7919)   # deterministic per client
    n = lambda s=0.06: max(0.0, rng.gauss(1.0, s))  # noqa: E731
    pfx = client[:3]
    camp_rows, kw_rows = [], []
    true_conv_by_day: dict[str, float] = {}
    clicks_by_day: dict[str, float] = {}
    cid_n = kid_n = 0
    for d in days():
        ds = d.isoformat()
        dow = 0.85 if d.weekday() >= 5 else 1.0
        for (cid, name, ctype, impr, ctr, cpc, cvr, is_, kws) in cfg["campaigns"]:
            e = effects(client, cid, d)
            for dev, share, cpcx, cvrx in DEVICES:
                parts = kws or [(None, None, None, 1.0)]
                acc = {"impressions": 0, "clicks": 0, "cost": 0.0, "conversions": 0.0, "conversions_value": 0.0}
                for (kid, text, mt, ksh) in parts:
                    im = int(impr * share * ksh * dow * e["impr"] * n(0.08))
                    cl = int(round(im * ctr * e["ctr"] * n(0.08)))
                    co = round(cl * cpc * cpcx * e["cpc"] * n(0.05), 2)
                    true_cv = cl * cvr * cvrx * e["cvr"] * n(0.15)
                    cv = round(true_cv * e["ads_conv"], 2)
                    val = round(cv * cfg["aov"] * n(0.1), 2)
                    true_conv_by_day[ds] = true_conv_by_day.get(ds, 0) + true_cv
                    clicks_by_day[ds] = clicks_by_day.get(ds, 0) + cl
                    for k, v in (("impressions", im), ("clicks", cl), ("cost", co), ("conversions", cv),
                                 ("conversions_value", val)):
                        acc[k] += v
                    if kid:
                        kid_n += 1
                        kw_rows.append({"row_id": f"{pfx}-kw-{kid_n:06d}", "date": ds, "campaign_id": cid,
                                        "campaign_name": name, "ad_group_id": cid + "01", "ad_group_name": name.split("|")[-1].strip() + " - core",
                                        "keyword_id": kid, "keyword_text": text, "match_type": mt, "device": dev,
                                        "impressions": im, "clicks": cl, "cost": co, "conversions": cv})
                cid_n += 1
                row = {"row_id": f"{pfx}-cmp-{cid_n:06d}", "date": ds, "campaign_id": cid, "campaign_name": name,
                       "campaign_type": ctype, "device": dev, "impressions": acc["impressions"],
                       "clicks": acc["clicks"], "cost": round(acc["cost"], 2),
                       "conversions": round(acc["conversions"], 2),
                       "conversions_value": round(acc["conversions_value"], 2)}
                if is_ is not None:
                    row["search_impression_share"] = round(min(0.99, is_ * e["is"] * n(0.03)), 4)
                camp_rows.append(row)
    # change history
    ch = []
    names = {c[0]: c[1] for c in cfg["campaigns"]}
    for i, (ts, res, op, cid, fields, old, new) in enumerate(cfg["events"], 1):
        ch.append({"change_event_id": f"{pfx}-chg-{i:04d}", "change_date_time": ts, "change_resource_type": res,
                   "resource_change_operation": op, "campaign_id": cid, "campaign_name": names.get(cid),
                   "changed_fields": fields, "old_value": old, "new_value": new,
                   "user_email": f"specialist{i % 3 + 1}@agency.example", "client_type": "GOOGLE_ADS_WEB_CLIENT"})
    # GA4: landing-page rows first, then sum to source/medium
    lp_rows, sm_rows = [], []
    lp_n = sm_n = 0
    for d in days():
        ds = d.isoformat()
        e = effects(client, "", d)
        sources = [("google", "cpc", clicks_by_day[ds] * 0.93, None)] + \
                  [(s, m, base * (0.85 if d.weekday() >= 5 else 1.0) * n(0.07), rate) for s, m, base, rate in GA4_OTHER[client]]
        for s, m, sess_f, rate in sources:
            sess = int(sess_f)
            if rate is None:
                kev_total = true_conv_by_day[ds] * 0.88 * n(0.05)
            else:
                kev_total = sess * rate * e["site_cvr"] * n(0.12)
            pages = PAGES[client]
            wsum = sum(sh * cw for _, sh, cw in pages)
            agg = {"sessions": 0, "key_event_conversions": 0, "total_revenue": 0.0}
            for path, sh, cw in pages:
                ps = int(round(sess * sh))
                pk = int(round(kev_total * sh * cw / wsum))
                rev = round(pk * (cfg["aov"] or 0) * n(0.08), 2)
                lp_n += 1
                lp_rows.append({"row_id": f"{pfx}-lp-{lp_n:06d}", "date": ds, "source": s, "medium": m,
                                "landing_page": path, "sessions": ps, "key_event_conversions": pk,
                                "total_revenue": rev})
                agg["sessions"] += ps
                agg["key_event_conversions"] += pk
                agg["total_revenue"] += rev
            sm_n += 1
            sm_rows.append({"row_id": f"{pfx}-sm-{sm_n:06d}", "date": ds, "source": s, "medium": m,
                            "sessions": agg["sessions"], "key_event_conversions": agg["key_event_conversions"],
                            "total_revenue": round(agg["total_revenue"], 2)})
    d = out / client
    d.mkdir(parents=True, exist_ok=True)
    meta = dict(cfg["meta"], data_start=START.isoformat(), data_end=END.isoformat())
    files = {"meta.json": meta, "ads_campaign_daily.json": camp_rows, "ads_keyword_daily.json": kw_rows,
             "ads_change_history.json": ch, "ga4_source_medium.json": sm_rows, "ga4_landing_page.json": lp_rows}
    for f, v in files.items():
        (d / f).write_text(json.dumps(v, indent=1))
    print(f"{client}: {len(camp_rows)} campaign rows, {len(kw_rows)} keyword rows, {len(ch)} changes, "
          f"{len(sm_rows)} GA4 source/medium rows, {len(lp_rows)} landing-page rows")


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "fixtures_synthetic")
    for c, cfg in CLIENTS.items():
        gen(c, cfg, out)
    (out / "README.md").write_text(
        "# Synthetic fixtures\n\nGenerated by `scripts/make_synthetic_fixtures.py` for tests and demos. "
        "Same layout as the brief's fixtures.zip (`<client_id>/meta.json`, `ads_campaign_daily.json`, "
        "`ads_keyword_daily.json`, `ads_change_history.json`, `ga4_source_medium.json`, "
        "`ga4_landing_page.json`). See the script docstring for the planted scenarios.\n")


if __name__ == "__main__":
    main()
