"""HTTP API. POST /chat streams the agent's progress and answer.

Formats: text/plain (default, human-readable), SSE (Accept: text/event-stream or
"stream_format": "sse"), or NDJSON ("stream_format": "ndjson")."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

from .agent import Agent
from .config import Settings, load_settings
from .data.store import DataStore
from .permissions import AuditLog, PermissionDenied
from .session import SessionManager


class ChatRequest(BaseModel):
    client_id: str
    session_id: str
    message: str
    stream_format: str | None = None


def text_line(ev: dict) -> str:
    t = ev["type"]
    if t == "session":
        return f"[session {ev['session_id']} | client {ev['client_id']}]\n"
    if t in ("status", "redirect"):
        return ("↪ New instruction queued: " if t == "redirect" else "… ") + ev["message"] + "\n"
    if t == "thinking":
        return f"… {ev['text'][:300]}\n"
    if t == "tool_call":
        return f"→ {ev['tool']}({json.dumps(ev['args'], default=str)[:220]})\n"
    if t == "tool_result":
        if ev.get("refused"):
            return f"  ✗ REFUSED: {ev['summary']}\n"
        return f"  {'✗' if ev.get('error') else '✓'} {ev['summary']}\n"
    if t == "verification":
        if ev["ok"]:
            return f"✓ Verifier: {ev['figures_matched']}/{ev['figures_checked']} figures match tool output\n"
        return (f"✗ Verifier caught {ev['errors']} issue(s): " +
                "; ".join(i["message"] for i in ev["issues"] if i["severity"] == "error")[:400] + "\n")
    if t == "answer_delta":
        return ev["text"]
    if t == "error":
        return f"ERROR: {ev['message']}\n"
    return ""


def create_app(settings: Settings | None = None, llm=None) -> FastAPI:
    settings = settings or load_settings()
    store = DataStore(settings.fixtures_dir)
    audit = AuditLog(Path(settings.state_dir) / "audit.jsonl")
    if llm is None:
        from .llm import LLMClient
        llm = LLMClient(settings)
    manager = SessionManager(settings, Agent(settings, store, llm, audit), audit)
    app = FastAPI(title="Ads investigation agent")
    app.state.manager, app.state.store, app.state.settings = manager, store, settings

    @app.post("/chat")
    async def chat(req: ChatRequest, request: Request):
        fmt = req.stream_format or ("sse" if "text/event-stream" in request.headers.get("accept", "") else "text")
        if not store.has_client(req.client_id):
            return JSONResponse({"error": "UNKNOWN_CLIENT", "message": f"No data for client {req.client_id!r}",
                                 "known_clients": store.list_clients()}, status_code=404)
        try:
            s = manager.get_or_create(req.session_id, req.client_id)
        except PermissionDenied as e:
            return JSONResponse({"error": "PERMISSION_DENIED", "message": str(e)}, status_code=403)
        except ValueError as e:
            return JSONResponse({"error": "BAD_REQUEST", "message": str(e)}, status_code=400)
        started = {"answer": False}

        async def gen():
            async for ev in manager.submit(s, req.message):
                if fmt == "sse":
                    yield f"event: {ev['type']}\ndata: {json.dumps(ev, default=str)}\n\n"
                elif fmt == "ndjson":
                    yield json.dumps(ev, default=str) + "\n"
                else:
                    if ev["type"] == "answer_delta" and not started["answer"]:
                        started["answer"] = True
                        yield "\n" + "─" * 60 + "\n"
                    yield text_line(ev)
        media = {"sse": "text/event-stream", "ndjson": "application/x-ndjson"}.get(fmt, "text/plain; charset=utf-8")
        return StreamingResponse(gen(), media_type=media, headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/clients")
    def clients():
        return {"clients": [{"client_id": c, "client_name": store.scoped(c).meta().get("client_name")}
                            for c in store.list_clients()]}

    @app.get("/sessions/{sid}")
    def session_view(sid: str, client_id: str):
        try:
            s = manager.get_or_create(sid, client_id)
        except PermissionDenied as e:
            return JSONResponse({"error": "PERMISSION_DENIED", "message": str(e)}, status_code=403)
        return {"session_id": s.id, "client_id": s.client_id, "turns": s.turn, "answers": s.answers,
                "evidence": list(s.ledger.entries)}

    @app.get("/health")
    def health():
        u = llm.usage() if hasattr(llm, "usage") else {}
        return {"ok": True, "fixtures_dir": str(settings.fixtures_dir), "clients": store.list_clients(),
                "model": settings.llm_model, "custom_queries": "read-only SQL, one client only",
                "llm_spend_usd": u.get("total_usd"), "budget_usd": settings.llm_budget_usd}

    @app.get("/")
    def index():
        return FileResponse(Path(__file__).parent / "static" / "index.html")

    return app


def main() -> None:
    import uvicorn
    s = load_settings()
    uvicorn.run(create_app(s), host=s.host, port=s.port)


if __name__ == "__main__":
    main()
