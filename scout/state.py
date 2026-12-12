"""The typed graph state.

Design rules:
* Fields are grouped by the stage that writes them, so you can read the state top to
  bottom in the same order as the graph runs.
* Append-only logs (Q&A, fetch log, batch results, notes) use reducers, so parallel
  branches (the Send fan-out) and loops can add to them without overwriting each other.
* `postings` uses a de-duplicating reducer: any node can return new postings and the
  state keeps exactly one copy per job (same Adzuna id, or same title+company+location).
* Everything is JSON/msgpack-serialisable, so the checkpointer can pause and resume.
"""

from __future__ import annotations

import operator
import re
from typing import Annotated, Literal, Optional

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from typing_extensions import TypedDict

from scout.models import (
    BatchResult,
    BroadeningStep,
    ClarityAssessment,
    FetchLogEntry,
    HiringRequest,
    MarketBrief,
    MarketStats,
    Posting,
    QAPair,
    SearchPlan,
)


def posting_fingerprint(p: Posting) -> str:
    """Catches the same job re-posted under a different id (common across title queries)."""
    norm = lambda s: re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()  # noqa: E731
    return f"{norm(p.title)}|{norm(p.company)}|{norm(p.location)}"


def merge_postings(existing: list[Posting], new: list[Posting]) -> list[Posting]:
    """Reducer: append new postings, dropping duplicates by id and by fingerprint."""
    existing = list(existing or [])
    ids = {p.id for p in existing}
    prints = {posting_fingerprint(p) for p in existing}
    for p in new or []:
        fp = posting_fingerprint(p)
        if p.id in ids or fp in prints:
            continue
        existing.append(p)
        ids.add(p.id)
        prints.add(fp)
    return existing


class ScoutState(TypedDict, total=False):
    # ---- Intake --------------------------------------------------------------------
    raw_request: str                                  # the user's words, verbatim
    preferences: dict                                 # long-term memory loaded from the Store
    request: HiringRequest                            # normalised request (role, location, ...)

    # ---- Clarification (human-in-the-loop #1) ---------------------------------------
    assessment: ClarityAssessment                     # latest clarity verdict + questions
    clarify_rounds: int                               # pauses so far (capped by settings)
    clarifications: Annotated[list[QAPair], operator.add]  # every question asked + answer
    assumptions: Annotated[list[str], operator.add]   # gaps the agent filled itself

    # ---- Planning (human-in-the-loop #2, optional) ----------------------------------
    plan: SearchPlan                                  # titles, location, recency, relevance rule
    plan_status: Literal["pending", "approved", "revise"]
    plan_reviews: int
    plan_feedback: Annotated[list[str], operator.add]

    # ---- Search loop (LLM tool calling + broaden retries) ---------------------------
    search_messages: Annotated[list[AnyMessage], add_messages]  # the tool-calling conversation
    search_steps: int                                 # model turns in the current round
    search_round: int                                 # 0 = first search, 1..2 = broadened retries
    fallback_calls: list[dict]                        # plan-driven calls if the model makes none
    postings: Annotated[list[Posting], merge_postings]  # unique postings fetched so far
    api_calls: int                                    # Adzuna calls used (budgeted per run)
    fetch_log: Annotated[list[FetchLogEntry], operator.add]
    broadening: Annotated[list[BroadeningStep], operator.add]
    relevant_ids: list[str]                           # postings passing the title relevance rule

    # ---- Analysis (Send fan-out / fan-in) -------------------------------------------
    analysis_ids: list[str]                           # relevant postings selected for analysis
    batch_results: Annotated[list[BatchResult], operator.add]  # one per parallel batch
    stats: MarketStats                                # deterministic numbers + citable facts

    # ---- Output ---------------------------------------------------------------------
    brief: MarketBrief
    brief_markdown: str
    warnings: Annotated[list[str], operator.add]      # anything the brief must disclose


class BatchInput(TypedDict):
    """Private payload each parallel `analyse_batch` branch receives via Send."""

    batch_id: int
    postings: list[Posting]
    role: str
    seniority: Optional[str]
