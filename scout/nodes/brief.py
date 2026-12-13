"""Brief writing (structured output + grounding check) and long-term memory write-back."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Optional

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.store.base import BaseStore

from scout.analytics.market import CONFIDENCE_POLICY, _ORDER
from scout.analytics.salary import fmt_money, round_pay
from scout.config import ADZUNA_COUNTRIES
from scout.llm import LLMCallError, model_names, structured_call
from scout.models import (
    BriefDraft,
    EvidencePosting,
    Fact,
    HiringOutlook,
    Insight,
    InsightDraft,
    MarketBrief,
    MarketStats,
    Recommendations,
    RunNotes,
    SalaryBand,
)
from scout.nodes.intake import user_id_from
from scout.prompts import BRIEF_SYSTEM
from scout.render import render_markdown
from scout.state import ScoutState

log = logging.getLogger(__name__)
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
_INLINE_FACT_IDS = re.compile(r"\s*\((?:[DTCSM]\d+)(?:\s*,\s*[DTCSM]\d+)*\)")


def strip_fact_ids(text: str) -> str:
    """Fact ids are shown in their own column, so remove "(D1, D3)" from client-facing prose."""
    return _INLINE_FACT_IDS.sub("", text)


# ---- grounding --------------------------------------------------------------------------
def _norm_num(token: str) -> str:
    t = token.replace(",", "")
    return t[:-2] if t.endswith(".0") else t


def allowed_numbers(facts: list[Fact]) -> set[str]:
    # Small counts ("top 3") and percentile/window names ("75th percentile", "30 days") are
    # vocabulary, not statistics.
    allowed = {str(i) for i in range(0, 11)} | {"25", "50", "75", "30", "60", "90"}
    for f in facts:
        allowed.update(_norm_num(m) for m in _NUM.findall(f.value))
        allowed.add(str(f.n_postings))
    return allowed


def ungrounded_numbers(text: str, allowed: set[str]) -> list[str]:
    out = []
    for m in _NUM.findall(text):
        n = _norm_num(m)
        if n not in allowed and not (len(n) == 4 and n.startswith("20")):  # years are fine
            out.append(m)
    return out


def _validator(stats: MarketStats):
    fact_ids = {f.id for f in stats.facts}
    allowed = allowed_numbers(stats.facts)
    skill_names = {s.name.lower() for s in stats.skills}

    def validate(d: BriefDraft) -> list[str]:
        problems = []
        if stats.facts and not (3 <= len(d.insights) <= 8):
            problems.append("give 4-7 insights")
        for i, ins in enumerate(d.insights, 1):
            bad_ids = [x for x in ins.fact_ids if x not in fact_ids]
            if not ins.fact_ids or bad_ids:
                problems.append(f"insight {i} must cite existing fact ids (invalid: {bad_ids or 'none cited'})")
            nums = ungrounded_numbers(ins.statement, allowed)
            if nums:
                problems.append(f"insight {i} uses numbers not in the facts table: {nums}")
        for field in ("summary", "outlook_reason"):
            nums = ungrounded_numbers(getattr(d, field), allowed)
            if nums:
                problems.append(f"{field} uses numbers not in the facts table: {nums}")
        if skill_names:
            bad = [x for x in d.lead_skills if x.lower() not in skill_names]
            if bad:
                problems.append(f"lead_skills must come from the skills facts; not found: {bad}")
        return problems

    return validate


# ---- fallback draft -----------------------------------------------------------------------
def _deterministic_draft(state: ScoutState, stats: MarketStats) -> BriefDraft:
    req = state["request"]
    facts = stats.facts
    priority = ["C2", "D1", "D3", "S1", "S2", "D4", "C1", "M1"]
    chosen = [f for fid in priority for f in facts if f.id == fid][:6]
    top_title = stats.demand.top_titles[0].name if stats.demand.top_titles else req.role
    return BriefDraft(
        summary=(facts[0].value + "." if facts else f"No relevant postings were found for {req.role} in {req.location}."),
        insights=[InsightDraft(statement=f.value + ".", fact_ids=[f.id]) for f in chosen],
        suggested_job_title=top_title,
        title_rationale="Most common title among the analysed postings.",
        lead_skills=[s.name for s in stats.skills[:5]],
        outlook=stats.heuristic_outlook,
        outlook_reason=stats.heuristic_reason or "Insufficient data; directional only.",
        caveats=["Narrative generated without the LLM (model unavailable); statements are the raw facts."],
    )


# ---- node -------------------------------------------------------------------------------------
def _facts_table(stats: MarketStats) -> str:
    rows = ["| id | category | fact | postings behind it | confidence |", "|---|---|---|---|---|"]
    rows += [f"| {f.id} | {f.category} | {f.value} | {f.n_postings} | {f.confidence} |" for f in stats.facts]
    return "\n".join(rows)


def write_brief(state: ScoutState, config: RunnableConfig) -> dict:
    req, plan, stats = state["request"], state["plan"], state["stats"]
    country_name = ADZUNA_COUNTRIES.get(plan.country_code, (plan.country_code.upper(), ""))[0]
    context = [
        f"Role: {req.role} | Location requested: {req.location} ({country_name}) | Seniority: {req.seniority} "
        f"| Work mode: {req.work_mode} | Pay currency: {stats.salary.currency} per year",
        f"Searched location: '{plan.location or 'whole country'}'; titles searched: {plan.title_variants}",
        "FACTS:\n" + (_facts_table(stats) if stats.facts else "(no facts: no relevant postings found)"),
        f"Skills available for lead_skills: {[s.name for s in stats.skills]}",
        f"Heuristic outlook: {stats.heuristic_outlook} because {stats.heuristic_reason}. Signals: {stats.outlook_signals}",
    ]
    if state.get("assumptions"):
        context.append("Assumptions: " + "; ".join(state["assumptions"]))
    if state.get("warnings") or stats.salary.notes:
        context.append("Data warnings: " + "; ".join(list(state.get("warnings", [])) + stats.salary.notes))
    messages = [SystemMessage(content=BRIEF_SYSTEM), HumanMessage(content="\n\n".join(context))]

    warnings: list[str] = []
    validate = _validator(stats)
    try:
        draft, _, problems = structured_call(BriefDraft, messages, validate=validate, attempts=3)
    except LLMCallError as exc:
        warnings.append(f"Brief narrative fell back to a deterministic template: {exc}"[:300])
        draft, problems = _deterministic_draft(state, stats), []

    brief, repair_notes = assemble_brief(state, stats, draft, config)
    warnings += repair_notes
    if warnings:
        brief.run_notes.warnings.extend(warnings)
    return {"brief": brief, "brief_markdown": render_markdown(brief), "warnings": warnings}


def assemble_brief(state: ScoutState, stats: MarketStats, draft: BriefDraft,
                   config: Optional[RunnableConfig]) -> tuple[MarketBrief, list[str]]:
    """Attach numbers, confidence and evidence to the LLM's narrative; repair what fails checks."""
    req, plan = state["request"], state["plan"]
    facts = {f.id: f for f in stats.facts}
    allowed = allowed_numbers(stats.facts)
    notes: list[str] = []

    insights: list[Insight] = []
    for d in draft.insights:
        cited = [facts[i] for i in d.fact_ids if i in facts]
        if not cited:
            notes.append(f"Dropped an insight without valid evidence: '{d.statement[:80]}'")
            continue
        if ungrounded_numbers(d.statement, allowed):
            notes.append(f"Dropped an insight with numbers not traceable to postings: '{d.statement[:80]}'")
            continue
        weakest = min(cited, key=lambda f: _ORDER[f.confidence])
        insights.append(Insight(
            statement=strip_fact_ids(d.statement), category=cited[0].category, confidence=weakest.confidence,
            evidence_postings=min(f.n_postings for f in cited), fact_ids=[f.id for f in cited]))

    # Lead skills: only skills that were actually counted; top up from the counts if needed.
    known = {s.name.lower(): s.name for s in stats.skills}
    lead = [known[x.lower()] for x in draft.lead_skills if x.lower() in known]
    for s in stats.skills:
        if len(lead) >= 5:
            break
        if s.name not in lead and len(lead) < 3:
            lead.append(s.name)
    lead = list(dict.fromkeys(lead))[:6]

    # Salary band: computed, never generated.
    sal = stats.salary
    band, band_note = None, None
    c2 = facts.get("C2")
    if sal.n_disclosed >= 5 and sal.p25 and sal.p75 and sal.median:
        if draft.outlook == "Hard to fill":
            lo, hi, basis = sal.median, sal.p75, "median to 75th percentile of advertised pay (premium for a hard-to-fill role)"
        else:
            lo, hi, basis = sal.p25, sal.p75, "middle 50% of advertised pay"
        band = SalaryBand(currency=sal.currency, low=round_pay(lo), high=round_pay(hi),
                          basis=f"{basis}; {sal.n_disclosed} postings with pay",
                          confidence=c2.confidence if c2 else "Low")
    else:
        band_note = (f"Only {sal.n_disclosed} postings disclose usable pay, too few to recommend a band. "
                     "Benchmark with the client's own data or a salary survey.")

    analysed_ids = state.get("analysis_ids", [])
    by_id = {p.id: p for p in state.get("postings", [])}
    evidence = []
    for pid in analysed_ids:
        p = by_id.get(pid)
        if not p:
            continue
        pay = None
        if not p.salary_is_predicted and (p.salary_min or p.salary_max):
            lo_, hi_ = p.salary_min or p.salary_max, p.salary_max or p.salary_min
            pay = f"{lo_:,.0f}-{hi_:,.0f}" if lo_ != hi_ else f"{lo_:,.0f}"
        evidence.append(EvidencePosting(id=p.id, title=p.title, company=p.company, location=p.location,
                                        created=p.created.date().isoformat() if p.created else None,
                                        salary=pay, url=p.url))

    d = stats.demand
    snapshot = {
        "postings_fetched": d.n_fetched,
        "postings_relevant": d.n_relevant,
        "postings_analysed": d.n_analysed,
        "live_ads_largest_query": d.total_available,
        "posted_last_7_days": d.posted_last_7d,
        "newest_ads_only": d.newest_only,
        "median_posting_age_days": d.median_age_days,
        "distinct_employers": d.distinct_employers,
        "pay_currency": sal.currency,
        "pay_period": "year",
        "postings_with_pay": sal.n_disclosed,
        "pay_disclosure_rate": round(sal.disclosure_rate, 3),
        "pay_median": round_pay(sal.median) if sal.median else None,
        "pay_p25": round_pay(sal.p25) if sal.p25 else None,
        "pay_p75": round_pay(sal.p75) if sal.p75 else None,
        "searched_location": plan.location or "whole country",
    }

    configurable = (config or {}).get("configurable") or {}
    fetch_log = state.get("fetch_log", [])
    run_notes = RunNotes(
        thread_id=str(configurable.get("thread_id", "")),
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        data_source="Adzuna jobs API (live postings)",
        models=model_names(),
        questions_asked=list(state.get("clarifications", [])),
        plan_feedback=list(state.get("plan_feedback", [])),
        search_plan=plan.model_dump(),
        postings_fetched=d.n_fetched,
        postings_relevant=d.n_relevant,
        postings_analysed=d.n_analysed,
        api_calls=state.get("api_calls", 0),
        api_errors=[f"{e.query} p{e.page}: {e.error}" for e in fetch_log if e.status == "error"],
        broadening_steps=list(state.get("broadening", [])),
        assumptions=list(state.get("assumptions", [])),
        warnings=list(dict.fromkeys(list(state.get("warnings", [])) + sal.notes)),
        confidence_policy=CONFIDENCE_POLICY,
    )

    brief = MarketBrief(
        role=req.role,
        location=req.location,
        country=ADZUNA_COUNTRIES.get(plan.country_code, (plan.country_code.upper(), ""))[0],
        summary=strip_fact_ids(draft.summary),
        insights=insights,
        recommendations=Recommendations(job_title=draft.suggested_job_title, title_rationale=draft.title_rationale,
                                        salary_band=band, salary_band_note=band_note, lead_skills=lead),
        hiring_outlook=HiringOutlook(rating=draft.outlook, reason=strip_fact_ids(draft.outlook_reason)),
        market_snapshot=snapshot,
        top_skills=stats.skills[:10],
        top_employers=d.top_employers[:8],
        caveats=list(dict.fromkeys(draft.caveats)),
        run_notes=run_notes,
        evidence=evidence,
    )
    return brief, notes


