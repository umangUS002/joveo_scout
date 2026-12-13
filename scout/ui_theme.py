"""Look and feel for the web UI: CSS plus small HTML builders.

Job titles, company names and model text are untrusted, so every value is HTML-escaped.
"""

from __future__ import annotations

from html import escape

from scout.analytics.salary import fmt_money
from scout.models import MarketBrief

CSS = """
<style>
.block-container {max-width: 1120px; padding-top: 2.2rem;}
[data-testid="stSidebar"] {border-right: 1px solid #E6E5F2;}
.hero {background: linear-gradient(120deg,#1E1B4B 0%,#4F46E5 62%,#9333EA 100%); color:#fff;
       border-radius:18px; padding:30px 34px; margin-bottom:18px; box-shadow:0 12px 30px rgba(79,70,229,.25);}
.hero.compact {padding:14px 24px;} .hero.compact h1 {font-size:1.25rem; margin:0;}
.hero h1 {color:#fff; font-size:2rem; margin:0 0 6px; padding:0;}
.hero p {margin:0; opacity:.88; max-width:720px;}
.hero .chips {margin-top:16px; display:flex; gap:8px; flex-wrap:wrap;}
.hero .chips span {background:rgba(255,255,255,.16); border-radius:99px; padding:4px 12px; font-size:.8rem;}
.steps {display:grid; grid-template-columns:repeat(4,1fr); gap:12px; margin:22px 0 6px;}
.card {background:#fff; border:1px solid #E6E5F2; border-radius:14px; padding:16px 18px;
       box-shadow:0 2px 8px rgba(28,27,51,.04);}
.card b {display:block; margin-bottom:4px;}
.muted {color:#6B6A85; font-size:.85rem;}
.outlook {border-radius:16px; padding:18px 22px; margin:8px 0 16px; border:1px solid; border-left-width:8px;}
.outlook .rating {font-size:1.6rem; font-weight:700; line-height:1.25;}
.favourable {background:#ECFDF3; border-color:#16A34A; color:#14532D;}
.competitive {background:#FFF7ED; border-color:#EA7A0C; color:#7C2D12;}
.hard {background:#FEF2F2; border-color:#DC2626; color:#7F1D1D;}
.kpis {display:grid; grid-template-columns:repeat(5,1fr); gap:12px; margin:14px 0 18px;}
.kpi .value {font-size:1.45rem; font-weight:700; color:#312E81; line-height:1.3;}
.insight {margin-bottom:10px;}
.pill {display:inline-block; border-radius:99px; padding:2px 10px; font-size:.74rem; font-weight:600; margin-right:8px;}
.High {background:#DCFCE7; color:#166534;} .Medium {background:#FEF3C7; color:#854D0E;}
.Low {background:#E9E9F2; color:#4B4A66;}
.skill {display:inline-block; background:#EEF2FF; color:#3730A3; border:1px solid #C7D2FE; border-radius:99px;
        padding:5px 14px; margin:4px 6px 0 0; font-weight:600; font-size:.88rem;}
.band {height:12px; border-radius:99px; background:#E6E5F2; position:relative; margin:16px 0 8px;}
.band i {position:absolute; top:0; bottom:0; border-radius:99px; background:#4F46E5;}
.band em {position:absolute; top:-4px; width:4px; height:20px; border-radius:2px; background:#1C1B33;}
.ends {display:flex; justify-content:space-between;}
@media (max-width: 800px) {.kpis, .steps {grid-template-columns:repeat(2,1fr);}}
</style>
"""

_OUTLOOK_CLASS = {"Favourable": "favourable", "Competitive": "competitive", "Hard to fill": "hard"}


def hero(compact: bool = False) -> str:
    if compact:
        return '<div class="hero compact"><h1>🧭 Talent Market Scout</h1></div>'
    chips = "".join(f"<span>{c}</span>" for c in ("Live Adzuna postings", "LangGraph agent",
                                                  "Human in the loop", "Every number traceable"))
    return ('<div class="hero"><h1>🧭 Talent Market Scout</h1><p>Turn a hiring request into an evidence-backed '
            "market brief: open jobs, pay, in-demand skills and how hard the role will be to fill.</p>"
            f'<div class="chips">{chips}</div></div>')


