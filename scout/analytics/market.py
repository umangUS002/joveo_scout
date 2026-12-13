"""Turns postings + LLM signals into market statistics and a table of citable facts.

Everything here is deterministic. The LLM never computes a number: it extracts per-posting
signals (skills, seniority, work mode, pay written in text), and this module counts them.
The brief writer may only cite facts from the table this module builds.

Confidence policy (also printed in every brief's run notes):
* Volume-type facts (counts, recency, employers, mixes):
    High >= 50 postings, Medium 15-49, Low < 15.
* Pay facts: High when >= 30 postings disclose pay AND the middle 50% is not wider than
  2x (p75/p25 <= 2); Medium when >= 10 disclose; Low otherwise. Capped at Medium when more
  than 25% of the pay figures had to be converted from hourly/daily/monthly.
* Skill facts: High when >= 40 postings were analysed and the skill appears in >= 10;
  Medium when >= 15 analysed and >= 4 mentions; Low otherwise. Capped at Medium if any
  analysis batch failed.
* If the search had to widen the location, every fact is capped at Medium because it
  describes a wider market than the one requested.
"""

from __future__ import annotations

import statistics
from collections import Counter
from datetime import datetime, timezone
from typing import Optional

from scout.analytics.salary import fmt_money, normalise_salary, percentile
from scout.analytics.skills import count_skills
from scout.models import (
    BatchResult,
    Confidence,
    CountStat,
    DemandStats,
    Fact,
    HiringRequest,
    MarketStats,
    Posting,
    SalaryStats,
)

CONFIDENCE_POLICY = (
    "Volume facts: High >= 50 postings, Medium 15-49, Low < 15. Pay: High if >= 30 postings "
    "disclose pay and p75/p25 <= 2, Medium if >= 10, else Low; capped at Medium if > 25% of pay "
    "figures were converted from non-annual periods. Skills: High if >= 40 postings analysed and "
    ">= 10 mentions, Medium if >= 15 analysed and >= 4 mentions, else Low; capped at Medium if an "
    "analysis batch failed. All facts capped at Medium when the location had to be broadened."
)

_ORDER = {"Low": 0, "Medium": 1, "High": 2}


def cap(conf: Confidence, ceiling: Confidence) -> Confidence:
    return conf if _ORDER[conf] <= _ORDER[ceiling] else ceiling


def volume_confidence(n: int) -> Confidence:
    return "High" if n >= 50 else "Medium" if n >= 15 else "Low"


def salary_confidence(n_disclosed: int, p25: Optional[float], p75: Optional[float], converted_share: float) -> Confidence:
    spread_ok = bool(p25 and p75 and p75 / p25 <= 2.0)
    conf: Confidence = "High" if n_disclosed >= 30 and spread_ok else "Medium" if n_disclosed >= 10 else "Low"
    return cap(conf, "Medium") if converted_share > 0.25 else conf


def skill_confidence(count: int, denominator: int, failed_batches: int) -> Confidence:
    if denominator >= 40 and count >= 10:
        conf: Confidence = "High"
    elif denominator >= 15 and count >= 4:
        conf = "Medium"
    else:
        conf = "Low"
    return cap(conf, "Medium") if failed_batches else conf


def _pct(part: int, whole: int) -> int:
    return round(100 * part / whole) if whole else 0


def _top(counter: Counter, total: int, n: int) -> list[CountStat]:
    return [CountStat(name=k, count=v, share=v / total if total else 0.0) for k, v in counter.most_common(n)]


def _title_key(title: str) -> str:
    return " ".join(w.capitalize() if w.islower() else w for w in title.split())


