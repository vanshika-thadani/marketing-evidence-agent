"""Client scoping, enforced in code on every tool call.

Three layers (all in code, none in the prompt):
 1. The dispatcher builds the data view from the *session's* client ID. Tools
    never receive a client ID from the model, only a ScopedStore.
 2. Any identifier argument the model passes (client_id, customer_id,
    property_id, ...) must belong to the session's client, or the call is
    refused.
 3. Every string argument (including generated code and search queries) is
    scanned for identifiers of *other* known clients; a hit refuses the call.
Custom SQL adds a fourth, structural layer: each query runs on an in-memory database
built only from the session client's data (see tools/sql_tool.py).
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .data.store import DataStore, digits

IDENTIFIER_ARGS = {
    "client": ("client_id", "client", "client_name", "account"),
    "customer": ("customer_id", "ads_customer_id", "account_id", "google_ads_customer_id"),
    "property": ("property_id", "ga4_property_id", "ga4_property", "property"),
}


class PermissionDenied(Exception):
    def __init__(self, message: str, detail: dict | None = None):
        super().__init__(message)
        self.detail = detail or {}


@dataclass(frozen=True)
class ClientScope:
    client_id: str


def _iter_strings(v: Any) -> Iterable[str]:
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for k, x in v.items():
            yield str(k)
            yield from _iter_strings(x)
    elif isinstance(v, (list, tuple)):
        for x in v:
            yield from _iter_strings(x)


def _contains_word(text: str, word: str) -> bool:
    return re.search(r"(?<![A-Za-z0-9])" + re.escape(word) + r"(?![A-Za-z0-9])", text, re.I) is not None


def check_tool_args(scope: ClientScope, store: DataStore, tool: str, args: dict) -> None:
    """Raise PermissionDenied if the call reaches outside the session's client."""
    own = store.identifiers(scope.client_id)

    # Layer 2: explicit identifier arguments must be the session's own.
    for kind, names in IDENTIFIER_ARGS.items():
        for name in names:
            if name not in args or args[name] in (None, "", []):
                continue
            vals = args[name] if isinstance(args[name], list) else [args[name]]
            for val in vals:
                ok = (str(val).lower() in own["client"]) if kind == "client" else (
                    digits(val) != "" and digits(val) in own[kind])
                if not ok:
                    raise PermissionDenied(
                        f"Refused: {name}={val!r} does not belong to this session's client "
                        f"({scope.client_id}). Each session can only read its own client's data.",
                        {"tool": tool, "argument": name, "value": val},
                    )

    # Layer 3: no other client's identifiers anywhere in the arguments.
    strings = list(_iter_strings(args))
    if not strings:
        return
    blob = "\n".join(strings)
    blob_digits = [digits(m) for m in re.findall(r"\d[\d\-\s/]{5,}\d", blob)]
    for other in store.list_clients():
        if other == scope.client_id:
            continue
        o = store.identifiers(other)
        for name in o["client"]:
            if len(name) >= 3 and name not in own["client"] and _contains_word(blob, name):
                raise PermissionDenied(
                    f"Refused: the request references another client ({name!r}). "
                    f"This session is scoped to {scope.client_id}.",
                    {"tool": tool, "matched": name},
                )
        for kind in ("customer", "property"):
            for ident in o[kind]:
                if len(ident) >= 6 and ident in blob_digits:
                    if ident in own[kind]:
                        continue
                    raise PermissionDenied(
                        f"Refused: the request references another client's {kind} ID. "
                        f"This session is scoped to {scope.client_id}.",
                        {"tool": tool, "matched_kind": kind},
                    )


class AuditLog:
    """Append-only log of every tool call and permission decision."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, **rec: Any) -> None:
        rec["ts"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str) + "\n")
