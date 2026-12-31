import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "fixtures_synthetic"
sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.data.store import DataStore  # noqa: E402
from app.ledger import Ledger  # noqa: E402
from app.permissions import AuditLog, ClientScope  # noqa: E402
from app.tools import dispatch  # noqa: E402

if not (FIX / "acme" / "meta.json").exists():
    subprocess.run([sys.executable, str(ROOT / "scripts" / "make_synthetic_fixtures.py"), str(FIX)], check=True)


@pytest.fixture
def settings(tmp_path):
    return Settings(fixtures_dir=FIX, sessions_dir=tmp_path / "sessions", reports_dir=tmp_path / "reports",
                    state_dir=tmp_path / "state", web_search_provider="none", sandbox_mode="auto")


@pytest.fixture
def store(settings):
    return DataStore(settings.fixtures_dir)


@pytest.fixture
def call(settings, store, tmp_path):
    ledger = Ledger()
    audit = AuditLog(tmp_path / "audit.jsonl")

    def _call(client, tool, args):
        return dispatch(tool, args, scope=ClientScope(client), store=store, ledger=ledger, settings=settings,
                        session_id="t", turn=1, audit=audit)
    _call.ledger = ledger
    return _call


class ScriptedLLM:
    """Stands in for the LLM: each item is a list of (tool_name, args) or a string reply.
    Args may be callables taking the ledger (to reference evidence IDs created earlier)."""
    def __init__(self, script):
        self.script, self.ledger, self.calls = list(script), None, 0

    def usage(self):
        return {"total_usd": 0}

    async def chat(self, messages, tools, model=None, on_wait=None):
        self.calls += 1
        step = self.script.pop(0)
        if isinstance(step, str):
            msg = NS(content=step, tool_calls=None)
        else:
            tcs = []
            for i, (name, args) in enumerate(step):
                a = args(self.ledger) if callable(args) else args
                tcs.append(NS(id=f"c{self.calls}_{i}", function=NS(name=name, arguments=json.dumps(a))))
            msg = NS(content="", tool_calls=tcs)
        return NS(choices=[NS(message=msg)], usage=NS(prompt_tokens=0, completion_tokens=0))
