"""Tool registry and dispatcher.

`dispatch()` is the only way the agent can run a tool. It:
  * validates the arguments against the declared JSON schema (types/enums),
  * runs the client-scope permission check (permissions.check_tool_args),
  * builds the ScopedStore from the session's client ID,
  * writes an audit record (allowed or refused),
  * returns a compact JSON string for the model while the full result is kept
    in the evidence ledger.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..config import Settings
from ..data.store import DataStore, ScopedStore
from ..ledger import Ledger
from ..permissions import AuditLog, ClientScope, PermissionDenied, check_tool_args

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ToolError(Exception):
    """A recoverable error the model should see (bad arguments, no data...)."""


@dataclass
class ToolContext:
    scope: ClientScope
    store: DataStore
    data: ScopedStore
    ledger: Ledger
    settings: Settings
    session_id: str
    turn: int = 0
    emit: Callable[[dict], None] = lambda e: None
    state: dict = field(default_factory=dict)   # per-session scratch (e.g. verification history)

    def record(self, tool: str, params: dict, result: Any, **kw: Any) -> str:
        ev = self.ledger.add(tool, params, result, turn=self.turn, **kw)
        return ev.id


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    fn: Callable[..., Any]

    def spec(self) -> dict:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description, "parameters": self.parameters}}


REGISTRY: dict[str, Tool] = {}


def tool(name: str, description: str, parameters: dict) -> Callable:
    def deco(fn: Callable) -> Callable:
        REGISTRY[name] = Tool(name, description, parameters, fn)
        return fn
    return deco


def check_date(s: Any, name: str) -> str:
    if not isinstance(s, str) or not DATE_RE.match(s):
        raise ToolError(f"{name} must be YYYY-MM-DD, got {s!r}")
    return s


def check_range(start: Any, end: Any, prefix: str = "") -> tuple[str, str]:
    s, e = check_date(start, f"{prefix}start_date"), check_date(end, f"{prefix}end_date")
    if s > e:
        raise ToolError(f"{prefix}start_date {s} is after end_date {e}")
    return s, e


def _validate(schema: dict, args: dict) -> dict:
    props = schema.get("properties", {})
    for req in schema.get("required", []):
        if req not in args:
            raise ToolError(f"missing required argument: {req}")
    clean = {}
    for k, v in args.items():
        if k not in props:
            # Unknown args are passed through so identifier args still get
            # permission-checked, but they are not given to the tool.
            continue
        p = props[k]
        if "enum" in p and v not in p["enum"] and v is not None:
            raise ToolError(f"{k} must be one of {p['enum']}, got {v!r}")
        if p.get("type") == "array" and v is not None and not isinstance(v, list):
            v = [v]
        if p.get("type") == "integer" and v is not None:
            try:
                v = int(v)
            except (TypeError, ValueError):
                raise ToolError(f"{k} must be an integer")
        if p.get("type") == "array" and isinstance(v, list) and "enum" in p.get("items", {}):
            bad = [x for x in v if x not in p["items"]["enum"]]
            if bad:
                raise ToolError(f"{k} items must be in {p['items']['enum']}, got {bad}")
        clean[k] = v
    return clean


def strip_private(v: Any, max_list: int = 60) -> Any:
    """Remove internal keys (prefixed '_') and cap list length for the model."""
    if isinstance(v, dict):
        return {k: strip_private(x, max_list) for k, x in v.items() if not str(k).startswith("_")}
    if isinstance(v, list):
        out = [strip_private(x, max_list) for x in v[:max_list]]
        if len(v) > max_list:
            out.append(f"... {len(v) - max_list} more (full list kept in the evidence ledger)")
        return out
    return v


def dispatch(name: str, args: dict, *, scope: ClientScope, store: DataStore, ledger: Ledger,
             settings: Settings, session_id: str, turn: int, audit: AuditLog,
             emit: Callable[[dict], None] = lambda e: None, state: dict | None = None) -> dict:
    """Run a tool. Returns {"ok": bool, "content": str (for the model), "refused": bool, ...}."""
    t0 = time.time()
    t = REGISTRY.get(name)
    if t is None:
        return {"ok": False, "refused": False, "content": json.dumps({"error": f"unknown tool {name}"})}
    if not isinstance(args, dict):
        args = {}
    try:
        check_tool_args(scope, store, name, args)            # <- permission check, in code
    except PermissionDenied as e:
        audit.write(session_id=session_id, client_id=scope.client_id, tool=name, args=args,
                    decision="refused", reason=str(e))
        ev = ledger.add(name, args, {"refused": True, "reason": str(e)}, source_type="meta",
                        description="permission check refused this call", turn=turn)
        return {"ok": False, "refused": True, "evidence_id": ev.id,
                "content": json.dumps({"error": "PERMISSION_DENIED", "message": str(e),
                                       "evidence_id": ev.id,
                                       "instruction": "Do not retry. Tell the user this session can only "
                                                      "access its own client's data."})}
    ctx = ToolContext(scope=scope, store=store, data=store.scoped(scope.client_id), ledger=ledger,
                      settings=settings, session_id=session_id, turn=turn, emit=emit,
                      state=state if state is not None else {})
    try:
        clean = _validate(t.parameters, args)
        result = t.fn(ctx, **clean)
        audit.write(session_id=session_id, client_id=scope.client_id, tool=name, args=args,
                    decision="allowed", ms=int((time.time() - t0) * 1000))
        payload = strip_private(result)
        return {"ok": True, "refused": False, "result": result,
                "content": json.dumps(payload, default=str, separators=(",", ":"))}
    except PermissionDenied as e:  # raised inside a tool (e.g. web search guard)
        audit.write(session_id=session_id, client_id=scope.client_id, tool=name, args=args,
                    decision="refused", reason=str(e))
        return {"ok": False, "refused": True,
                "content": json.dumps({"error": "PERMISSION_DENIED", "message": str(e)})}
    except ToolError as e:
        audit.write(session_id=session_id, client_id=scope.client_id, tool=name, args=args,
                    decision="error", reason=str(e))
        return {"ok": False, "refused": False, "content": json.dumps({"error": str(e)})}
