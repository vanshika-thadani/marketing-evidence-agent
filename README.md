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
the web UI at http://localhost:8080.

Open http://localhost:8080 for the chat UI, or call the endpoint with curl:

```bash
curl -N -X POST localhost:8080/chat -H 'Content-Type: application/json' \
  -d '{"client_id":"acme","session_id":"s-123","message":"What happened to cost per conversion last week?"}'
```

The reply streams as plain text by default (progress lines, then the answer). Add `"stream_format":"sse"`
(or `Accept: text/event-stream`) for Server-Sent Events, or `"stream_format":"ndjson"` for JSON lines.
Send another message to the same `session_id` while it is working and the agent picks it up at its next step.

**Different data directory:** `FIXTURES_DIR=/path/to/data python -m app.server`. Clients are discovered from the
sub-directories at request time; nothing about client IDs, dates or campaigns is hardcoded. "Last week" is derived
from the data end date (last complete Monday–Sunday week).
Field-name aliases live in `app/data/schema.py`.

## Tests (no LLM calls, no budget used)

Unzip `fixtures.zip` first; the tests run on that data with a scripted stand-in for the model.

```bash
python -m pytest -q
```
Covers: cross-client refusal in tools, sessions and generated SQL (file, ATTACH, PRAGMA and VACUUM attempts;
invented numbers routed through a query); the verifier catching a wrong figure and the agent correcting it;
follow-ups reusing evidence; mid-task redirects; repair of a broken tool call seen in a real run.

## Deliverables

* Screen recording: https://drive.google.com/file/d/1f_svK_4ihvk0ZNp8tEMe1j11iR3PrDow/view?usp=sharing (one full investigation + follow-up, and a refused cross-client request).
* `transcripts/`: three saved runs (real cause + follow-up + report draft; cannot determine; cross-client attempt).
  Every chat in the UI is saved automatically to `sessions/<session_id>/transcript.md` (each tool call, refusal,
  verifier result and the answer), with evidence records in `sessions/<session_id>/evidence/`. Copy a session's
  transcript into `transcripts/` to keep it.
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
