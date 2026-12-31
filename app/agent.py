"""Agent loop: plain tool-calling over an OpenAI-compatible API (no framework).

One turn = repeated LLM calls; each tool call goes through tools.dispatch
(permission-checked). The turn ends when submit_answer passes the verifier
(or the revision limit is hit, in which case unverified figures are flagged).
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Callable

from . import analytics as A
from .llm import BudgetExceeded
from .permissions import ClientScope
from .prompts import SYSTEM
from .render import render_answer, render_plain
from .tools import dispatch, tool_specs
from .verify import Verifier


def _evidence_ids(v: Any) -> list[str]:
    out: list[str] = []
    if isinstance(v, dict):
        for k, x in v.items():
            if k == "evidence_id" and isinstance(x, str):
                out.append(x)
            else:
                out += _evidence_ids(x)
    elif isinstance(v, list):
        for x in v:
            out += _evidence_ids(x)
    return list(dict.fromkeys(out))


_FIELD_TAG = re.compile(r'<parameter name="(\w+)">|<(\w+)>')
_JUNK_TAG = re.compile(r'\s*</(?:\w+)>\s*$|\s*</?(?:parameter|invoke|submit_answer|function_calls)[^>]*>\s*$')


def repair_args(args: dict) -> tuple[dict, bool]:
    """Some models occasionally emit a tool call with the remaining arguments written as markup inside one
    text field, either '...</summary> <parameter name="findings">[...]' or '...</summary> <findings>[...]</findings>'.
    Split them back into real arguments."""
    fixed = False
    for key in list(args):
        val = args[key]
        if not isinstance(val, str):
            continue
        cut = [i for i in (val.find('<parameter name="'), val.find(f"</{key}>")) if i >= 0]
        if not cut:
            continue
        head, rest = val[:min(cut)], val[min(cut):]
        args[key] = head.strip()
        marks = list(_FIELD_TAG.finditer(rest))
        for n, m in enumerate(marks):
            name = m.group(1) or m.group(2)
            if name in ("parameter", "invoke", "submit_answer", "function_calls"):
                continue
            end = marks[n + 1].start() if n + 1 < len(marks) else len(rest)
            raw = rest[m.end():end].strip()
            for _ in range(3):
                raw = _JUNK_TAG.sub("", raw).strip()
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = raw
            if args.get(name) in (None, "", [], {}):
                args[name] = parsed
        fixed = True
    return args, fixed


_ASKS_CLIENT = re.compile(r"\b(tell|say|explain|message|communicate|report)\b[^.?!]*\bclient\b|"
                          r"\bclient\b[^.?!]*\b(tell|say|explain)\b", re.I)


def _msg_dict(m: Any) -> dict:
    tcs = []
    for tc in (getattr(m, "tool_calls", None) or []):
        tcs.append({"id": tc.id, "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments or "{}"}})
    d: dict = {"role": "assistant", "content": getattr(m, "content", None) or ""}
    if tcs:
        d["tool_calls"] = tcs
    return d


class Agent:
    def __init__(self, settings, store, llm, audit):
        self.s, self.store, self.llm, self.audit = settings, store, llm, audit

    def system_prompt(self, client_id: str) -> str:
        meta = self.store.scoped(client_id).meta()
        end = meta.get("data_end") or ""
        p = A.standard_periods(str(end)) if end else {"last_week": ["?", "?"], "week_before": ["?", "?"]}
        return SYSTEM.format(client_name=meta.get("client_name") or client_id, client_id=client_id,
                             currency=meta.get("currency") or "account currency",
                             data_start=meta.get("data_start", "?"), data_end=end or "?",
                             last_week=" to ".join(p["last_week"]), week_before=" to ".join(p["week_before"]))

    def llm_messages(self, session) -> list[dict]:
        """Full current turn; older tool outputs shortened (still retrievable via get_evidence)."""
        msgs = [{"role": "system", "content": self.system_prompt(session.client_id)}]
        cur_start = session.turn_start_index
        for i, m in enumerate(session.messages):
            if i < cur_start and m["role"] == "tool" and len(m.get("content", "")) > 1500:
                m = dict(m, content=m["content"][:1500] + ' ..."[truncated; full result kept - use get_evidence]"')
            msgs.append(m)
        return msgs

    async def run_turn(self, session, user_text: str, emit: Callable[[dict], None]) -> str:
        loop = asyncio.get_running_loop()
        tsemit = lambda e: loop.call_soon_threadsafe(emit, e)  # noqa: E731
        session.turn += 1
        session.turn_start_index = len(session.messages)
        session.messages.append({"role": "user", "content": user_text})
        attempts: list[dict] = []
        verifier = Verifier(session.ledger)
        specs = tool_specs()
        scope = ClientScope(session.client_id)
        for step in range(self.s.agent_max_steps):
            while not session.inbox.empty():
                extra = session.inbox.get_nowait()
                session.messages.append({"role": "user", "content":
                                         f"[New message from the account manager while you were working - it takes "
                                         f"priority; adjust your plan]: {extra}"})
                emit({"type": "status", "message": "Picked up your new message; redirecting"})
            if step == self.s.agent_max_steps - 2:
                session.messages.append({"role": "user", "content": "[system] Step budget almost used. Call "
                                         "submit_answer now with what the evidence supports; label anything "
                                         "unresolved cannot_be_determined."})
            emit({"type": "status", "message": "Thinking…" if step == 0 else "Reviewing results…"})
            try:
                resp = await self.llm.chat(self.llm_messages(session), specs,
                                           on_wait=lambda m: emit({"type": "status", "message": m}))
            except BudgetExceeded as e:
                emit({"type": "error", "message": str(e)})
                return self._finish(session, f"Stopped: {e}", emit)
            except Exception as e:  # noqa: BLE001
                emit({"type": "error", "message": f"LLM call failed: {e.__class__.__name__}: {str(e)[:300]}"})
                return self._finish(session, "Stopped: the LLM call failed (see error above). Evidence gathered so "
                                             f"far is kept: {list(session.ledger.entries)[-10:]}", emit)
            msg = resp.choices[0].message
            md = _msg_dict(msg)
            session.messages.append(md)
            if md["content"].strip():
                emit({"type": "thinking", "text": md["content"].strip()[:800]})
            calls = md.get("tool_calls") or []
            if not calls and not md["content"].strip():
                cut = getattr(resp.choices[0], "finish_reason", "") == "length"
                emit({"type": "status", "message": "Empty reply from the model" + (" (length limit)" if cut else "")
                      + "; asking for the answer again"})
                session.messages.append({"role": "user", "content": "[system] Your last reply was empty"
                                         + (" because it hit the length limit" if cut else "") +
                                         ". Call submit_answer now with a short answer."})
                continue
            if not calls:
                rep = verifier.verify_text(md["content"])
                if rep.ok or len(attempts) >= self.s.agent_max_revisions:
                    s = rep.summary()
                    emit({"type": "verification", **s})
                    return self._finish(session, render_plain(md["content"], s), emit)
                attempts.append(rep.summary())
                emit({"type": "verification", **rep.summary()})
                session.messages.append({"role": "user", "content": "[verifier] Unverified figures: " +
                                         json.dumps(rep.errors[:10]) + ". Use submit_answer and only tool figures."})
                continue
            final: str | None = None
            for tc in calls:
                name = tc["function"]["name"]
                try:
                    args = json.loads(tc["function"]["arguments"] or "{}")
                except json.JSONDecodeError:
                    emit({"type": "status", "message": f"The {name} call was cut off; asking the model to resend it shorter"})
                    session.messages.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps({
                        "error": "arguments were not valid JSON, probably cut off by the length limit. Resend this "
                                 "call with shorter text (fewer, shorter findings)."})})
                    continue
                if isinstance(args, dict):
                    args, repaired = repair_args(args)
                    if repaired:
                        emit({"type": "status", "message": f"Repaired a malformed {name} call from the model"})
                if name == "submit_answer":
                    rep = verifier.verify_answer(args)
                    if _ASKS_CLIENT.search(user_text) and not str(args.get("client_message") or "").strip():
                        rep.error(location="client_message", message="the user asked what to tell the client: fill "
                                  "client_message (2-3 sentences, supported causes only, 'we recommend')")
                    causes = [f for f in (args.get("findings") or []) if isinstance(f, dict) and f.get("label")]
                    if causes and not (args.get("gaps_and_assumptions") or []):
                        rep.error(location="gaps_and_assumptions", message="list the gaps and assumptions (e.g. "
                                  "overlapping changes, Ads vs GA4, short windows) behind the cause labels")
                    s = rep.summary()
                    attempts.append(s)
                    emit({"type": "verification", **s})
                    if rep.ok or len(attempts) > self.s.agent_max_revisions:
                        final = render_answer(args, session.ledger, attempts, session.id)
                        content = {"accepted": True, "verified": rep.ok}
                    else:
                        content = {"accepted": False, "issues": rep.errors[:15],
                                   "instruction": "Fix these issues and call submit_answer again. Use only figures "
                                                  "from tool output; compute new ones with run_sql_query."}
                    session.messages.append({"role": "tool", "tool_call_id": tc["id"],
                                             "content": json.dumps(content, default=str)})
                    continue
                emit({"type": "tool_call", "tool": name, "args": args})
                r = await asyncio.to_thread(dispatch, name, args, scope=scope, store=self.store,
                                            ledger=session.ledger, settings=self.s, session_id=session.id,
                                            turn=session.turn, audit=self.audit, emit=tsemit, state=session.state)
                ids = _evidence_ids(r.get("result")) or ([r["evidence_id"]] if r.get("evidence_id") else [])
                if r.get("refused"):
                    emit({"type": "tool_result", "tool": name, "refused": True,
                          "summary": json.loads(r["content"]).get("message"), "evidence_ids": ids})
                elif not r["ok"]:
                    emit({"type": "tool_result", "tool": name, "error": True,
                          "summary": json.loads(r["content"]).get("error"), "evidence_ids": ids})
                else:
                    emit({"type": "tool_result", "tool": name, "evidence_ids": ids,
                          "summary": f"recorded {', '.join(ids) or 'result'}"})
                content = r["content"]
                if len(content) > 60000:
                    content = content[:60000] + ' ..."[truncated]"'
                session.messages.append({"role": "tool", "tool_call_id": tc["id"], "content": content})
            await asyncio.to_thread(session.save)
            if final is not None:
                return self._finish(session, final, emit)
        return self._finish(session, "I ran out of steps before finishing. No conclusion is stated; evidence gathered: "
                                     f"{list(session.ledger.entries)[-12:]}. Ask me to continue.", emit)

    def _finish(self, session, markdown: str, emit) -> str:
        session.messages.append({"role": "assistant", "content": "[Answer delivered to the user]\n" + markdown[:6000]})
        session.answers.append({"turn": session.turn, "markdown": markdown})
        for i in range(0, len(markdown), 400):
            emit({"type": "answer_delta", "text": markdown[i:i + 400]})
        emit({"type": "answer", "markdown": markdown})
        session.save()
        return markdown
