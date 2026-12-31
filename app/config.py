"""All configuration comes from environment variables (optionally a .env file).

Nothing about the data (client IDs, dates, campaign names) is hardcoded here or
anywhere else: the data directory is FIXTURES_DIR and clients are discovered
from its sub-directories at request time.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv(path: str = ".env") -> None:
    p = Path(os.getenv("DOTENV_PATH", path))
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def _i(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


@dataclass
class Settings:
    fixtures_dir: Path = Path("./fixtures")
    sessions_dir: Path = Path("./sessions")
    reports_dir: Path = Path("./reports")
    state_dir: Path = Path("./.state")

    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = "claude-sonnet-5-5"
    llm_rpm: int = 9                 # provider limit is 10/min; keep one in reserve
    llm_budget_usd: float = 18.0     # hard stop below the 20 USD key budget
    llm_max_tokens: int = 4096
    price_in_per_m: float = 3.0      # fallback cost estimate if the proxy sends no cost header
    price_out_per_m: float = 15.0

    agent_max_steps: int = 10        # LLM calls per user turn
    agent_max_revisions: int = 2     # verifier-driven rewrites per answer

    sandbox_mode: str = "auto"  # auto | namespace | subprocess | docker
    sandbox_timeout_s: int = 20
    sandbox_docker_image: str = "python:3.12-slim"

    web_search_provider: str = "duckduckgo"  # duckduckgo | tavily | none
    tavily_api_key: str = ""

    host: str = "0.0.0.0"
    port: int = 8080
    extra: dict = field(default_factory=dict)


def load_settings() -> Settings:
    _load_dotenv()
    return Settings(
        fixtures_dir=Path(os.getenv("FIXTURES_DIR", "./fixtures")),
        sessions_dir=Path(os.getenv("SESSIONS_DIR", "./sessions")),
        reports_dir=Path(os.getenv("REPORTS_DIR", "./reports")),
        state_dir=Path(os.getenv("STATE_DIR", "./.state")),
        llm_base_url=os.getenv("LLM_BASE_URL", ""),
        llm_api_key=os.getenv("LLM_API_KEY", ""),
        llm_model=os.getenv("LLM_MODEL", "claude-sonnet-5-5"),
        llm_rpm=_i("LLM_RPM", 9),
        llm_budget_usd=_f("LLM_BUDGET_USD", 18.0),
        llm_max_tokens=_i("LLM_MAX_TOKENS", 4096),
        price_in_per_m=_f("LLM_PRICE_IN_PER_M", 3.0),
        price_out_per_m=_f("LLM_PRICE_OUT_PER_M", 15.0),
        agent_max_steps=_i("AGENT_MAX_STEPS", 10),
        agent_max_revisions=_i("AGENT_MAX_REVISIONS", 2),
        sandbox_mode=os.getenv("SANDBOX_MODE", "auto"),
        sandbox_timeout_s=_i("SANDBOX_TIMEOUT_S", 20),
        sandbox_docker_image=os.getenv("SANDBOX_DOCKER_IMAGE", "python:3.12-slim"),
        web_search_provider=os.getenv("WEB_SEARCH_PROVIDER", "duckduckgo"),
        tavily_api_key=os.getenv("TAVILY_API_KEY", ""),
        host=os.getenv("HOST", "0.0.0.0"),
        port=_i("PORT", 8080),
    )
