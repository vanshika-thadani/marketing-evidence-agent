# Write-up

**Architecture.** FastAPI server (`POST /chat`, streaming) → durable `Session` (one client, persisted to disk
with messages and an evidence ledger) → a plain tool-calling loop over the OpenAI-compatible LiteLLM endpoint.
I chose no agent framework: the parts graded here (permission checks, a verifier between the model and the user,
rate/budget control, streaming, redirects) all sit on the boundary between the model and the tools, and a ~200-line
loop keeps that boundary explicit and testable. Data access is one class (`DataStore`/`ScopedStore`) that could be
swapped for the Ads and GA4 APIs. Every tool result becomes an evidence record (E1, E2…) holding the tool, query
parameters, source row IDs / change-event IDs, and for code runs the code itself.

**Tools and why.** Raw-data tools mirror the brief: `ads_campaign_metrics`, `ads_keyword_metrics`,
`ads_change_history`, `ga4_source_medium`, `ga4_landing_page`. Analysis tools do the arithmetic the model must not:
`decompose_change` (exact segment contributions with rate/mix split, plus an LMDI driver split, e.g. CPC vs
conversion rate; both sum exactly, display rounding reported), `crosscheck_ads_vs_ga4` (Ads conversions vs GA4
google/cpc, non-paid separate, agree/disagree rule), `event_impact` (before/after for the campaign a change touched
vs a control group, confounders and tracking edits listed), and `investigate_metric_change`, which runs the standard
battery in one call so a full investigation fits in 3–5 LLM calls under the 10/min limit and 20 USD budget.
`run_sql_query` (read-only SQL over an in-memory copy of this client's data only) covers unanticipated questions. `web_search`, `draft_client_report`, `get_evidence` (follow-ups
reuse evidence instead of re-querying) and `submit_answer` complete the set.

**Stopping invented figures.** (1) All figures come from tools or read-only SQL queries; the prompt forbids arithmetic.
(2) A figure computed in SQL counts only if it depends on the data (see the scrambled-copy check below). (3) Answers are structured (`submit_answer`): findings must cite evidence IDs. (4) A deterministic verifier extracts
every number from the prose and checks it against the evidence the finding cites (rounding only to the displayed
precision); errors go back to the model (up to 2 rewrites), anything still unmatched is visibly marked ⚠️unverified.
(5) Contribution tables and source lists are rendered by code straight from the ledger, never retyped by the model.
The test `test_agent_loop_verifier_catches_then_corrects` shows a wrong CPA being caught and corrected.

**Restrictions and where they are enforced**

| Restriction | Enforced in |
|---|---|
| Session reads only its own client (data view built from session client ID, never from model output) | code (`tools/base.dispatch`, `ScopedStore`) |
| Identifier args (client/customer/property ID) must be the session's; other clients' IDs anywhere in args refused | code (`permissions.check_tool_args`), tested |
| Session ID cannot be reused for another client (403) | code (`SessionManager`), tested |
| Generated queries see only this client's data and cannot open files | code: each query gets a fresh in-memory SQLite database built from the session's client only; an authorizer allows only SELECT/read (no ATTACH, PRAGMA, VACUUM, writes, extensions, `random()` or `'now'`); time and size limits. No OS sandbox, so it behaves the same on every platform. Tested with file, ATTACH, PRAGMA and VACUUM attacks |
| A typed or invented number cannot become evidence through a query | code: the query is re-run on a scrambled copy of the data; columns that do not change are flagged `not_evidence_columns` and ignored by the verifier; real values are never altered |
| Figures must match tool output; findings must cite evidence; labels from a fixed set | code (`verify.py`), tested |
| Web results kept apart from client data; queries may not contain client name, IDs or figures | code (verifier, `web._guard`) |
| Report files only written to `reports/<session client>/` | code (path built from session) |
| LLM ≤9 calls/min, bounded back-off, hard budget stop, ≤10 steps per turn | code (`llm.py`, agent loop) |
| Label meanings, no unevidenced seasonality, separate paid/organic, reuse context, follow redirects | prompt (with tools that make it easy: `traffic_filter`, `event_impact`, `get_evidence`) |

**What I would build next.** Authenticated users mapped to allowed clients (today the request's `client_id` is
trusted); a properly isolated Python sandbox (gVisor/Firecracker) if questions ever need more than SQL; statistical tests (daily variance / CIs)
so "material" is quantified; real API connectors behind `DataStore`; an eval set of planted scenarios run nightly.

**What I would not trust it to do without a human.** Send anything to a client (drafts are marked for approval with
a reviewer checklist); change bids, budgets or tracking; call a cause "supported" in a high-stakes setting without a
person checking the before/after evidence; interpret web-search content, which is unverified.

**Known limits.** The scrambled-copy check stops typed numbers, but a deliberately crafted query (for example a typed number
plus a tiny multiple of real data) can still pass it; the SQL is shown with the source so a reviewer can see it.
`/clients` lists client names for the demo UI and would sit behind authentication in production.
