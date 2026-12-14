"""The search loop: LLM tool calling -> tool execution -> coverage check -> broaden & retry.

    search_agent --(tool calls)--> run_search_tools --(more?)--> search_agent
         |                               |
         +--(done)--> evaluate_coverage <+--(round finished)
                          |
              enough ---> prepare_analysis
              too few --> broaden_search --> search_agent   (at most 2 times)

The model decides which queries and pages to request; the graph enforces the budget,
the round limits and the definition of "relevant".
"""

from __future__ import annotations

import logging
import re

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from scout.config import get_settings
from scout.llm import pace, tool_calling_model
from scout.models import BroadeningStep, FetchLogEntry, Posting, SearchPlan
from scout.prompts import SEARCH_SYSTEM
from scout.state import ScoutState, posting_fingerprint
from scout.tools import search_jobs

log = logging.getLogger(__name__)


# ---- relevance --------------------------------------------------------------------------
def _has_word(keyword: str, text: str) -> bool:
    kw = keyword.lower().strip()
    return bool(kw) and re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", text) is not None


def is_relevant(title: str, plan: SearchPlan) -> bool:
    """Title must hit every keyword group and no exclusion word."""
    t = title.lower()
    if any(_has_word(k, t) for k in plan.exclude_keywords):
        return False
    return all(any(_has_word(k, t) for k in group) for group in plan.title_must_match if group)


def required_postings(plan: SearchPlan) -> int:
    return min(get_settings().min_relevant_postings, plan.target_postings)


# ---- prompts ------------------------------------------------------------------------------
def _plan_message(plan: SearchPlan, calls_left: int) -> str:
    return (
        "Approved search plan:\n"
        f"- title variants: {plan.title_variants}\n"
        f"- country: {plan.country_code}; location (where): '{plan.location}'"
        + (f"; radius {plan.distance_km} km" if plan.distance_km else "") + "\n"
        f"- max_days_old: {plan.max_days_old}\n"
        f"- target unique postings: {plan.target_postings}\n"
        f"- API call budget for this run: {calls_left} calls\n"
        "Collect the postings now."
    )


def _fallback_calls(plan: SearchPlan, title_only: bool) -> list[dict]:
    return [
        {"what": t, "country": plan.country_code, "where": plan.location, "page": 1,
         "max_days_old": plan.max_days_old, "title_only": title_only,
         "distance_km": plan.distance_km}
        for t in plan.title_variants[:4]
    ]


# ---- nodes ---------------------------------------------------------------------------------
def search_agent(state: ScoutState) -> dict:
    """One model turn: the model reads progress and decides which searches to run next."""
    s = get_settings()
    plan = state["plan"]
    history = list(state.get("search_messages", []))
    new_msgs = []
    if not history:
        calls_left = s.api_max_calls_per_run - state.get("api_calls", 0)
        new_msgs = [SystemMessage(content=SEARCH_SYSTEM), HumanMessage(content=_plan_message(plan, calls_left))]

    ai = None
    try:
        pace(s.llm_model, history + new_msgs, s.llm_max_tokens + 400)  # + the tool schema
        ai = tool_calling_model([search_jobs]).invoke(history + new_msgs)
    except Exception as exc:
        log.warning("Search model failed: %s", exc)

    rnd = state.get("search_round", 0)
    calls_this_round = sum(1 for e in state.get("fetch_log", []) if e.round == rnd)
    update: dict = {"search_steps": state.get("search_steps", 0) + 1, "fallback_calls": []}
    msgs_out = new_msgs + ([ai] if isinstance(ai, AIMessage) else [])
    if msgs_out:
        update["search_messages"] = msgs_out

    if not (isinstance(ai, AIMessage) and ai.tool_calls) and calls_this_round == 0:
        # The model failed or chose not to search: run the plan directly so the run continues.
        update["fallback_calls"] = _fallback_calls(plan, title_only=rnd == 0)
        update["warnings"] = [f"Search round {rnd}: the model made no tool calls, so the plan's queries were run directly."]
    return update


def route_after_search_agent(state: ScoutState) -> str:
    if state.get("fallback_calls"):
        return "tools"
    msgs = state.get("search_messages", [])
    last = msgs[-1] if msgs else None
    # Tool calls must always be answered (even if only with "skipped"), so an unanswered
    # tool_use never sits in the conversation history.
    if isinstance(last, AIMessage) and last.tool_calls:
        return "tools"
    return "done"


