"""The only module that touches the data directory.

Swap this class for a Google Ads / GA4 API client later; the tools only call
`ScopedStore.rows(dataset)` and `ScopedStore.meta()`.

Scoping: a ScopedStore is created by the tool dispatcher from the *session's*
client ID (never from model output) and can only read files inside
FIXTURES_DIR/<client_id>/.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

from .schema import DATASET_FILES, normalize_meta, normalize_row

CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$")


class UnknownClient(Exception):
    pass


def _read_json_rows(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # JSON Lines fallback
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("rows", "data", "records", "events", "changes", "items", "results"):
            if isinstance(data.get(key), list):
                return data[key]
        for v in data.values():
            if isinstance(v, list) and (not v or isinstance(v[0], dict)):
                return v
    return []


def digits(s: Any) -> str:
    return re.sub(r"\D", "", str(s or ""))


class DataStore:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self._cache: dict[tuple[str, str], tuple[float, Any]] = {}
        self._lock = threading.Lock()

    # ---- client discovery -------------------------------------------------
    def list_clients(self) -> list[str]:
        if not self.root.is_dir():
            return []
        out = []
        for p in sorted(self.root.iterdir()):
            if p.is_dir() and CLIENT_ID_RE.match(p.name) and any(
                (p / f).exists() for f in DATASET_FILES.values()
            ):
                out.append(p.name)
        return out

    def has_client(self, client_id: str) -> bool:
        return bool(CLIENT_ID_RE.match(client_id or "")) and client_id in self.list_clients()

    def _client_dir(self, client_id: str) -> Path:
        if not CLIENT_ID_RE.match(client_id or ""):
            raise UnknownClient(f"invalid client id {client_id!r}")
        d = (self.root / client_id).resolve()
        if d.parent != self.root or not d.is_dir():
            raise UnknownClient(f"unknown client {client_id!r}")
        return d

    def scoped(self, client_id: str) -> "ScopedStore":
        self._client_dir(client_id)
        return ScopedStore(self, client_id)

    # ---- loading ------------------------------------------------------------
    def _load(self, client_id: str, dataset: str) -> Any:
        d = self._client_dir(client_id)
        path = (d / DATASET_FILES[dataset]).resolve()
        if path.parent != d:
            raise UnknownClient("path escape")
        if not path.exists():
            return {} if dataset == "meta" else []
        mtime = path.stat().st_mtime
        key = (client_id, dataset)
        with self._lock:
            hit = self._cache.get(key)
            if hit and hit[0] == mtime:
                return hit[1]
        if dataset == "meta":
            raw = json.loads(path.read_text(encoding="utf-8"))
            val: Any = normalize_meta(raw if isinstance(raw, dict) else {})
        else:
            val = [normalize_row(dataset, r) for r in _read_json_rows(path) if isinstance(r, dict)]
        with self._lock:
            self._cache[key] = (mtime, val)
        return val

    def identifiers(self, client_id: str) -> dict[str, set[str]]:
        """Identifiers that belong to a client (for the permission guard)."""
        meta = self._load(client_id, "meta")
        ids = {"client": {client_id.lower()}, "customer": set(), "property": set()}
        if meta.get("client_id"):
            ids["client"].add(str(meta["client_id"]).lower())
        for k in ("ads_customer_id",):
            if meta.get(k):
                ids["customer"].add(digits(meta[k]))
        for k in ("ga4_property_id",):
            if meta.get(k):
                ids["property"].add(digits(meta[k]))
        ids["customer"].discard("")
        ids["property"].discard("")
        return ids


class ScopedStore:
    """Read-only view of ONE client's data."""

    def __init__(self, store: DataStore, client_id: str):
        self._store = store
        self.client_id = client_id

    def meta(self) -> dict:
        return dict(self._store._load(self.client_id, "meta"))

    def rows(self, dataset: str) -> list[dict]:
        if dataset not in DATASET_FILES or dataset == "meta":
            raise KeyError(dataset)
        return self._store._load(self.client_id, dataset)

    def identifiers(self) -> dict[str, set[str]]:
        return self._store.identifiers(self.client_id)

    def export_for_sandbox(self, dest: Path) -> list[str]:
        """Write this client's normalised data (and nothing else) to dest."""
        dest.mkdir(parents=True, exist_ok=True)
        names = []
        (dest / "meta.json").write_text(json.dumps(self.meta(), default=str))
        names.append("meta")
        for ds in DATASET_FILES:
            if ds == "meta":
                continue
            (dest / f"{ds}.json").write_text(json.dumps(self.rows(ds), default=str))
            names.append(ds)
        return names
