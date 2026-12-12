"""Graph assembly. Read this file to see the whole agent at a glance.

    START -> load_memory -> assess_request --clear--> plan_search -> review_plan --approved--> search_agent
                                 ^   |ask                 ^              |revise
                                 |   v                    +--------------+
                                 +- clarify  (interrupt #1)        (interrupt #2, optional)

    search_agent --tools--> run_search_tools --continue--> search_agent
         |done                    |done
         v                        v
    evaluate_coverage --broaden--> broaden_search --> search_agent      (max 2 retries)
         |enough / proceed_anyway
         v
    prepare_analysis ==Send x N==> analyse_batch (parallel) --> aggregate_analysis
         --> write_brief --> save_memory --> END
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.store.base import BaseStore

from scout import models
from scout.config import get_settings
from scout.nodes.analysis import aggregate_analysis, analyse_batch, prepare_analysis, route_to_batches
from scout.nodes.brief import save_memory, write_brief
from scout.nodes.intake import assess_request, clarify, load_memory, route_after_assess
from scout.nodes.planning import plan_search, review_plan, route_after_review
from scout.nodes.search import (
    broaden_search,
    evaluate_coverage,
    route_after_coverage,
    route_after_search_agent,
    route_after_tools,
    run_search_tools,
    search_agent,
)
from scout.state import ScoutState

# Our Pydantic models live in the state, so the checkpointer must be allowed to restore them.
_MODEL_CLASSES = [name for name, obj in vars(models).items()
                  if isinstance(obj, type) and issubclass(obj, models.BaseModel) and obj.__module__ == models.__name__]
SERDE = JsonPlusSerializer(allowed_msgpack_modules=[("scout.models", name) for name in _MODEL_CLASSES])


def build_graph(checkpointer: Optional[BaseCheckpointSaver] = None, store: Optional[BaseStore] = None):
    g = StateGraph(ScoutState)

    g.add_node("load_memory", load_memory)
    g.add_node("assess_request", assess_request)
    g.add_node("clarify", clarify)
    g.add_node("plan_search", plan_search)
    g.add_node("review_plan", review_plan)
    g.add_node("search_agent", search_agent)
    g.add_node("run_search_tools", run_search_tools)
    g.add_node("evaluate_coverage", evaluate_coverage)
    g.add_node("broaden_search", broaden_search)
    g.add_node("prepare_analysis", prepare_analysis)
    g.add_node("analyse_batch", analyse_batch)
    g.add_node("aggregate_analysis", aggregate_analysis)
    g.add_node("write_brief", write_brief)
    g.add_node("save_memory", save_memory)

    g.add_edge(START, "load_memory")
    g.add_edge("load_memory", "assess_request")
    # Decision 1: is the request clear?
    g.add_conditional_edges("assess_request", route_after_assess, {"ask": "clarify", "clear": "plan_search"})
    g.add_edge("clarify", "assess_request")  # resume -> re-assess with the answers
    g.add_edge("plan_search", "review_plan")
    g.add_conditional_edges("review_plan", route_after_review, {"revise": "plan_search", "approved": "search_agent"})
    # Tool-calling loop
    g.add_conditional_edges("search_agent", route_after_search_agent, {"tools": "run_search_tools", "done": "evaluate_coverage"})
    g.add_conditional_edges("run_search_tools", route_after_tools, {"continue": "search_agent", "done": "evaluate_coverage"})
    # Decision 2: enough relevant postings?
    g.add_conditional_edges(
        "evaluate_coverage", route_after_coverage,
        {"enough": "prepare_analysis", "broaden": "broaden_search", "proceed_anyway": "prepare_analysis"},
    )
    g.add_edge("broaden_search", "search_agent")
    # Map-reduce analysis
    g.add_conditional_edges("prepare_analysis", route_to_batches, ["analyse_batch", "aggregate_analysis"])
    g.add_edge("analyse_batch", "aggregate_analysis")
    g.add_edge("aggregate_analysis", "write_brief")
    g.add_edge("write_brief", "save_memory")
    g.add_edge("save_memory", END)

    return g.compile(checkpointer=checkpointer, store=store)


def make_checkpointer() -> InMemorySaver:
    """In-process checkpointer: a paused run resumes on the same thread_id."""
    return InMemorySaver(serde=SERDE)


def make_store(path: Optional[str] = None) -> BaseStore:
    """Persistent long-term memory (SQLite-backed LangGraph Store), shared across runs."""
    from langgraph.store.sqlite import SqliteStore

    db = Path(path or get_settings().store_path)
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db), check_same_thread=False, isolation_level=None)
    store = SqliteStore(conn)
    store.setup()
    return store


def make_app(store_path: Optional[str] = None):
    return build_graph(checkpointer=make_checkpointer(), store=make_store(store_path))
