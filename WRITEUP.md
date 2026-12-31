# Write-up

**Architecture.** FastAPI (`POST /chat`, streaming) → a durable session tied to one client (messages and an
evidence ledger saved to disk) → a plain tool-calling loop over the LiteLLM endpoint. I used no agent framework: what
is graded here (permission checks, a verifier between model and user, rate and budget control, redirects) sits on
the boundary between the model and the tools, and a small loop keeps that boundary explicit and testable. All data
access goes through one class (`DataStore`), so the fixtures can be swapped for the real APIs. Every tool result is
saved as evidence (E1, E2…) with its tool, parameters, source row or change-event IDs, and any SQL.

**Tools and why.** Data tools mirror the brief: `ads_campaign_metrics`, `ads_keyword_metrics`, `ads_change_history`,
`ga4_source_medium`, `ga4_landing_page`. Analysis tools do the arithmetic the model must not: `decompose_change`
(contributions by campaign/device/keyword plus a CPC vs conversion-rate split, both summing exactly to the total),
`event_impact` (before/after for the campaign a change touched vs a control group), `crosscheck_ads_vs_ga4` (paid and
non-paid separated; caps how much of a drop a tracking edit can explain), and `investigate_metric_change`, which runs
the standard checks in one call so an investigation fits the 10 calls/min limit. `run_sql_query` handles questions I
did not anticipate. `get_evidence`, `draft_client_report`, `web_search` and `submit_answer` complete the set.

**Stopping invented figures.** The model never does arithmetic: every number comes from a tool or a SQL query. A
deterministic verifier checks every number in the answer against the evidence its finding cites and sends mismatches
back (up to two rewrites); anything still unmatched is marked ⚠️. Tables and source lists are built by code from the
evidence, not typed by the model. A SQL column counts as evidence only if it changes when the query is re-run on a
scrambled copy of the data, so a typed number cannot pass as a result. `test_agent_loop_verifier_catches_then_corrects`
shows a wrong figure being caught and corrected.

**Restrictions and where they are enforced**

| Restriction | Enforced in |
|---|---|
| A session reads only its own client; the data view comes from the session, never from the model | code (`tools/base.py`, `data/store.py`), tested |
| Another client's ID or name in any tool argument is refused | code (`permissions.py`), tested |
| A session cannot be reused for another client (HTTP 403) | code (`session.py`), tested |
| Generated SQL runs on an in-memory database holding only this client's rows; no files, ATTACH, PRAGMA, VACUUM, writes or extensions; time and size limits | code (`tools/sql_tool.py`), tested |
| Typed or invented numbers in SQL are not evidence | code (scrambled-copy check), tested |
| Figures must match cited evidence; labels from a fixed set; no empty or broken answers; a client message when one is asked for | code (`verify.py`, `agent.py`), tested |
| A tracking edit is credited with at most the Ads-only share of a conversion drop | code computes the cap (`crosscheck_ads_vs_ga4`); prompt applies it |
| Web results never support client findings; queries cannot contain client names, IDs or figures | code (`verify.py`, `tools/web.py`) |
| Report drafts are written only to `reports/<session client>/` | code (`tools/report.py`) |
| At most 9 LLM calls/min, bounded back-off, hard budget stop, at most 10 steps per turn | code (`llm.py`, `agent.py`) |
| Label meanings, no unevidenced seasonality, separate paid and organic, reuse earlier evidence, "we recommend" in client messages | prompt (supported by tools such as `traffic_filter` and `get_evidence`) |

**What I would build next.** Logins mapped to allowed clients (today the request's `client_id` is trusted);
significance tests so "material" is quantified; real Google Ads and GA4 connectors behind `DataStore`; a nightly eval
on planted scenarios.

**What I would not trust it to do without a human.** Send anything to a client (drafts wait for a reviewer); change
bids, budgets or tracking; label a high-stakes cause "supported" without a person checking the before/after evidence;
rely on web results, which are unverified.

**Known limits.** A deliberately crafted query (a typed number plus a tiny multiple of real data) can pass the
scrambled-copy check; the SQL is shown with every result so a reviewer can see it. `/clients` lists client names for
the demo UI and would sit behind authentication in production.
