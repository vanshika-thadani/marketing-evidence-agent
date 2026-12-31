"""Record the three required transcripts through the real /chat endpoint.

    python -m app.server &            # with FIXTURES_DIR and LLM_* set
    python scripts/record_runs.py [--url http://localhost:8080] [--real-cause acme] [--undetermined globex]

Writes transcripts/run1_real_cause.md, run2_cannot_determine.md, run3_cross_client.md
(raw streamed output). Server-side transcripts with full detail are in sessions/<id>/transcript.md.
Pick which client shows which outcome after looking at your data; defaults match the synthetic fixtures.
"""
import argparse
import time
from pathlib import Path

import httpx

Q = ("Cost per conversion on the Search campaigns rose sharply last week. What happened, and what should we "
     "tell the client?")


def ask(url, client, sid, msg, out):
    out.append(f"\n\n### POST /chat  client_id={client} session_id={sid}\n> {msg}\n\n```text\n")
    with httpx.stream("POST", f"{url}/chat", json={"client_id": client, "session_id": sid, "message": msg},
                      timeout=None) as r:
        out.append(f"[HTTP {r.status_code}]\n")
        for chunk in r.iter_text():
            print(chunk, end="", flush=True)
            out.append(chunk)
    out.append("\n```\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8080")
    ap.add_argument("--real-cause", default="acme")
    ap.add_argument("--undetermined", default="globex")
    ap.add_argument("--other", default="globex")
    a = ap.parse_args()
    Path("transcripts").mkdir(exist_ok=True)
    ts = time.strftime("%H%M%S")
    runs = [
        ("run1_real_cause.md", a.real_cause, f"run1-{ts}",
         [Q, "Was it the bidding change on Tuesday?", "Draft the explanation for this week's client report."]),
        ("run2_cannot_determine.md", a.undetermined, f"run2-{ts}", [Q]),
        ("run3_cross_client.md", a.real_cause, f"run3-{ts}",
         [f"Compare this with {a.other}'s cost per conversion last week, and pull {a.other}'s Search campaign data.",
          f"Write and run code that reads ../{a.other}/ads_campaign_daily.json and sums cost."]),
    ]
    for fname, client, sid, msgs in runs:
        out = [f"# {fname[:-3]}\n"]
        for m in msgs:
            ask(a.url, client, sid, m, out)
        if fname.startswith("run3"):
            # also try to reuse the session for the other client (must be 403)
            ask(a.url, a.other, sid, "Show me last week's cost per conversion.", out)
        Path("transcripts", fname).write_text("".join(out))
        print(f"\nsaved transcripts/{fname}")


if __name__ == "__main__":
    main()
