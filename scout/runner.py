"""Helpers shared by the CLI and the web UI: progress lines and saving a run to disk."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scout.config import get_settings
from scout.models import MarketBrief


def run_config(thread_id: str, user_id: str = "default", plan_approval: bool = False) -> dict:
    """LangGraph run config. max_concurrency caps how many analysis batches (Send branches)
    call the LLM at once, which keeps Groq's free tier under its tokens-per-minute limit."""
    return {
        "configurable": {"thread_id": thread_id, "user_id": user_id, "plan_approval": plan_approval},
        "recursion_limit": 80,
        "max_concurrency": get_settings().llm_max_concurrency,
    }


def describe_update(node: str, update: Any) -> str:
    """One human-readable line per node update, for live progress and transcripts."""
    u = update or {}
    if node == "load_memory":
        prefs = u.get("preferences") or {}
        return f"Loaded long-term memory ({', '.join(f'{k}={v}' for k, v in prefs.items() if k != 'recent_searches') or 'no saved preferences'})"
    if node == "assess_request":
        a = u.get("assessment")
        if not a:
            return "Assessed request"
        r = a.request
        verdict = "clear" if a.is_clear else f"ambiguous ({'; '.join(a.ambiguities) or 'needs detail'})"
        return f"Understood: role='{r.role}', location='{r.location}' ({r.country_code}); request is {verdict}"
    if node == "clarify":
        qa = u.get("clarifications") or []
        return "Answers received: " + "; ".join(f"{x.question} -> {x.answer}" for x in qa)
    if node == "plan_search":
        p = u.get("plan")
        return (f"Planned search: titles {p.title_variants}, where='{p.location or 'whole country'}' ({p.country_code}), "
                f"last {p.max_days_old} days, target {p.target_postings}") if p else "Planned search"
    if node == "review_plan":
        return f"Plan {u.get('plan_status', 'approved')}" + (f": {u['plan_feedback'][0]}" if u.get("plan_feedback") else "")
    if node == "search_agent":
        msgs = [m for m in (u.get("search_messages") or []) if getattr(m, "type", "") == "ai"]
        if u.get("fallback_calls"):
            return "Model made no tool calls; running the plan's queries directly"
        if msgs and msgs[-1].tool_calls:
            calls = ", ".join(f"'{c['args'].get('what')}' p{c['args'].get('page', 1)}" for c in msgs[-1].tool_calls)
            return f"Model chose {len(msgs[-1].tool_calls)} search call(s): {calls}"
        return "Model finished searching"
    if node == "run_search_tools":
        log = u.get("fetch_log") or []
        new = sum(e.new_unique for e in log)
        errs = [e for e in log if e.status == "error"]
        cached = sum(1 for e in log if e.status == "cached")
        extra = (f", {len(errs)} error(s)" if errs else "") + (f", {cached} from cache" if cached else "")
        return f"Ran {len(log)} API call(s): +{new} new unique postings{extra} (API calls used: {u.get('api_calls')})"
    if node == "evaluate_coverage":
        return f"Coverage check: {len(u.get('relevant_ids') or [])} relevant postings"
    if node == "broaden_search":
        step = (u.get("broadening") or [None])[0]
        return f"Broadening (retry {step.step}): {'; '.join(step.changes)}" if step else "Broadening search"
    if node == "prepare_analysis":
        return f"Selected {len(u.get('analysis_ids') or [])} postings for analysis"
    if node == "analyse_batch":
        b = (u.get("batch_results") or [None])[0]
        if b is None:
            return "Analysed a batch"
        return f"Batch {b.batch_id}: {len(b.signals)}/{len(b.posting_ids)} postings extracted" + ("" if b.ok else f" (FAILED: {b.error})")
    if node == "aggregate_analysis":
        st = u.get("stats")
        return (f"Merged batches: {st.n_with_signals} postings with signals, {len(st.facts)} facts computed") if st else "Merged batches"
    if node == "write_brief":
        b = u.get("brief")
        return f"Brief written: outlook {b.hiring_outlook.rating}, {len(b.insights)} insights" if b else "Brief written"
    if node == "save_memory":
        return "Saved preferences to long-term memory"
    return node


def save_run(out_dir: str | Path, brief: MarketBrief, markdown: str, transcript: list[str], raw_request: str) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "brief.json").write_text(brief.model_dump_json(indent=2), encoding="utf-8")
    (out / "brief.md").write_text(markdown, encoding="utf-8")
    qa = brief.run_notes.questions_asked
    lines = [
        f"# Run transcript: \"{raw_request}\"",
        f"*thread `{brief.run_notes.thread_id}` · {datetime.now(timezone.utc).isoformat(timespec='seconds')}*\n",
        "## Clarifying questions asked",
    ]
    lines += [f"- (round {q.round}) **Q:** {q.question}\n  **A:** {q.answer}" for q in qa] or ["- None: the request was clear, so the agent went straight through."]
    lines += ["", "## Node-by-node trace"] + [f"{i}. {t}" for i, t in enumerate(transcript, 1)]
    (out / "transcript.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "questions.json").write_text(json.dumps([q.model_dump() for q in qa], indent=2), encoding="utf-8")
    return [out / "brief.json", out / "brief.md", out / "transcript.md", out / "questions.json"]
