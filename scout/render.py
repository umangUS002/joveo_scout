"""Deterministic Markdown rendering of a MarketBrief (no LLM involved)."""

from __future__ import annotations

from scout.analytics.salary import fmt_money
from scout.models import MarketBrief

_BADGE = {"High": "🟢 High", "Medium": "🟡 Medium", "Low": "⚪ Low"}
_OUTLOOK = {"Favourable": "🟢 Favourable", "Competitive": "🟠 Competitive", "Hard to fill": "🔴 Hard to fill"}


def _esc(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def render_markdown(b: MarketBrief, evidence_rows: int = 15) -> str:
    s = b.market_snapshot
    rec = b.recommendations
    n = b.run_notes
    out: list[str] = []
    out.append(f"# Talent Market Brief: {b.role}, {b.location}")
    out.append(f"*{b.country} · generated {n.generated_at} · {n.postings_analysed} postings analysed · source: {n.data_source}*\n")

    out.append("## Summary")
    out.append(b.summary + "\n")
    out.append(f"**Hiring outlook: {_OUTLOOK[b.hiring_outlook.rating]}**: {b.hiring_outlook.reason}\n")

    out.append("## Market snapshot")
    out.append("| Metric | Value |\n|---|---|")
    out.append(f"| Postings analysed (relevant / fetched) | {s['postings_analysed']} ({s['postings_relevant']} / {s['postings_fetched']}) |")
    if s.get("live_ads_largest_query"):
        out.append(f"| Live ads, largest single query (Adzuna count) | {s['live_ads_largest_query']:,} |")
    note = " (newest ads only; overstates freshness)" if s.get("newest_ads_only") else ""
    out.append(f"| Posted in the last 7 days | {s['posted_last_7_days']}{note} |")
    out.append(f"| Median posting age | {s['median_posting_age_days'] if s['median_posting_age_days'] is not None else 'n/a'} days |")
    out.append(f"| Distinct employers | {s['distinct_employers']} |")
    cur = s["pay_currency"]
    out.append(f"| Postings disclosing pay | {s['postings_with_pay']} ({round(100 * s['pay_disclosure_rate'])}%) |")
    out.append(f"| Median advertised pay (annual) | {fmt_money(s['pay_median'], cur)} |")
    out.append(f"| Middle 50% (annual) | {fmt_money(s['pay_p25'], cur)} to {fmt_money(s['pay_p75'], cur)} |")
    out.append(f"| Searched location | {s['searched_location']} |\n")

    out.append("## Insights")
    out.append("| # | Insight | Confidence | Postings behind it | Facts |\n|---|---|---|---|---|")
    for i, ins in enumerate(b.insights, 1):
        out.append(f"| {i} | {_esc(ins.statement)} | {_BADGE[ins.confidence]} | {ins.evidence_postings} | {', '.join(ins.fact_ids)} |")
    out.append("")

    out.append("## Recommendations")
    out.append(f"- **Job title:** {rec.job_title}. {rec.title_rationale}")
    if rec.salary_band:
        sb = rec.salary_band
        out.append(f"- **Salary band:** {fmt_money(sb.low, sb.currency)} to {fmt_money(sb.high, sb.currency)} per year "
                   f"({sb.basis}; confidence {_BADGE[sb.confidence]})")
    else:
        out.append(f"- **Salary band:** not recommended. {rec.salary_band_note}")
    out.append(f"- **Lead the JD with:** {', '.join(rec.lead_skills) if rec.lead_skills else 'n/a'}\n")

    if b.top_skills:
        out.append("## Most-requested skills")
        out.append("| Skill | Postings | Share | Variants merged |\n|---|---|---|---|")
        for sk in b.top_skills:
            out.append(f"| {_esc(sk.name)} | {sk.count} | {round(100 * sk.share)}% | {_esc(', '.join(sk.variants[:4]))} |")
        out.append("")
    if b.top_employers:
        out.append("## Top hiring employers")
        out.append("| Employer | Postings |\n|---|---|")
        out.extend(f"| {_esc(e.name)} | {e.count} |" for e in b.top_employers)
        out.append("")

    if b.caveats:
        out.append("## Caveats")
        out.extend(f"- {c}" for c in b.caveats)
        out.append("")

    out.append("## Run notes")
    if n.questions_asked:
        out.append("**Clarifying questions asked**")
        out.extend(f"- (round {q.round}) *{q.question}*: **{q.answer}**" for q in n.questions_asked)
    else:
        out.append("- No clarifying questions were needed: the request was clear.")
    if n.plan_feedback:
        out.append("**Search plan review**")
        out.extend(f"- {x}" for x in n.plan_feedback)
    p = n.search_plan
    out.append(f"- **Search plan:** titles {p.get('title_variants')}; location '{p.get('location') or 'whole country'}' "
               f"({p.get('country_code')}); last {p.get('max_days_old')} days; target {p.get('target_postings')} postings; "
               f"relevance rule {p.get('title_must_match')}")
    out.append(f"- **Postings:** {n.postings_fetched} unique fetched, {n.postings_relevant} relevant, "
               f"{n.postings_analysed} analysed · {n.api_calls} API calls")
    for step in n.broadening_steps:
        out.append(f"- **Broadened search (retry {step.step}):** {step.reason}; {'; '.join(step.changes)}")
    if n.assumptions:
        out.append("**Assumptions**")
        out.extend(f"- {a}" for a in n.assumptions)
    if n.warnings:
        out.append("**Warnings**")
        out.extend(f"- {w}" for w in n.warnings)
    if n.api_errors:
        out.append("**API errors (handled)**")
        out.extend(f"- {e}" for e in n.api_errors[:10])
    out.append(f"- **Confidence policy:** {n.confidence_policy}")
    out.append(f"- **Models:** {', '.join(f'{k}={v}' for k, v in n.models.items())} · thread `{n.thread_id}`\n")

    if b.evidence:
        out.append(f"## Evidence (first {min(evidence_rows, len(b.evidence))} of {len(b.evidence)} postings; all in the JSON)")
        out.append("| Posted | Title | Company | Location | Pay | Link |\n|---|---|---|---|---|---|")
        for e in b.evidence[:evidence_rows]:
            out.append(f"| {e.created or ''} | {_esc(e.title)} | {_esc(e.company)} | {_esc(e.location)} | {e.salary or ''} | [view]({e.url}) |")
    return "\n".join(out) + "\n"