def run_search_tools(state: ScoutState) -> dict:
    """Execute the model's search_jobs calls; store postings; report progress to the model."""
    s = get_settings()
    plan = state["plan"]
    rnd = state.get("search_round", 0)
    used = state.get("api_calls", 0)

    fallback = state.get("fallback_calls") or []
    if fallback:
        calls = [(None, args) for args in fallback]
    else:
        last = state["search_messages"][-1]
        calls = [(tc["id"], tc.get("args") or {}) for tc in last.tool_calls]

    existing = state.get("postings", [])
    known_ids = {p.id for p in existing}
    known_fps = {posting_fingerprint(p) for p in existing}
    new_postings: list[Posting] = []
    tool_msgs: list[ToolMessage] = []
    log_entries: list[FetchLogEntry] = []

    for i, (call_id, args) in enumerate(calls):
        args = dict(args)
        # Guardrail: the model chooses queries and pages, but market, area and recency always
        # come from the (user-approved) plan, so it cannot silently change what is researched.
        args.update(country=plan.country_code, where=plan.location,
                    max_days_old=plan.max_days_old, distance_km=plan.distance_km)
        entry = dict(round=rnd, query=str(args.get("what", "")), where=str(args.get("where", "")),
                     page=int(args.get("page", 1) or 1), title_only=bool(args.get("title_only", True)))

        if used >= s.api_max_calls_per_run:
            content = "SKIPPED: the API call budget for this run is used up. Stop searching and summarise."
            log_entries.append(FetchLogEntry(**entry, status="skipped", error="budget exhausted"))
        else:
            try:
                msg = search_jobs.invoke({"type": "tool_call", "id": call_id or f"plan-{rnd}-{i}",
                                          "name": "search_jobs", "args": args})
                artifact = msg.artifact or {}
                content = str(msg.content)
            except Exception as exc:  # invalid arguments from the model, etc.
                artifact, content = {"error": str(exc), "postings": []}, f"ERROR: invalid arguments ({exc})"[:400]
            if not artifact.get("cached"):
                used += 1
            fresh = []
            for p in artifact.get("postings", []):
                fp = posting_fingerprint(p)
                if p.id not in known_ids and fp not in known_fps:
                    known_ids.add(p.id)
                    known_fps.add(fp)
                    fresh.append(p)
            new_postings.extend(fresh)
            status = "error" if artifact.get("error") else ("cached" if artifact.get("cached") else "ok")
            log_entries.append(FetchLogEntry(
                **entry, status=status, returned=len(artifact.get("postings", [])), new_unique=len(fresh),
                total_available=artifact.get("total_available"), error=artifact.get("error"),
                elapsed_ms=int(artifact.get("elapsed_ms") or 0)))
            content += (f"\nNew unique postings from this call: {len(fresh)}. Progress: "
                        f"{len(known_ids)} unique postings collected (target {plan.target_postings}); "
                        f"{max(s.api_max_calls_per_run - used, 0)} API calls left.")
        if call_id:
            # Content only; the postings live in state, not in the conversation.
            tool_msgs.append(ToolMessage(content=content, tool_call_id=call_id, name="search_jobs"))

    update: dict = {
        "postings": new_postings,
        "fetch_log": log_entries,
        "api_calls": used,
        "fallback_calls": [],
    }
    if tool_msgs:
        update["search_messages"] = tool_msgs
    if fallback:
        update["search_steps"] = s.max_search_steps_per_round  # a direct run ends the round
    return update


def route_after_tools(state: ScoutState) -> str:
    s = get_settings()
    if state.get("api_calls", 0) >= s.api_max_calls_per_run:
        return "done"
    if state.get("search_steps", 0) >= s.max_search_steps_per_round:
        return "done"
    return "continue"


def evaluate_coverage(state: ScoutState) -> dict:
    plan = state["plan"]
    relevant = [p.id for p in state.get("postings", []) if is_relevant(p.title, plan)]
    return {"relevant_ids": relevant}


def route_after_coverage(state: ScoutState) -> str:
    """Decision 2: enough relevant postings? If not, broaden (max N times), then proceed."""
    s = get_settings()
    if len(state.get("relevant_ids", [])) >= required_postings(state["plan"]):
        return "enough"
    if state.get("search_round", 0) < s.max_broaden_retries and state.get("api_calls", 0) < s.api_max_calls_per_run:
        return "broaden"
    return "proceed_anyway"


def broaden_search(state: ScoutState) -> dict:
    """Widen the plan one step and tell the model what changed.

    Step 1: older postings (recency x2, up to 90 days), keywords anywhere in the posting,
            extra title phrasings.
    Step 2: wider area (the plan's broader_location, or a bigger radius).
    The relevance rule on titles is never relaxed: it defines the role being researched.
    """
    s = get_settings()
    step = state.get("search_round", 0) + 1
    old = state["plan"]
    plan = old.model_copy(deep=True)
    n_rel, need = len(state.get("relevant_ids", [])), required_postings(old)
    changes: list[str] = []
    widened = False

    if step == 1:
        plan.max_days_old = min(max(old.max_days_old * 2, 60), 90)
        if plan.max_days_old != old.max_days_old:
            changes.append(f"recency widened from {old.max_days_old} to {plan.max_days_old} days")
        added = [t for t in old.broader_titles if t.lower() not in {v.lower() for v in old.title_variants}][:3]
        if added:
            plan.title_variants = old.title_variants + added
            changes.append(f"added title variants {added}")
        changes.append("keywords may now match anywhere in the posting (title_only=false)")
    else:
        plan.max_days_old = 90
        if (old.broader_location or "") != (old.location or ""):
            plan.location = old.broader_location
            plan.distance_km = None
            widened = True
            changes.append(f"location widened from '{old.location or 'whole country'}' to "
                           f"'{plan.location or 'whole country'}'")
        else:
            plan.distance_km = max((old.distance_km or 25) * 2, 50)
            widened = True
            changes.append(f"search radius widened to {plan.distance_km} km")

    reason = f"only {n_rel} relevant postings found (need {need})"
    note = HumanMessage(content=(
        f"Coverage check: {reason}. Broadening step {step} of {s.max_broaden_retries}: "
        + "; ".join(changes) + ".\nUpdated plan:\n" + _plan_message(plan, s.api_max_calls_per_run - state.get("api_calls", 0))
        + "\nRun new searches with these parameters (use title_only=false). Earlier results are kept."
    ))
    return {
        "plan": plan,
        "search_round": step,
        "search_steps": 0,
        "broadening": [BroadeningStep(step=step, reason=reason, changes=changes, widened_location=widened)],
        "search_messages": [note],
    }
