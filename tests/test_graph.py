"""End-to-end graph runs against the fake LLM and mock Adzuna (no network, no keys)."""

from __future__ import annotations

import uuid

from langgraph.types import Command

from scout import config as scout_config
from scout.graph import build_graph, make_checkpointer, make_store
from scout.models import MarketBrief
from tests.conftest import AdzunaMock, Script


def _run(app, payload, cfg):
    """Stream until the graph finishes or pauses; return the interrupt payload or None."""
    for chunk in app.stream(payload, cfg, stream_mode="updates"):
        if "__interrupt__" in chunk:
            return chunk["__interrupt__"][0].value
    return None


def _cfg(**extra):
    return {"configurable": {"thread_id": str(uuid.uuid4()), "user_id": "tester", **extra}}


def test_clear_request_goes_straight_through(harness):
    harness(Script())
    app = build_graph(make_checkpointer())
    cfg = _cfg()
    assert _run(app, {"raw_request": "Data Analyst, Bangalore"}, cfg) is None

    state = app.get_state(cfg).values
    brief: MarketBrief = state["brief"]
    assert brief.run_notes.questions_asked == []
    assert brief.run_notes.postings_analysed == 100
    assert brief.insights and all(i.evidence_postings > 0 for i in brief.insights)
    # Pay excludes Adzuna-predicted salaries and is reported as one annual figure.
    assert brief.market_snapshot["pay_currency"] == "INR"
    assert brief.recommendations.salary_band is not None
    # Postgres + PostgreSQL merged into one skill, counted once per posting.
    names = [s.name for s in brief.top_skills]
    assert "PostgreSQL" in names and "Postgres" not in names
    assert "# Talent Market Brief" in state["brief_markdown"]
    MarketBrief.model_validate_json(brief.model_dump_json())  # JSON round-trips


def test_ambiguous_request_pauses_and_resumes(harness):
    script = Script(role="Software Engineer", location="Austin", country="us", ambiguous=True)
    harness(script)
    app = build_graph(make_checkpointer())
    cfg = _cfg()

    pause = _run(app, {"raw_request": "Engineer, Texas"}, cfg)
    assert pause["type"] == "clarification"
    assert [q["id"] for q in pause["questions"]] == ["q1", "q2"]
    assert app.get_state(cfg).next == ("clarify",)

    assert _run(app, Command(resume={"q1": "Software", "q2": "Austin"}), cfg) is None
    brief = app.get_state(cfg).values["brief"]
    assert [qa.answer for qa in brief.run_notes.questions_asked] == ["Software", "Austin"]
    assert brief.role == "Software Engineer"


