"""Unit tests for the deterministic parts: salary, skills, dedupe, relevance, routing, grounding."""

from __future__ import annotations

from scout.analytics.market import salary_confidence, skill_confidence, volume_confidence
from scout.analytics.salary import infer_period, normalise_salary, percentile, round_pay
from scout.analytics.skills import count_skills
from scout.config import get_settings
from scout.models import Fact, Posting, PostingSignals, SalaryMention, SearchPlan
from scout.nodes.brief import allowed_numbers, ungrounded_numbers
from scout.nodes.search import is_relevant, route_after_coverage
from scout.state import merge_postings


def _p(pid, title="Data Analyst", company="Acme", **kw):
    return Posting(id=pid, title=title, company=company, location="Bangalore", **kw)


def _plan(**kw):
    base = dict(title_variants=["data analyst"], location="Bangalore", country_code="in",
                title_must_match=[["data", "bi", "business intelligence"], ["analyst"]],
                exclude_keywords=["intern"], rationale="")
    return SearchPlan(**{**base, **kw})


def test_period_inference_by_currency():
    assert infer_period(14.5, "GBP") == "hour"
    assert infer_period(45000, "INR") == "month"
    assert infer_period(1_200_000, "INR") == "year"
    assert infer_period(95000, "USD") == "year"


def test_salary_normalisation_rules():
    hourly = _p("1", salary_min=20, salary_max=30)
    s, why = normalise_salary(hourly, None, "USD", "USD")
    assert why == "ok" and s.annual == 25 * 2080 and s.period_converted

    predicted = _p("2", salary_min=50000, salary_max=60000, salary_is_predicted=True)
    assert normalise_salary(predicted, None, "USD", "USD") == (None, "predicted")

    text = SalaryMention(min=600000, max=800000, currency="INR", period="year")
    s, why = normalise_salary(_p("3"), text, "INR", "INR")
    assert why == "ok" and s.annual == 700000 and s.source == "text"

    assert normalise_salary(_p("4", salary_min=10000, salary_max=900000), None, "USD", "USD")[1] == "inconsistent"
    assert normalise_salary(_p("5"), None, "USD", "USD") == (None, "missing")

    s, _ = normalise_salary(_p("6", salary_min=1_000_000, salary_max=1_000_000), None, "INR", "USD")
    assert s.fx_converted and 10_000 < s.annual < 14_000


def test_percentile_and_rounding():
    assert percentile([1, 2, 3, 4], 0.5) == 2.5
    assert percentile([], 0.5) is None
    assert round_pay(1_234_567) == 1_230_000
    assert round_pay(87_450) == 87_500


def test_skills_merge_variants_and_count_once_per_posting():
    sigs = [
        PostingSignals(posting_id="a", skills=["Postgres", "PostgreSQL", "SQL"]),
        PostingSignals(posting_id="b", skills=["postgresql", "MS Excel", "communication skills"]),
        PostingSignals(posting_id="c", skills=["psql", "Excel", "experience"]),
    ]
    stats = {s.name: s for s in count_skills(sigs, denominator=3)}
    assert stats["PostgreSQL"].count == 3          # 3 postings, not 4 mentions
    assert stats["Excel"].count == 2
    assert "Communication" in stats
    assert all("experience" not in k.lower() for k in stats)


def test_dedupe_reducer_by_id_and_fingerprint():
    merged = merge_postings([_p("1")], [_p("1"), _p("2"), _p("3", title="Data  Analyst")])
    assert [p.id for p in merged] == ["1"]  # "2" and "3" are the same job as "1" (same title/company/location)
    merged = merge_postings(merged, [_p("4", company="Other")])
    assert [p.id for p in merged] == ["1", "4"]


def test_relevance_rule():
    plan = _plan()
    assert is_relevant("Senior Data Analyst", plan)
    assert is_relevant("BI Analyst - Retail", plan)
    assert not is_relevant("Data Engineer", plan)
    assert not is_relevant("Data Analyst Intern", plan)
    assert not is_relevant("Mobile Analyst", plan)  # 'bi' must be a whole word


def test_coverage_routing():
    s = get_settings()
    plan = _plan(target_postings=150)
    many = [str(i) for i in range(s.min_relevant_postings)]
    assert route_after_coverage({"plan": plan, "relevant_ids": many, "search_round": 0}) == "enough"
    assert route_after_coverage({"plan": plan, "relevant_ids": ["1"], "search_round": 0, "api_calls": 0}) == "broaden"
    assert route_after_coverage({"plan": plan, "relevant_ids": ["1"], "search_round": 2}) == "proceed_anyway"
    assert route_after_coverage({"plan": plan, "relevant_ids": ["1"], "search_round": 0,
                                 "api_calls": s.api_max_calls_per_run}) == "proceed_anyway"


def test_confidence_thresholds():
    assert volume_confidence(50) == "High" and volume_confidence(15) == "Medium" and volume_confidence(14) == "Low"
    assert salary_confidence(40, 100, 180, 0.0) == "High"
    assert salary_confidence(40, 100, 250, 0.0) == "Medium"       # wide spread
    assert salary_confidence(40, 100, 180, 0.5) == "Medium"       # mostly converted periods
    assert salary_confidence(5, 100, 120, 0.0) == "Low"
    assert skill_confidence(12, 60, 0) == "High" and skill_confidence(12, 60, 1) == "Medium"


def test_grounding_check_flags_invented_numbers():
    facts = [Fact(id="C2", category="compensation", label="", value="Median advertised pay INR 1,230,000 per year",
                  n_postings=42, confidence="High", basis="")]
    allowed = allowed_numbers(facts)
    assert ungrounded_numbers("Median pay is INR 1,230,000 across 42 postings in 2026", allowed) == []
    assert ungrounded_numbers("Pay grew 17% to 1,400,000", allowed) == ["17", "1,400,000"]


def test_role_echoes_are_not_skills_and_inline_fact_ids_are_removed():
    from scout.analytics.skills import count_skills
    from scout.nodes.brief import strip_fact_ids

    sigs = [PostingSignals(posting_id="a", skills=["BI Analyst", "Data analysis", "SQL"])]
    assert [s.name for s in count_skills(sigs, 1, role="Data Analyst")] == ["SQL"]
    assert strip_fact_ids("68 postings (D1), 35% recent (D3, C2).") == "68 postings, 35% recent."