def how_it_works() -> str:
    steps = [("1 · Ask", "Unclear request? The agent asks before it searches."),
             ("2 · Plan", "Review and edit the search plan."),
             ("3 · Gather", "The model searches live postings and removes duplicates."),
             ("4 · Brief", "Numbers are computed from postings, then explained.")]
    return '<div class="steps">' + "".join(
        f'<div class="card"><b>{t}</b><span class="muted">{d}</span></div>' for t, d in steps) + "</div>"


def outlook_banner(b: MarketBrief) -> str:
    o = b.hiring_outlook
    return (f'<div class="outlook {_OUTLOOK_CLASS[o.rating]}"><div class="muted">Hiring outlook · '
            f"{escape(b.role)} in {escape(b.location)}, {escape(b.country)}</div>"
            f'<div class="rating">{escape(o.rating)}</div>{escape(o.reason)}</div>')


def kpis(b: MarketBrief) -> str:
    s = b.market_snapshot
    median = fmt_money(s["pay_median"], s["pay_currency"]) if s["pay_median"] else "n/a"
    items = [("Postings analysed", s["postings_analysed"], f"of {s['postings_fetched']} fetched"),
             ("New this week", s["posted_last_7_days"],
              "of the newest ads only" if s.get("newest_ads_only") else "posted in last 7 days"),
             ("Employers", s["distinct_employers"], "distinct"),
             ("Median pay / year", median, f"{s['postings_with_pay']} postings state pay"),
             ("Pay disclosed", f"{round(100 * s['pay_disclosure_rate'])}%", "of postings")]
    return '<div class="kpis">' + "".join(
        f'<div class="card kpi"><span class="muted">{k}</span><div class="value">{escape(str(v))}</div>'
        f'<span class="muted">{escape(sub)}</span></div>' for k, v, sub in items) + "</div>"


def insight_cards(b: MarketBrief) -> str:
    return "".join(
        f'<div class="card insight"><span class="pill {i.confidence}">{i.confidence} confidence</span>'
        f'<span class="muted">{i.evidence_postings} postings · facts {escape(", ".join(i.fact_ids))}</span>'
        f"<div>{escape(i.statement)}</div></div>" for i in b.insights)


def salary_card(b: MarketBrief) -> str:
    r = b.recommendations
    sb = r.salary_band
    if not sb:
        return f'<div class="card insight"><b>Salary band</b>Not recommended. {escape(r.salary_band_note or "")}</div>'
    median = b.market_snapshot.get("pay_median") or (sb.low + sb.high) / 2
    lo, hi = min(sb.low, median) * 0.8, max(sb.high, median) * 1.2
    pos = lambda v: 100 * (v - lo) / (hi - lo)  # noqa: E731
    return (f'<div class="card insight"><b>Recommended salary band (per year)</b>'
            f'<span class="pill {sb.confidence}">{sb.confidence} confidence</span>'
            f'<span class="muted">{escape(sb.basis)}</span>'
            f'<div class="band"><i style="left:{pos(sb.low):.1f}%;width:{pos(sb.high) - pos(sb.low):.1f}%"></i>'
            f'<em style="left:{pos(median):.1f}%" title="median"></em></div>'
            f'<div class="ends"><b>{fmt_money(sb.low, sb.currency)}</b>'
            f'<span class="muted">median {fmt_money(median, sb.currency)}</span>'
            f"<b>{fmt_money(sb.high, sb.currency)}</b></div></div>")


def title_and_skills_card(b: MarketBrief) -> str:
    r = b.recommendations
    skills = "".join(f'<span class="skill">{escape(x)}</span>' for x in r.lead_skills) or "n/a"
    return (f'<div class="card insight"><span class="muted">Suggested job title</span><b>{escape(r.job_title)}</b>'
            f'<span class="muted">{escape(r.title_rationale)}</span></div>'
            f'<div class="card insight"><b>Lead the job description with</b>{skills}</div>')
