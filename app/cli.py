"""Terminal chat client for the /chat endpoint.

    python -m app.cli --client acme [--session s-1] [--url http://localhost:8080]

Type while the agent is working to redirect it (the message is sent to the same
session and picked up at the agent's next step)."""
from __future__ import annotations

import argparse
import threading
import uuid

import httpx


def stream(url: str, body: dict, show: bool = True) -> None:
    with httpx.stream("POST", f"{url}/chat", json=body, timeout=None) as r:
        if r.status_code != 200:
            print(f"\n[{r.status_code}] {r.read().decode()}")
            return
        for chunk in r.iter_text():
            if show:
                print(chunk, end="", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--client", required=True)
    ap.add_argument("--session", default=f"cli-{uuid.uuid4().hex[:8]}")
    ap.add_argument("--url", default="http://localhost:8080")
    a = ap.parse_args()
    print(f"Session {a.session} for client {a.client}. Ctrl-D to quit.")
    while True:
        try:
            msg = input("\nyou> ").strip()
        except EOFError:
            break
        if not msg:
            continue
        body = {"client_id": a.client, "session_id": a.session, "message": msg}
        t = threading.Thread(target=stream, args=(a.url, body), daemon=True)
        t.start()
        while t.is_alive():
            t.join(0.2)
        # (to redirect mid-task from another terminal, run a second CLI with the same --session)


if __name__ == "__main__":
    main()