def test_large_market_is_batched_in_parallel(harness):
    script = Script(titles=["Data Analyst", "Data Analyst II", "Data Analyst III", "Data Analyst IV", "Data Analyst V"])
    harness(script)
    app = build_graph(make_checkpointer())
    cfg = _cfg()
    _run(app, {"raw_request": "Data Analyst, Bangalore"}, cfg)
    state = app.get_state(cfg).values
    assert len(state["analysis_ids"]) > 200
    assert len(state["batch_results"]) == -(-len(state["analysis_ids"]) // 40)
    assert state["brief"].run_notes.postings_analysed > 200
    # On Groq, batches alternate between two models so each model's per-minute quota is used.
    s = scout_config.get_settings()
    assert {r.model for r in state["batch_results"]} == {s.llm_fast_model, s.llm_model}


def test_thin_results_broaden_twice_then_continue(harness):
    harness(Script(), AdzunaMock(per_page=4, pages=1))
    app = build_graph(make_checkpointer())
    cfg = _cfg()
    _run(app, {"raw_request": "Data Analyst, Bangalore"}, cfg)
    state = app.get_state(cfg).values
    assert state["search_round"] == 2
    assert len(state["broadening"]) == 2
    assert any("directional" in w for w in state["brief"].run_notes.warnings)
    assert state["brief"].run_notes.postings_analysed > 0


def test_api_outage_does_not_crash(harness):
    harness(Script(), AdzunaMock(always_fail=True))
    app = build_graph(make_checkpointer())
    cfg = _cfg()
    _run(app, {"raw_request": "Data Analyst, Bangalore"}, cfg)
    brief = app.get_state(cfg).values["brief"]
    assert brief.run_notes.postings_analysed == 0
    assert brief.run_notes.api_errors
    assert brief.recommendations.salary_band is None


def test_rate_limit_is_retried(harness):
    mock = harness(Script(), AdzunaMock(fail_first_with_429=True))
    app = build_graph(make_checkpointer())
    cfg = _cfg()
    _run(app, {"raw_request": "Data Analyst, Bangalore"}, cfg)
    brief = app.get_state(cfg).values["brief"]
    assert mock.requests[0].url.path == mock.requests[1].url.path  # same call retried
    assert not brief.run_notes.api_errors


def test_plan_review_pause_accepts_edits(harness):
    harness(Script())
    app = build_graph(make_checkpointer())
    cfg = _cfg(plan_approval=True)
    pause = _run(app, {"raw_request": "Data Analyst, Bangalore"}, cfg)
    assert pause["type"] == "plan_review"
    _run(app, Command(resume={"action": "edit", "plan": {"max_days_old": 14}}), cfg)
    state = app.get_state(cfg).values
    assert state["plan"].max_days_old == 14
    assert any("max_days_old" in x for x in state["brief"].run_notes.plan_feedback)


def test_plan_review_feedback_replans(harness):
    script = Script()
    harness(script)
    app = build_graph(make_checkpointer())
    cfg = _cfg(plan_approval=True)
    _run(app, {"raw_request": "Data Analyst, Bangalore"}, cfg)
    second = _run(app, Command(resume="also search for MIS analyst"), cfg)
    assert second["type"] == "plan_review" and second["review"] == 2
    assert _run(app, Command(resume="approve"), cfg) is None
    assert script.calls["SearchPlan"] == 2


def test_long_term_memory_persists_currency(harness, tmp_path):
    harness(Script())
    store_path = str(tmp_path / "mem.sqlite")
    app = build_graph(make_checkpointer(), make_store(store_path))
    cfg = _cfg()
    _run(app, {"raw_request": "Data Analyst, Bangalore, pay in USD"}, cfg)
    # The fake LLM ignores currency, so write it the way a real run would and re-run.
    store = make_store(store_path)
    prefs = store.get(("users", "tester"), "preferences").value
    assert prefs["country_code"] == "in"
    store.put(("users", "tester"), "preferences", {**prefs, "currency": "USD"})

    app2 = build_graph(make_checkpointer(), make_store(store_path))  # a fresh process, same store
    cfg2 = _cfg()
    _run(app2, {"raw_request": "Data Analyst, Bangalore"}, cfg2)
    state = app2.get_state(cfg2).values
    assert state["preferences"]["currency"] == "USD"
    assert state["brief"].market_snapshot["pay_currency"] == "USD"
    assert any("saved preference" in a for a in state["brief"].run_notes.assumptions)


def test_cli_scripted_answers_and_saved_outputs(harness, tmp_path):
    from scout import cli

    harness(Script(role="Software Engineer", location="Austin", country="us", ambiguous=True))
    out = tmp_path / "run"
    code = cli.main(["Engineer, Texas", "--answer", "Software", "--answer", "Austin",
                     "--review-plan", "--auto-approve", "--out", str(out), "--quiet"])
    assert code == 0
    assert {p.name for p in out.iterdir()} == {"brief.json", "brief.md", "transcript.md", "questions.json"}
    transcript = (out / "transcript.md").read_text(encoding="utf-8")
    assert "Which kind of engineer?" in transcript and "PAUSED (interrupt)" in transcript


def test_search_area_comes_from_plan_and_exclusions_are_not_sent_to_the_api(harness):
    mock = harness(Script())
    app = build_graph(make_checkpointer())
    _run(app, {"raw_request": "Data Analyst, Bangalore"}, _cfg())
    for request in mock.requests:
        assert request.url.params["where"] == "Bangalore"
        assert "what_exclude" not in request.url.params  # it would filter on the whole ad text


def test_recency_is_flagged_when_only_the_newest_ads_were_collected(harness):
    harness(Script())  # the mock reports far more matching ads than it returns
    app = build_graph(make_checkpointer())
    cfg = _cfg()
    _run(app, {"raw_request": "Data Analyst, Bangalore"}, cfg)
    state = app.get_state(cfg).values
    d3 = next(f for f in state["stats"].facts if f.id == "D3")
    assert d3.confidence == "Low" and "newest" in d3.value
    assert "posted in the last week" not in state["stats"].heuristic_reason
    assert any("newest" in w for w in state["brief"].run_notes.warnings)
