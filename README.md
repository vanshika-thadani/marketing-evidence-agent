# Ads investigation agent

Answers an account manager's question about one client by pulling evidence from Google Ads and GA4 data,
and returns an answer where every figure is traceable to a tool run, every cause is labelled
**supported / ruled out / cannot be determined**, and contributions add up to the total change.

## Run it (about 5 minutes)

```bash
python -m venv .venv && source .venv/bin/activate      # Python 3.11+
pip install -r requirements.txt
cp .env.example .env                                     # set LLM_API_KEY (never commit .env)
unzip fixtures.zip                                       # -> ./fixtures/<client_id>/...
python -m app.server                                     # http://localhost:8080
```

On Windows (PowerShell): `python -m venv .venv; .venv\Scripts\Activate.ps1`, `copy .env.example .env`, and
`Expand-Archive fixtures.zip -DestinationPath .`. The curl example below is for macOS/Linux shells; on Windows use
the web UI or `python -m app.cli --client acme`.

Open http://localhost:8080 for the chat UI, or use the CLI (`python -m app.cli --client acme`), or curl:

```bash
curl -N -X POST localhost:8080/chat -H 'Content-Type: application/json' \
  -d '{"client_id":"acme","session_id":"s-123","message":"What happened to cost per conversion last week?"}'
```

The reply streams as plain text by default (progress lines, then the answer). Add `"stream_format":"sse"`
(or `Accept: text/event-stream`) for Server-Sent Events, or `"stream_format":"ndjson"` for JSON lines.
Send another message to the same `session_id` while it is working and the agent picks it up at its next step.

**Different data directory:** `FIXTURES_DIR=/path/to/data python -m app.server`. Clients are discovered from the
sub-directories at request time; nothing about client IDs, dates or campaigns is hardcoded. "Last week" is derived
from the data end date (last complete Monday–Sunday week). Run `python scripts/check_schema.py /path/to/data` to see
how its fields map; field-name aliases live in `app/data/schema.py`.

**No fixtures yet?** `python scripts/make_synthetic_fixtures.py fixtures` builds three practice clients in the same
layout (acme: a real cause, globex: cannot be determined, initech: a conversion-tracking edit).

## Tests (no LLM calls, no budget used)

```bash
python -m pytest -q
```
Covers: cross-client refusal in tools, sessions and generated SQL (file, ATTACH, PRAGMA and VACUUM attempts;
invented numbers routed through a query); contributions summing to the total; verifier catching a wrong figure and the agent
correcting it; follow-ups reusing evidence; mid-task redirects; report drafts (saved, verified, client-scoped path);
web search never receiving client names, IDs or figures, and never supporting client findings. A scripted LLM stands in for the model.

## Deliverables

* Screen recording: _add link here_ (one full investigation + follow-up, and a refused cross-client request).
* `transcripts/`: run `python scripts/record_runs.py` against the running server to record the three runs
  (real cause + follow-up + report draft; cannot determine; cross-client attempt). Full server-side transcripts
  with every tool call are in `sessions/<id>/transcript.md`, evidence records in `sessions/<id>/evidence/`.
* Report drafts: `reports/<client_id>/*.md` (+ `.evidence.json`).
* Audit log of every tool call and refusal: `.state/audit.jsonl`. LLM spend: `.state/usage.json`.
* Write-up: `WRITEUP.md`.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `FIXTURES_DIR` | `./fixtures` | data directory (`<client_id>/*.json`) |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | –, –, `claude-sonnet-5-5` | OpenAI-compatible endpoint |
| `LLM_RPM` / `LLM_BUDGET_USD` | 9 / 18 | client-side rate limit and hard spend stop |
| `AGENT_MAX_STEPS` / `AGENT_MAX_REVISIONS` | 10 / 2 | LLM calls per turn / verifier-driven rewrites |
| `WEB_SEARCH_PROVIDER` | `duckduckgo` | `duckduckgo`, `tavily` (+`TAVILY_API_KEY`), `none` |
| `SESSIONS_DIR`, `REPORTS_DIR`, `STATE_DIR`, `PORT` | `./sessions`, `./reports`, `./.state`, 8080 | |

`GET /health` shows the model and spend so far.

### Custom calculations (no sandbox needed)

For questions the pre-built tools don't cover, the agent writes one read-only SQLite `SELECT` (`run_sql_query`).
Each query runs on a fresh in-memory database built only from this session's client, so other clients' data is
never loaded; reading files, `ATTACH`, `PRAGMA`, `VACUUM`, writes and extensions are refused, and queries are
time- and size-limited. This works the same on Linux, macOS and Windows, with no Docker.

The query also runs on a scrambled copy of the data. Any result column that is identical on both copies (for example
a typed number such as `SELECT 1999.98/2`) does not come from the data: it is shown but listed in
`not_evidence_columns`, and the verifier will not accept it as support for a figure.
