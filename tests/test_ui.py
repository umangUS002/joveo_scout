"""Smoke test of the Streamlit UI through the full ambiguous flow (fake LLM, mock API)."""

from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

from tests.conftest import Script


def _button(at, label):
    return next(b for b in at.button if b.label == label)


def test_ui_clarify_plan_review_and_brief(harness):
    harness(Script(role="Software Engineer", location="Austin", country="us", ambiguous=True))
    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=60)
    at.run()
    assert not at.exception
    next(t for t in at.text_input if t.label == "Hiring request").input("Engineer, Texas")
    _button(at, "Research market").click().run()
    assert not at.exception
    assert any("check something" in w.value for w in at.warning)  # clarification form shown
    at.text_input(key="t_q1").input("Software")
    at.radio(key="r_q1").set_value("Other…")
    at.radio(key="r_q2").set_value("Austin")
    _button(at, "Continue").click().run()   # resumes, then pauses for plan review
    assert not at.exception
    assert any("Review the search plan" in i.value for i in at.info)
    _button(at, "Approve & search").click().run()
    assert not at.exception
    assert any("Hiring outlook" in m.value for m in at.markdown)


def test_ui_resumes_a_run_that_stopped_with_an_error(harness, monkeypatch):
    harness(Script())
    from scout.analytics import market
    from scout.nodes import analysis

    def boom(**_):
        raise RuntimeError("simulated crash")

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=60)
    at.run()
    monkeypatch.setattr(analysis, "build_market_stats", boom)
    _button(at, "Data Analyst, Bangalore").click().run()
    _button(at, "Approve & search").click().run()
    assert any("simulated crash" in e.value for e in at.error)
    monkeypatch.setattr(analysis, "build_market_stats", market.build_market_stats)
    _button(at, "▶ Resume run").click().run()
    assert not at.exception
    assert any("Hiring outlook" in m.value for m in at.markdown)
