"""Analysis: select postings -> fan out batches in parallel (Send) -> merge -> statistics.

The LLM only extracts per-posting signals. Counting, salary maths and confidence are
deterministic (scout.analytics), so every number in the brief traces back to postings.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.types import Send

from scout.analytics.market import build_market_stats
from scout.config import ADZUNA_COUNTRIES, get_settings
from scout.llm import LLMCallError, structured_call, tier_spec
from scout.models import BatchExtraction, BatchResult
from scout.nodes.search import required_postings
from scout.prompts import EXTRACT_SYSTEM
from scout.state import BatchInput, ScoutState

log = logging.getLogger(__name__)
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _created_key(p) -> datetime:
    if not p.created:
        return _EPOCH
    return p.created if p.created.tzinfo else p.created.replace(tzinfo=timezone.utc)


def prepare_analysis(state: ScoutState) -> dict:
    s = get_settings()
    rel_ids = set(state.get("relevant_ids", []))
    relevant = sorted((p for p in state.get("postings", []) if p.id in rel_ids), key=_created_key, reverse=True)
    selected = relevant[: s.max_postings_analysed]

    warnings = []
    need = required_postings(state["plan"])
    rounds = state.get("search_round", 0)
    if not relevant:
        warnings.append("No relevant postings were found, so the brief has no market statistics.")
    elif len(relevant) < need:
        warnings.append(
            f"Only {len(relevant)} relevant postings were found after {rounds} broadening "
            f"{'retry' if rounds == 1 else 'retries'} (target {need}); treat findings as directional."
        )
    if len(relevant) > len(selected):
        warnings.append(f"Analysed the {len(selected)} most recent of {len(relevant)} relevant postings.")
    return {"analysis_ids": [p.id for p in selected], "warnings": warnings}


def route_to_batches(state: ScoutState):
    """Fan-out: one Send per batch; LangGraph runs them in parallel and waits for all."""
    ids = state.get("analysis_ids", [])
    if not ids:
        return "aggregate_analysis"
    size = max(5, get_settings().batch_size)
    by_id = {p.id: p for p in state.get("postings", [])}
    req = state["request"]
    return [
        Send("analyse_batch", BatchInput(
            batch_id=i // size,
            postings=[by_id[x] for x in ids[i:i + size] if x in by_id],
            role=req.role,
            seniority=req.seniority,
        ))
        for i in range(0, len(ids), size)
    ]


def analyse_batch(payload: BatchInput) -> dict:
    s = get_settings()
    postings = payload["postings"]
    ids = [p.id for p in postings]
    blocks = []
    for p in postings:
        blocks.append(
            f"### posting_id: {p.id}\nTitle: {p.title}\nCompany: {p.company}\nLocation: {p.location}\n"
            f"Contract: {p.contract_type or '-'} / {p.contract_time or '-'}\n"
            f"Text: {p.description[: s.description_chars]}"
        )
    messages = [
        SystemMessage(content=EXTRACT_SYSTEM),
        HumanMessage(content=f"Role being researched: {payload['role']}.\n"
                             f"Extract signals for these {len(postings)} postings:\n\n" + "\n\n".join(blocks)),
    ]

    def validate(out: BatchExtraction) -> list[str]:
        returned = {x.posting_id for x in out.postings}
        unknown = returned - set(ids)
        missing = set(ids) - returned
        problems = []
        if unknown:
            problems.append(f"unknown posting_ids {sorted(unknown)[:5]}; use only the ids given")
        if len(missing) > max(1, len(ids) // 10):
            problems.append(f"{len(missing)} postings missing; return one entry for every posting_id")
        return problems

    try:
        models = [s.llm_fast_model, s.llm_model] if s.analysis_spread_models else [s.llm_fast_model]
        out, model, _ = structured_call(BatchExtraction, messages, tier="fast", validate=validate,
                                        model_spec=models[payload["batch_id"] % len(models)])
        seen, signals = set(), []
        for sig in out.postings:
            if sig.posting_id in ids and sig.posting_id not in seen:
                seen.add(sig.posting_id)
                sig.skills = list(dict.fromkeys(x.strip() for x in sig.skills if x.strip()))[:15]
                signals.append(sig)
        result = BatchResult(batch_id=payload["batch_id"], posting_ids=ids, signals=signals, ok=True, model=model)
    except LLMCallError as exc:
        log.warning("Batch %s failed: %s", payload["batch_id"], exc)
        result = BatchResult(batch_id=payload["batch_id"], posting_ids=ids, ok=False,
                             model=tier_spec("fast"), error=str(exc)[:300])
    return {"batch_results": [result]}


def _market_size(state: ScoutState) -> int | None:
    """Largest single-query match count Adzuna reported in the first (un-broadened) round."""
    log_entries = state.get("fetch_log", [])
    first = [e.total_available for e in log_entries if e.round == 0 and e.total_available]
    anyr = [e.total_available for e in log_entries if e.total_available]
    vals = first or anyr
    return max(vals) if vals else None


def _results_left_unfetched(state: ScoutState) -> bool:
    """True if any search matched more ads than its pages returned. Adzuna is queried newest
    first, so what we hold is then the newest slice of the market, not a fair sample of it."""
    returned: dict[tuple, int] = {}
    total: dict[tuple, int] = {}
    for e in state.get("fetch_log", []):
        if e.total_available is None:
            continue
        key = (e.query, e.where, e.title_only)
        returned[key] = returned.get(key, 0) + e.returned
        total[key] = max(total.get(key, 0), e.total_available)
    return any(total[k] > returned[k] for k in total)


def aggregate_analysis(state: ScoutState) -> dict:
    """Fan-in: merge all batch results and compute deterministic market statistics."""
    by_id = {p.id: p for p in state.get("postings", [])}
    analysed = [by_id[i] for i in state.get("analysis_ids", []) if i in by_id]
    rel = set(state.get("relevant_ids", []))
    relevant = [p for p in state.get("postings", []) if p.id in rel]
    plan = state["plan"]
    stats = build_market_stats(
        n_fetched=len(state.get("postings", [])),
        relevant=relevant,
        analysed=analysed,
        batch_results=state.get("batch_results", []),
        request=state["request"],
        local_currency=ADZUNA_COUNTRIES.get(plan.country_code, ("", "USD"))[1],
        total_available=_market_size(state),
        location_broadened=any(b.widened_location for b in state.get("broadening", [])),
        newest_only=_results_left_unfetched(state),
    )
    warnings = []
    if stats.demand.newest_only:
        warnings.append("Only the newest matching ads were analysed, so recency figures overstate how fresh "
                        "the market is and do not affect the hiring outlook.")
    if stats.failed_batches:
        warnings.append(f"{stats.failed_batches} analysis batch(es) failed; skill counts cover "
                        f"{stats.n_with_signals} of {len(analysed)} postings.")
    return {"stats": stats, "warnings": warnings}
