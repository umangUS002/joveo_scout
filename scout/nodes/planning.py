"""Search planning and the optional plan-review pause (human-in-the-loop #2)."""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt
from pydantic import ValidationError

from scout.config import ADZUNA_COUNTRIES, get_settings
from scout.llm import LLMCallError, structured_call
from scout.models import HiringRequest, SearchPlan
from scout.prompts import PLAN_SYSTEM
from scout.state import ScoutState

EDITABLE_PLAN_FIELDS = {
    "title_variants", "location", "country_code", "distance_km", "max_days_old",
    "target_postings", "title_must_match", "exclude_keywords", "broader_titles", "broader_location",
}


def _validate_plan(plan: SearchPlan) -> list[str]:
    problems = []
    if plan.country_code not in ADZUNA_COUNTRIES:
        problems.append(f"country_code must be one of {sorted(ADZUNA_COUNTRIES)}.")
    if not plan.title_variants:
        problems.append("title_variants must contain at least one title.")
    if not plan.title_must_match or not all(plan.title_must_match):
        problems.append("title_must_match needs at least one non-empty keyword group.")
    return problems


def _default_plan(req: HiringRequest) -> SearchPlan:
    """Deterministic plan if the model is unavailable: search the role as written."""
    words = [w for w in re.findall(r"[a-z0-9+#]+", req.role.lower()) if len(w) > 2]
    return SearchPlan(
        title_variants=[req.role],
        location=req.location,
        country_code=req.country_code or "us",
        max_days_old=30,
        target_postings=120,
        title_must_match=[[words[-1]]] if words else [[req.role.lower()]],
        exclude_keywords=[],
        broader_titles=[],
        broader_location="",
        rationale="Default plan (planning model unavailable): search the role title as given.",
    )


def plan_search(state: ScoutState) -> dict:
    req = state["request"]
    parts = [f"Request: {req.model_dump_json()}"]
    if state.get("assumptions"):
        parts.append("Assumptions already made: " + "; ".join(state["assumptions"]))
    if state.get("clarifications"):
        parts.append("User answers: " + "; ".join(f"{q.question} -> {q.answer}" for q in state["clarifications"]))
    if state.get("plan_feedback"):
        parts.append("Previous plan: " + state["plan"].model_dump_json())
        parts.append("User feedback on the plan (apply it): " + " | ".join(state["plan_feedback"]))
    messages = [SystemMessage(content=PLAN_SYSTEM), HumanMessage(content="\n\n".join(parts))]

    warnings = []
    try:
        plan, _, problems = structured_call(SearchPlan, messages, validate=_validate_plan)
        if problems:
            raise LLMCallError("; ".join(problems))
    except LLMCallError as exc:
        plan = _default_plan(req)
        warnings.append(f"Search plan fell back to defaults: {exc}")
    return {"plan": plan, "plan_status": "pending", "warnings": warnings}


def _apply_review(plan: SearchPlan, response: Any) -> tuple[str, SearchPlan, list[str]]:
    """Interpret the reviewer's response -> (status, plan, feedback notes)."""
    if response is None or response is True:
        return "approved", plan, []
    if isinstance(response, str):
        text = response.strip()
        if text.lower() in {"", "y", "yes", "ok", "approve", "approved", "go", "lgtm"}:
            return "approved", plan, []
        return "revise", plan, [text]
    if isinstance(response, dict):
        action = str(response.get("action", "approve")).lower()
        if action == "revise" and response.get("feedback"):
            return "revise", plan, [str(response["feedback"])]
        if action == "edit" and isinstance(response.get("plan"), dict):
            edits = {k: v for k, v in response["plan"].items() if k in EDITABLE_PLAN_FIELDS}
            changed = {k: v for k, v in edits.items() if getattr(plan, k) != v}
            try:
                new_plan = SearchPlan.model_validate({**plan.model_dump(), **changed})
            except ValidationError as exc:
                return "approved", plan, [f"Plan edit rejected as invalid ({exc.error_count()} errors); kept the original plan."]
            note = f"User edited the plan: {json.dumps(changed, default=str)}" if changed else "User approved the plan."
            return "approved", new_plan, [note]
    return "approved", plan, []


def review_plan(state: ScoutState, config: RunnableConfig) -> dict:
    """Optional second pause: show the plan; the user approves, edits fields, or gives feedback.

    Enabled per run with config {"configurable": {"plan_approval": True}}.
    """
    reviews = state.get("plan_reviews", 0)
    enabled = ((config or {}).get("configurable") or {}).get("plan_approval", False)
    if not enabled or reviews >= get_settings().max_plan_reviews:
        return {"plan_status": "approved"}

    response = interrupt({
        "type": "plan_review",
        "review": reviews + 1,
        "plan": state["plan"].model_dump(),
        "request": state["request"].model_dump(),
        "editable_fields": sorted(EDITABLE_PLAN_FIELDS),
    })
    status, plan, notes = _apply_review(state["plan"], response)
    return {"plan_status": status, "plan": plan, "plan_feedback": notes, "plan_reviews": reviews + 1}


def route_after_review(state: ScoutState) -> str:
    return "revise" if state.get("plan_status") == "revise" else "approved"
