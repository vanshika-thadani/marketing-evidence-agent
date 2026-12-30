# Marketing Evidence Agent

A chat agent that explains changes in ad performance using Google Ads and GA4 data, with a source for every figure.

**Status:** in progress

## Planned features
- Streaming chat at `POST /chat`
- Google Ads and GA4 data tools
- Client permissions enforced in code
- Figures calculated by code, with sources
- Causes labelled: supported, ruled out, or cannot be determined

## Stack
Python, FastAPI, OpenAI-compatible client (LiteLLM), plain tool-calling loop

## Configuration
| Variable | Purpose |
|---|---|
| `FIXTURES_DIR` | Data folder (default `./fixtures`) |
| `LLM_BASE_URL` | LiteLLM endpoint |
| `LLM_API_KEY` | API key (never commit it) |
| `LLM_MODEL` | Model name |

## How to run
To be added once the code is ready.