# ---- long-term memory ---------------------------------------------------------------------
def save_memory(state: ScoutState, config: RunnableConfig, store: Optional[BaseStore] = None) -> dict:
    """Remember preferences across runs (LangGraph Store), keyed by user id."""
    if store is None or "brief" not in state:
        return {}
    uid = user_id_from(config)
    req, plan, brief = state["request"], state["plan"], state["brief"]
    try:
        prefs = dict(state.get("preferences", {}))
        if req.currency:
            prefs["currency"] = req.currency
        prefs["country_code"] = plan.country_code
        prefs["recent_searches"] = ([f"{req.role} | {req.location}"] + [
            x for x in prefs.get("recent_searches", []) if x != f"{req.role} | {req.location}"])[:5]
        store.put(("users", uid), "preferences", prefs)
        thread_id = ((config or {}).get("configurable") or {}).get("thread_id", "run")
        store.put(("users", uid, "runs"), str(thread_id), {
            "role": req.role, "location": req.location, "outlook": brief.hiring_outlook.rating,
            "postings_analysed": brief.run_notes.postings_analysed, "at": brief.run_notes.generated_at,
        })
    except Exception as exc:
        log.warning("Could not save preferences: %s", exc)
    return {}


__all__ = ["write_brief", "save_memory", "assemble_brief", "allowed_numbers", "ungrounded_numbers", "fmt_money"]
