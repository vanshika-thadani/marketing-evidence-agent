"""Evidence ledger. Every tool result gets an ID (E1, E2, ...) and is kept in
full with its tool name, parameters, source row / change-event IDs and, for
code runs, the code. Answers cite these IDs; the verifier checks every figure
against them; the renderer prints them as the source list.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

NUM_IN_TEXT = re.compile(r"(?<![A-Za-z_\-])[-−]?\d[\d,]*(?:\.\d+)?")
DATE_LIKE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ][\d:.]+(?:Z|[+-]\d{2}:?\d{2})?)?")
SKIP_KEYS = {"_row_ids", "row_ids", "source_rows", "query", "params", "date", "timestamp_utc",
             "account_local_date", "period", "period_utc", "current_period", "baseline_period", "windows",
             "window_utc", "periods", "standard_periods", "evidence_id", "tracking_related_event_ids",
             "stderr", "returncode", "data_start", "data_end"}


def _skip_key(k: str) -> bool:
    return k in SKIP_KEYS or k.endswith("_id") or k.endswith("_ids")


@dataclass
class Evidence:
    id: str
    tool: str
    params: dict
    source_type: str              # client_data | code | public_web | meta
    result: Any
    source_rows: dict = field(default_factory=dict)   # dataset -> [row ids]
    change_event_ids: list = field(default_factory=list)
    code: str | None = None
    description: str = ""
    created_at: str = ""
    turn: int = 0

    def numbers(self) -> list[float]:
        out: list[float] = []
        if self.tool == "run_sql_query" and isinstance(self.result, dict):
            skip = set(self.result.get("not_evidence_columns") or [])
            for row in self.result.get("rows") or []:
                _collect_numbers({k: v for k, v in row.items()
                                  if k not in skip and not isinstance(v, str)}, out)  # text is not evidence
            return out
        _collect_numbers(self.result, out)
        return out


def _collect_numbers(v: Any, out: list[float]) -> None:
    if isinstance(v, bool):
        return
    if isinstance(v, (int, float)):
        out.append(float(v))
    elif isinstance(v, str):
        for m in NUM_IN_TEXT.findall(DATE_LIKE.sub(" ", v)):
            try:
                out.append(float(m.replace(",", "").replace("−", "-")))
            except ValueError:
                pass
    elif isinstance(v, dict):
        for k, x in v.items():
            if _skip_key(str(k)):
                continue
            _collect_numbers(x, out)
    elif isinstance(v, (list, tuple)):
        for x in v:
            _collect_numbers(x, out)


class Ledger:
    def __init__(self) -> None:
        self.entries: dict[str, Evidence] = {}
        self.counter = 0

    def add(self, tool: str, params: dict, result: Any, source_type: str = "client_data",
            source_rows: dict | None = None, change_event_ids: list | None = None,
            code: str | None = None, description: str = "", turn: int = 0) -> Evidence:
        self.counter += 1
        ev = Evidence(id=f"E{self.counter}", tool=tool, params=params, source_type=source_type,
                      result=result, source_rows=source_rows or {}, change_event_ids=change_event_ids or [],
                      code=code, description=description,
                      created_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), turn=turn)
        self.entries[ev.id] = ev
        return ev

    def get(self, eid: str) -> Evidence | None:
        return self.entries.get(eid.strip().upper())

    def to_dict(self) -> dict:
        return {"counter": self.counter, "entries": [asdict(e) for e in self.entries.values()]}

    @classmethod
    def from_dict(cls, d: dict) -> "Ledger":
        led = cls()
        led.counter = d.get("counter", 0)
        for e in d.get("entries", []):
            led.entries[e["id"]] = Evidence(**e)
        return led

    def dump_files(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        for e in self.entries.values():
            p = folder / f"{e.id}.json"
            if not p.exists():
                p.write_text(json.dumps(asdict(e), indent=2, default=str))
