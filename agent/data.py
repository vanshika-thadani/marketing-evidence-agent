"""The ONLY place that reads files. Swap this to use real Google APIs later."""
import json, os, re
from pathlib import Path

FILES = {
    "campaign": "ads_campaign_daily.json",
    "keyword": "ads_keyword_daily.json",
    "changes": "ads_change_history.json",
    "source_medium": "ga4_source_medium.json",
    "landing_page": "ga4_landing_page.json",
}


class PermissionDenied(Exception):
    pass


def data_dir() -> Path:
    return Path(os.getenv("FIXTURES_DIR", "./fixtures")).resolve()


def client_dir(client_id: str) -> Path:
    # Only simple names, so "../globex" cannot escape the folder.
    if not re.fullmatch(r"[A-Za-z0-9_-]+", client_id or ""):
        raise PermissionDenied("Invalid client_id")
    path = (data_dir() / client_id).resolve()
    if path.parent != data_dir() or not path.is_dir():
        raise PermissionDenied("Unknown client_id")
    return path


def _read(client_id: str, filename: str) -> dict:
    with open(client_dir(client_id) / filename, encoding="utf-8") as f:
        content = json.load(f)
    if content.get("client_id") != client_id:  # second safety check
        raise PermissionDenied("File belongs to a different client")
    return content


def load_meta(client_id: str) -> dict:
    return _read(client_id, "meta.json")


def load_rows(client_id: str, table: str) -> list:
    return _read(client_id, FILES[table])["rows"]
