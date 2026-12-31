"""Public web search for context (platform outages, holidays, competitor
promotions). Results are recorded as `public_web` evidence: the verifier
refuses them as support for client findings, and the renderer prints them in
their own section.

Restriction enforced in code: queries may not contain the client's name, its
Ads customer ID / GA4 property ID, or figures (decimals, currency, %), so
client data never leaves the system through a search query.
"""
from __future__ import annotations

import html
import re
import urllib.parse

import httpx

from ..data.store import digits
from .base import ToolContext, ToolError, tool
from ..permissions import PermissionDenied

FIGURE_RE = re.compile(r"[$€£₹¥]\s?\d|\d+\.\d+|\d\s?%")


def _guard(ctx: ToolContext, query: str) -> None:
    meta = ctx.data.meta()
    ids = ctx.data.identifiers()
    q = query.lower()
    name = str(meta.get("client_name") or "").strip().lower()
    for word in {ctx.scope.client_id.lower(), name} | ids["client"]:
        if word and len(word) >= 3 and re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", q):
            raise PermissionDenied("Refused: web search queries must not contain the client's name or ID. "
                                   "Search for the platform, industry or event instead.")
    qd = [digits(m) for m in re.findall(r"\d[\d\-\s/]{5,}\d", query)]
    if any(i and i in qd for i in ids["customer"] | ids["property"]):
        raise PermissionDenied("Refused: web search queries must not contain account or property IDs.")
    if FIGURE_RE.search(query):
        raise PermissionDenied("Refused: web search queries must not contain client figures "
                               "(amounts, decimals, percentages).")


def _ddg(query: str, n: int) -> list[dict]:
    r = httpx.post("https://html.duckduckgo.com/html/", data={"q": query},
                   headers={"User-Agent": "Mozilla/5.0 (ads-investigator research bot)"}, timeout=12)
    r.raise_for_status()
    out = []
    blocks = re.split(r'<div class="result results_links', r.text)[1:]
    for b in blocks:
        a = re.search(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', b, re.S)
        if not a:
            continue
        href = html.unescape(a.group(1))
        if "uddg=" in href:
            href = urllib.parse.unquote(urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
                                        .get("uddg", [href])[0])
        sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', b, re.S)
        clean = lambda s: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s))).strip()  # noqa: E731
        out.append({"title": clean(a.group(2)), "url": href, "snippet": clean(sn.group(1)) if sn else ""})
        if len(out) >= n:
            break
    return out


def _tavily(key: str, query: str, n: int) -> list[dict]:
    r = httpx.post("https://api.tavily.com/search", json={"api_key": key, "query": query, "max_results": n},
                   timeout=20)
    r.raise_for_status()
    return [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": (x.get("content") or "")[:400]}
            for x in r.json().get("results", [])[:n]]


@tool("web_search",
      "Search the public web for context such as Google Ads outages, holidays or competitor promotions. "
      "Results are PUBLIC context, not client data: report them only under public_context. Queries must not "
      "contain the client's name, IDs or figures (enforced).",
      {"type": "object", "properties": {"query": {"type": "string"},
                                        "max_results": {"type": "integer", "description": "1-8, default 5"}},
       "required": ["query"]})
def web_search(ctx: ToolContext, query: str, max_results: int = 5) -> dict:
    _guard(ctx, query)
    n = max(1, min(int(max_results or 5), 8))
    provider = ctx.settings.web_search_provider
    try:
        if provider == "none":
            raise ToolError("web search is disabled (WEB_SEARCH_PROVIDER=none)")
        if provider == "tavily":
            if not ctx.settings.tavily_api_key:
                raise ToolError("WEB_SEARCH_PROVIDER=tavily but TAVILY_API_KEY is not set")
            results = _tavily(ctx.settings.tavily_api_key, query, n)
        else:
            results = _ddg(query, n)
    except httpx.HTTPError as e:
        raise ToolError(f"web search failed: {e.__class__.__name__}; continue without public context")
    res = {"query": query, "provider": provider, "results": results,
           "notice": "PUBLIC WEB CONTENT - not client data. Unverified third-party sources."}
    eid = ctx.record("web_search", {"query": query, "provider": provider}, res, source_type="public_web",
                     description=f"web search: {query}")
    res["evidence_id"] = eid
    return res
