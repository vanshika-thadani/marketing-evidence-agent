"""Durable sessions: one per (session_id, client_id), persisted to SESSIONS_DIR.
A session's client is fixed at creation; reuse with another client is refused."""
from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path

from .ledger import Ledger
from .permissions import PermissionDenied

SID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


class Session:
    def __init__(self, sid: str, client_id: str, root: Path):
        self.id, self.client_id, self.root = sid, client_id, root
        self.created_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.messages: list[dict] = []
        self.ledger = Ledger()
        self.answers: list[dict] = []
        self.state: dict = {}
        self.turn = 0
        self.turn_start_index = 0
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.subscribers: set[asyncio.Queue] = set()
        self.running = False
        self.lock = asyncio.Lock()
        self.events: list[dict] = []

    @property
    def path(self) -> Path:
        return self.root / f"{self.id}.json"

    def save(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        data = {"id": self.id, "client_id": self.client_id, "created_at": self.created_at, "turn": self.turn,
                "messages": self.messages, "ledger": self.ledger.to_dict(), "answers": self.answers}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, default=str))
        tmp.replace(self.path)
        self.ledger.dump_files(self.root / self.id / "evidence")

    @classmethod
    def load(cls, path: Path) -> "Session":
        d = json.loads(path.read_text())
        s = cls(d["id"], d["client_id"], path.parent)
        s.created_at, s.turn = d.get("created_at", s.created_at), d.get("turn", 0)
        s.messages, s.answers = d.get("messages", []), d.get("answers", [])
        s.ledger = Ledger.from_dict(d.get("ledger", {}))
        s.turn_start_index = len(s.messages)
        return s


class SessionManager:
    def __init__(self, settings, agent, audit):
        self.root = Path(settings.sessions_dir)
        self.agent, self.audit = agent, audit
        self.sessions: dict[str, Session] = {}

    def get_or_create(self, sid: str, client_id: str) -> Session:
        if not SID_RE.match(sid or ""):
            raise ValueError("session_id must be 1-64 chars of letters, digits, '-' or '_'")
        s = self.sessions.get(sid)
        if s is None and (self.root / f"{sid}.json").exists():
            s = Session.load(self.root / f"{sid}.json")
            self.sessions[sid] = s
        if s is not None and s.client_id != client_id:
            self.audit.write(session_id=sid, client_id=client_id, tool="(session)", decision="refused",
                             reason=f"session belongs to {s.client_id}")
            raise PermissionDenied(f"Refused: session {sid} belongs to a different client. A session is tied to "
                                   "one client and cannot be reused for another. Start a new session_id.")
        if s is None:
            s = Session(sid, client_id, self.root)
            self.sessions[sid] = s
            s.save()
        return s

    def _broadcast(self, s: Session, ev: dict) -> None:
        s.events.append(ev)
        for q in list(s.subscribers):
            q.put_nowait(ev)

    async def submit(self, s: Session, message: str):
        q: asyncio.Queue = asyncio.Queue()
        s.subscribers.add(q)
        async with s.lock:
            if s.running:
                await s.inbox.put(message)
                self._broadcast(s, {"type": "redirect", "message": message})
            else:
                s.running = True
                s.events = []
                self._broadcast(s, {"type": "session", "session_id": s.id, "client_id": s.client_id})
                asyncio.create_task(self._run(s, message))
        try:
            while True:
                ev = await q.get()
                yield ev
                if ev["type"] == "done":
                    break
        finally:
            s.subscribers.discard(q)

    async def _run(self, s: Session, message: str) -> None:
        emit = lambda e: self._broadcast(s, e)  # noqa: E731
        msg = message
        try:
            while True:
                user = msg
                await self.agent.run_turn(s, msg, emit)
                self._transcript(s, user)
                async with s.lock:
                    if s.inbox.empty():
                        s.running = False
                        break
                    parts = []
                    while not s.inbox.empty():
                        parts.append(s.inbox.get_nowait())
                    msg = "\n".join(parts)
        except Exception as e:  # noqa: BLE001
            emit({"type": "error", "message": f"{e.__class__.__name__}: {e}"})
            s.running = False
        finally:
            s.save()
            emit({"type": "done"})

    def _transcript(self, s: Session, user: str) -> None:
        p = self.root / s.id / "transcript.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"\n## Turn {s.turn} — {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}",
                 f"**Client:** `{s.client_id}`  **Session:** `{s.id}`\n", f"**Account manager:** {user}\n",
                 "**Agent progress (streamed):**"]
        for e in s.events:
            t = e["type"]
            if t == "tool_call":
                lines.append(f"- → `{e['tool']}` {json.dumps(e['args'], default=str)[:400]}")
            elif t == "tool_result":
                tag = "REFUSED" if e.get("refused") else ("error" if e.get("error") else "ok")
                lines.append(f"  - {tag}: {e.get('summary')}")
            elif t == "verification":
                lines.append(f"- verifier: ok={e['ok']} checked={e['figures_checked']} errors={e['errors']}"
                             + "".join(f"\n  - {i['severity']}: {i.get('location')}: {i['message']}"
                                       for i in e['issues'][:6]))
            elif t in ("status", "redirect", "error"):
                lines.append(f"- {t}: {e.get('message')}")
            elif t == "thinking":
                lines.append(f"- note: {e['text'][:300]}")
        ans = s.answers[-1]["markdown"] if s.answers else ""
        lines += ["\n**Agent answer:**\n", ans, "\n---"]
        with p.open("a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