def build_market_stats(
    *,
    n_fetched: int,
    relevant: list[Posting],
    analysed: list[Posting],
    batch_results: list[BatchResult],
    request: HiringRequest,
    local_currency: str,
    total_available: Optional[int],
    location_broadened: bool,
    newest_only: bool = False,
    now: Optional[datetime] = None,
) -> MarketStats:
    now = now or datetime.now(timezone.utc)
    n = len(analysed)
    target_currency = (request.currency or local_currency).upper()

    signals = {s.posting_id: s for b in batch_results if b.ok for s in b.signals}
    analysed_ids = {p.id for p in analysed}
    signals = {k: v for k, v in signals.items() if k in analysed_ids}
    failed_batches = sum(1 for b in batch_results if not b.ok)
    n_sig = len(signals)
    global_cap: Confidence = "Medium" if location_broadened else "High"

    # ---- Demand ---------------------------------------------------------------------
    ages = []
    for p in analysed:
        if p.created:
            created = p.created if p.created.tzinfo else p.created.replace(tzinfo=timezone.utc)
            ages.append(max((now - created).total_seconds() / 86400, 0.0))
    employers = Counter(p.company for p in analysed if p.company and p.company.lower() != "unknown")
    titles = Counter(_title_key(p.title) for p in analysed)
    work_modes = Counter(s.work_mode for s in signals.values() if s.work_mode != "unspecified")
    seniorities = Counter(s.seniority for s in signals.values() if s.seniority != "unspecified")
    newest_only = newest_only or len(relevant) > n
    demand = DemandStats(
        newest_only=newest_only,
        n_fetched=n_fetched,
        n_relevant=len(relevant),
        n_analysed=n,
        total_available=total_available,
        posted_last_7d=sum(1 for a in ages if a <= 7),
        posted_last_30d=sum(1 for a in ages if a <= 30),
        median_age_days=round(statistics.median(ages), 1) if ages else None,
        distinct_employers=len(employers),
        top_employers=_top(employers, n, 8),
        top_titles=_top(titles, n, 8),
        work_mode_mix=_top(work_modes, sum(work_modes.values()), 4),
        seniority_mix=_top(seniorities, sum(seniorities.values()), 6),
    )

    # ---- Compensation -----------------------------------------------------------------
    reasons: Counter = Counter()
    normalised = []
    for p in analysed:
        mention = signals[p.id].salary_in_text if p.id in signals else None
        result, reason = normalise_salary(p, mention, local_currency, target_currency)
        reasons[reason] += 1
        if result:
            normalised.append(result)
    values = sorted(s.annual for s in normalised)
    n_conv = sum(1 for s in normalised if s.period_converted)
    salary = SalaryStats(
        currency=target_currency,
        n_postings=n,
        n_disclosed=len(values),
        disclosure_rate=len(values) / n if n else 0.0,
        n_predicted_excluded=reasons["predicted"],
        n_period_converted=n_conv,
        n_from_text=sum(1 for s in normalised if s.source == "text"),
        n_fx_converted=sum(1 for s in normalised if s.fx_converted),
        median=percentile(values, 0.5),
        p25=percentile(values, 0.25),
        p75=percentile(values, 0.75),
        minimum=values[0] if values else None,
        maximum=values[-1] if values else None,
    )
    if reasons["inconsistent"] or reasons["implausible"]:
        salary.notes.append(
            f"{reasons['inconsistent'] + reasons['implausible']} pay figures dropped as inconsistent or implausible."
        )
    if salary.n_fx_converted:
        salary.notes.append(f"{salary.n_fx_converted} pay figures converted to {target_currency} at approximate fixed rates.")
    if n_conv:
        salary.notes.append(f"{n_conv} pay figures converted from hourly/daily/monthly to annual.")

    # ---- Skills ----------------------------------------------------------------------
    skills = count_skills(signals.values(), denominator=n_sig, role=request.role)

    # ---- Facts -------------------------------------------------------------------------
    facts: list[Fact] = []

    def add(fid, category, label, value, n_postings, conf, basis):
        facts.append(Fact(id=fid, category=category, label=label, value=value,
                          n_postings=n_postings, confidence=cap(conf, global_cap), basis=basis))

    vol = volume_confidence(n)
    add("D1", "demand", "Postings analysed",
        f"{n} relevant postings analysed ({len(relevant)} relevant of {n_fetched} unique postings fetched)",
        n, vol, f"{n} postings")
    if total_available:
        add("D2", "demand", "Live ads (largest single query)",
            f"Adzuna reports {total_available:,} live ads for the largest single search query",
            total_available, "Medium",
            "Adzuna's own match count; includes loosely matching ads, so never rated High")
    if ages:
        recency = (f"{demand.posted_last_7d} of {n} postings ({_pct(demand.posted_last_7d, n)}%) were posted in the "
                   f"last 7 days; median posting age {demand.median_age_days} days")
        if newest_only:
            recency = (f"Among the newest matching ads collected (not the whole market), {recency}. "
                       "This overstates how fresh the market is")
        add("D3", "demand", "Recency", recency, n, "Low" if newest_only else vol,
            f"{len(ages)} postings with a date")
    if employers:
        top = ", ".join(f"{e.name} ({e.count})" for e in demand.top_employers[:5])
        conf = vol if demand.distinct_employers >= 5 else "Low"
        add("D4", "demand", "Top hiring employers", f"Top employers by postings: {top}", n, conf,
            f"{demand.distinct_employers} distinct employers")
        top5 = sum(e.count for e in demand.top_employers[:5])
        add("D5", "demand", "Employer concentration",
            f"{demand.distinct_employers} distinct employers; the top 5 account for {_pct(top5, n)}% of postings",
            n, conf, "employer names as posted")
    if demand.top_titles:
        tt = ", ".join(f"{t.name} ({t.count})" for t in demand.top_titles[:4])
        add("T1", "titles", "Most common posting titles", f"Most common titles: {tt}", n, vol, "exact titles")

    add("C1", "compensation", "Pay disclosure",
        f"{salary.n_disclosed} of {n} postings ({_pct(salary.n_disclosed, n)}%) disclose usable pay"
        + (f"; {salary.n_predicted_excluded} Adzuna-estimated salaries were excluded" if salary.n_predicted_excluded else ""),
        n, vol, "employer-stated pay only")
    if values:
        conv_share = n_conv / len(values)
        sconf = salary_confidence(len(values), salary.p25, salary.p75, conv_share)
        add("C2", "compensation", "Advertised pay (annual)",
            f"Median advertised pay {fmt_money(salary.median, target_currency)} per year; middle 50% "
            f"{fmt_money(salary.p25, target_currency)} to {fmt_money(salary.p75, target_currency)}",
            len(values), sconf, f"{len(values)} postings with pay, {n_conv} period-converted")
        add("C3", "compensation", "Full advertised range",
            f"Advertised pay ranges from {fmt_money(salary.minimum, target_currency)} to "
            f"{fmt_money(salary.maximum, target_currency)} per year",
            len(values), cap(sconf, "Medium"), "min/max are sensitive to outliers")

    for i, sk in enumerate(skills[:10], start=1):
        add(f"S{i}", "skills", f"Skill: {sk.name}",
            f"{sk.name} is requested in {sk.count} of {n_sig} postings ({_pct(sk.count, n_sig)}%)",
            sk.count, skill_confidence(sk.count, n_sig, failed_batches),
            f"counted once per posting; variants merged: {', '.join(sk.variants[:4])}")

    known_modes = sum(work_modes.values())
    if known_modes:
        mix = ", ".join(f"{m.name} {_pct(m.count, known_modes)}%" for m in demand.work_mode_mix)
        add("M1", "mix", "Work mode", f"Where stated ({known_modes} of {n_sig} postings), work mode is {mix}",
            known_modes, volume_confidence(known_modes), "only postings that state a work mode")
    known_sen = sum(seniorities.values())
    if known_sen:
        mix = ", ".join(f"{m.name} {_pct(m.count, known_sen)}%" for m in demand.seniority_mix)
        add("M2", "mix", "Seniority", f"Where stated ({known_sen} of {n_sig} postings), seniority is {mix}",
            known_sen, volume_confidence(known_sen), "seniority read from title/description")

    # ---- Outlook signals (demand-side only: we have no candidate-supply data) -----------
    fresh_share = demand.posted_last_7d / n if n else 0.0
    score, reasons_txt = 0, []
    volume_ref = total_available or len(relevant)
    if volume_ref >= 1000:
        score += 2; reasons_txt.append(f"high ad volume ({volume_ref:,})")
    elif volume_ref >= 200:
        score += 1; reasons_txt.append(f"moderate ad volume ({volume_ref:,})")
    else:
        reasons_txt.append(f"low ad volume ({volume_ref:,})")
    if fresh_share >= 0.35 and not newest_only:
        score += 1; reasons_txt.append(f"{_pct(demand.posted_last_7d, n)}% of ads posted in the last week")
    if demand.distinct_employers >= 30:
        score += 1; reasons_txt.append(f"{demand.distinct_employers} employers competing")
    if request.seniority in ("senior", "lead"):
        score += 1; reasons_txt.append(f"{request.seniority}-level profile")
    heuristic = "Hard to fill" if score >= 4 else "Competitive" if score >= 2 else "Favourable"

    signals_out = {
        "ad_volume": f"{volume_ref:,}",
        "share_posted_last_7d": "not reliable: only the newest ads were collected" if newest_only
        else f"{_pct(demand.posted_last_7d, n)}%",
        "distinct_employers": str(demand.distinct_employers),
        "pay_disclosure": f"{_pct(salary.n_disclosed, n)}%",
        "requested_seniority": request.seniority,
        "heuristic_score": f"{score} (0-1 Favourable, 2-3 Competitive, 4+ Hard to fill)",
    }
    return MarketStats(
        demand=demand,
        salary=salary,
        skills=skills,
        n_with_signals=n_sig,
        failed_batches=failed_batches,
        facts=facts,
        outlook_signals=signals_out,
        heuristic_outlook=heuristic,
        heuristic_reason="; ".join(reasons_txt),
    )
