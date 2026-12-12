"""Memory load, request assessment, and the clarification pause (human-in-the-loop #1)."""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.store.base import BaseStore
from langgraph.types import interrupt

from scout.config import ADZUNA_COUNTRIES, get_settings
from scout.llm import LLMCallError, structured_call
from scout.models import ClarifyingQuestion, ClarityAssessment, HiringRequest, QAPair
from scout.prompts import ASSESS_SYSTEM
from scout.state import ScoutState

log = logging.getLogger(__name__)


def user_id_from(config: Optional[RunnableConfig]) -> str:
    return ((config or {}).get("configurable") or {}).get("user_id", "default")


# ---------------------------------------------------------------------------------------
def load_memory(state: ScoutState, config: RunnableConfig, store: Optional[BaseStore] = None) -> dict:
    """Read long-term preferences (currency, usual country) and initialise counters."""
    prefs: dict = {}
    if store is not None:
        try:
            item = store.get(("users", user_id_from(config)), "preferences")
            prefs = dict(item.value) if item else {}
        except Exception as exc:  # memory is a bonus; never fail the run over it
            log.warning("Could not read preferences: %s", exc)
    return {
        "preferences": prefs,
        "clarify_rounds": 0,
        "plan_reviews": 0,
        "search_round": 0,
        "search_steps": 0,
        "api_calls": 0,
        "fallback_calls": [],
    }


# ---------------------------------------------------------------------------------------
def _validate_assessment(a: ClarityAssessment) -> list[str]:
    problems = []
    if not a.is_clear and not a.questions:
        problems.append("is_clear is false, so provide 1-3 clarifying questions.")
    if a.request.country_code and a.request.country_code not in ADZUNA_COUNTRIES:
        problems.append(f"country_code '{a.request.country_code}' is not a supported code.")
    return problems


def _naive_assessment(raw: str) -> ClarityAssessment:
    """Used only if every model call fails: split 'Role, Location' and ask if incomplete."""
    role, _, location = (part.strip() for part in raw.partition(","))
    clear = bool(role and location)
    questions = [] if clear else [
        ClarifyingQuestion(id="q1", question="Which role and which city/region should I research?",
                           why="Both are needed to search postings", options=[])
    ]
    return ClarityAssessment(
        request=HiringRequest(role=role, location=location),
        is_clear=clear, questions=questions,
        assumptions=["Request parsed without the LLM (model unavailable)."],
    )


def assess_request(state: ScoutState) -> dict:
    """LLM decides whether role + location are specific enough; merges any answers."""
    s = get_settings()
    rounds = state.get("clarify_rounds", 0)
    qa = state.get("clarifications", [])
    prefs = state.get("preferences", {})

    parts = [f'Hiring request: "{state["raw_request"]}"']
    if prefs:
        parts.append(f"Saved user preferences (long-term memory): {json.dumps(prefs)}")
    if qa:
        parts.append("Clarification Q&A so far:\n" + "\n".join(f"- [round {x.round}] Q: {x.question}\n  A: {x.answer}" for x in qa))
    parts.append(f"Clarification rounds used: {rounds} of {s.max_clarify_rounds}.")
    if rounds >= s.max_clarify_rounds:
        parts.append("No more questions are allowed: resolve every remaining ambiguity with the most "
                     "reasonable assumption, set is_clear=true and list the assumptions.")
    messages = [SystemMessage(content=ASSESS_SYSTEM), HumanMessage(content="\n\n".join(parts))]

    warnings: list[str] = []
    try:
        assessment, _, _ = structured_call(ClarityAssessment, messages, validate=_validate_assessment)
    except LLMCallError as exc:
        warnings.append(f"Request assessment fell back to a simple parser: {exc}")
        assessment = _naive_assessment(state["raw_request"])

    req = assessment.request
    new_assumptions = list(assessment.assumptions)

    # Deterministic guardrails on top of the LLM's judgement.
    if not req.role.strip() or not req.location.strip():
        assessment.is_clear = False
        if not assessment.questions:
            assessment.questions = [ClarifyingQuestion(
                id="q1", question="Which role and which city or region should I research?",
                why="Both are required to search postings", options=[])]
    if req.country_code not in ADZUNA_COUNTRIES:
        fallback_country = prefs.get("country_code")
        if rounds >= s.max_clarify_rounds or not assessment.questions:
            req.country_code = fallback_country if fallback_country in ADZUNA_COUNTRIES else "us"
            new_assumptions.append(f"Searched the '{req.country_code}' Adzuna market (country could not be resolved).")
        else:
            assessment.is_clear = False
    if not req.currency and prefs.get("currency"):
        req.currency = prefs["currency"]
        new_assumptions.append(f"Reporting pay in {req.currency} (saved preference).")
    if rounds >= s.max_clarify_rounds and not assessment.is_clear:
        new_assumptions.append(
            f"Proceeded after {rounds} clarification rounds with best-guess interpretation: "
            f"role '{req.role or 'unknown'}', location '{req.location or 'whole country'}'."
        )
        if not req.role.strip():
            req.role = state["raw_request"].split(",")[0].strip() or state["raw_request"]

    already = set(state.get("assumptions", []))
    return {
        "request": req,
        "assessment": assessment,
        "assumptions": [a for a in dict.fromkeys(new_assumptions) if a not in already],
        "warnings": warnings,
    }


def route_after_assess(state: ScoutState) -> str:
    """Decision 1: clear -> plan; ambiguous -> pause and ask (at most N rounds)."""
    if state["assessment"].is_clear:
        return "clear"
    if state.get("clarify_rounds", 0) >= get_settings().max_clarify_rounds:
        return "clear"  # proceed with recorded assumptions rather than loop forever
    return "ask"


# ---------------------------------------------------------------------------------------
def _normalise_answers(answer: Any, questions: list[ClarifyingQuestion], rnd: int) -> list[QAPair]:
    if isinstance(answer, dict):
        return [QAPair(round=rnd, question=q.question,
                       answer=str(answer.get(q.id) or answer.get(q.question) or "(no answer)").strip())
                for q in questions]
    if isinstance(answer, (list, tuple)):
        padded = list(answer) + ["(no answer)"] * len(questions)
        return [QAPair(round=rnd, question=q.question, answer=str(a).strip() or "(no answer)")
                for q, a in zip(questions, padded)]
    text = str(answer or "").strip() or "(no answer)"
    if len(questions) == 1:
        return [QAPair(round=rnd, question=questions[0].question, answer=text)]
    return [QAPair(round=rnd, question=" | ".join(q.question for q in questions), answer=text)]


def clarify(state: ScoutState) -> dict:
    """Pause the graph and wait for the user's answers.

    `interrupt()` saves the state through the checkpointer and returns control to the caller.
    When the caller resumes with Command(resume=answers), this node re-runs from the top and
    `interrupt()` returns the answers. Nothing with side effects happens before interrupt(),
    so re-running is safe.
    """
    assessment = state["assessment"]
    rnd = state.get("clarify_rounds", 0) + 1
    answer = interrupt({
        "type": "clarification",
        "round": rnd,
        "questions": [q.model_dump() for q in assessment.questions],
        "ambiguities": assessment.ambiguities,
        "understood_so_far": assessment.request.model_dump(),
    })
    return {
        "clarifications": _normalise_answers(answer, assessment.questions, rnd),
        "clarify_rounds": rnd,
    }
