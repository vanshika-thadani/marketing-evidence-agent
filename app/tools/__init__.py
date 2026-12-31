from . import data_tools, report, sql_tool, web  # noqa: F401  (registers tools)
from .base import REGISTRY, dispatch  # noqa: F401
from .report import FINDING

SUBMIT_ANSWER = {"type": "function", "function": {
    "name": "submit_answer",
    "description": (
        "Deliver your answer to the account manager. Required to finish every turn. The answer is verified "
        "by code against tool output before it is shown: every figure must appear in the evidence you cite. "
        "Contribution tables and the source list are added automatically from contribution_evidence_ids and "
        "the evidence you cite, so do not retype tables."),
    "parameters": {"type": "object", "properties": {
        "summary": {"type": "string", "description": "2-4 sentences answering the question directly"},
        "comparison": {"type": "object", "properties": {
            "current_period": {"type": "string"}, "baseline_period": {"type": "string"},
            "scope_filters": {"type": "string", "description": "e.g. 'Search campaigns, all devices; GA4 "
                                                               "google / cpc vs non-paid'"}}},
        "findings": {"type": "array", "items": FINDING,
                     "description": "kind=cause needs label supported | ruled_out | cannot_be_determined; "
                                    "kind=observation for facts. evidence_summary explains the label."},
        "contribution_evidence_ids": {"type": "array", "items": {"type": "string"},
                                      "description": "decompose_change evidence IDs to render as tables"},
        "gaps_and_assumptions": {"type": "array", "items": {"type": "string"}},
        "client_message": {"type": "string", "description": "what the account manager can tell the client"},
        "recommended_next_steps": {"type": "array", "items": {"type": "string"}},
        "public_context": {"type": "array", "items": {"type": "object", "properties": {
            "note": {"type": "string"}, "evidence_ids": {"type": "array", "items": {"type": "string"}}}},
            "description": "web_search findings only, kept separate from client data"}},
        "required": ["summary", "findings"]}}}


def tool_specs() -> list[dict]:
    return [t.spec() for t in REGISTRY.values()] + [SUBMIT_ANSWER]
