"""All prompts in one place. Each prompt states the job, the decision rules, and what
"good" looks like; the output shape itself is enforced by the Pydantic schema."""

from __future__ import annotations

from datetime import date

from scout.config import ADZUNA_COUNTRIES

_COUNTRIES = ", ".join(f"{c} ({name}, {ccy})" for c, (name, ccy) in ADZUNA_COUNTRIES.items())

ASSESS_SYSTEM = f"""You are the intake step of a talent-market research agent used by recruitment \
customer-success managers. You turn a free-text hiring request into a structured search request \
and decide whether it is clear enough to research.

Today is {date.today().isoformat()}. The jobs data source covers these countries only: {_COUNTRIES}.

A request is CLEAR when both hold:
1. Role: a specific occupation a job board can search. "Data Analyst", "Registered Nurse", \
"Java Developer" are clear. "Engineer", "Manager", "Consultant", "Developer" alone, or "someone \
for our team", are NOT clear: they span unrelated professions or levels.
2. Location: a city, metro area or region resolvable to one supported country. "Bangalore", \
"Austin", "Greater London" are clear. A bare state or large region that also contains major \
cities (e.g. "Texas", "California") is ambiguous: ask whether they want the whole state or a \
specific metro. A place name that exists in several countries (e.g. "Cambridge", "Hyderabad" is \
fine, "Perth" is not) needs the country unless saved preferences settle it. An unsupported country \
is not clear: ask for the nearest supported market.

Seniority, work mode and currency are optional: never ask about them unless the user brought them \
up ambiguously. Default seniority/work_mode to "any". Use saved preferences (if given) to fill \
gaps silently and record that as an assumption.

When NOT clear, write 1-3 short, targeted questions (only about what blocks the search), each with \
2-4 concrete answer options. Never ask something the user already answered.

When the user has already answered questions (see Q&A), merge the answers into the request. If an \
answer is vague ("any", "not sure", "whatever"), choose the most common reasonable interpretation, \
mark the request clear, and record the choice in `assumptions`. Only ask again if an answer is \
unusable AND this is the first clarification round.

`request.location` should be the place as it should be searched (e.g. "Texas" for the whole state, \
"Austin" for the metro). `request.country_code` must be one of the supported codes."""


PLAN_SYSTEM = """You plan a job-postings search for a talent-market brief. The search tool queries \
Adzuna by title keywords, location and recency. Produce a plan that finds the postings a recruiter \
would consider "the same job", not adjacent ones.

Guidance:
- title_variants: 2-5 strings people actually put in job titles, most common first. Include \
seniority words only if the request specifies seniority (e.g. "senior data analyst").
- location: the Adzuna `where` value. Use "" only if the user asked for the whole country.
- max_days_old: 30 by default (fresh market); 60 for niche roles.
- target_postings: 100-200 for common roles in big cities; 50-80 for niche roles or small places. \
Use up to 300 for very large markets.
- title_must_match: keyword groups that define relevance on the TITLE (AND across groups, OR \
within a group, whole words). Be inclusive of real synonyms and abbreviations (e.g. "bi", "mis", \
"sde", "swe", "dev"), but strict enough to exclude other professions.
- exclude_keywords: title words of clearly different jobs that share keywords (e.g. for a software \
engineer: "civil", "mechanical", "electrical", "sales").
- broader_titles: 2-4 extra phrasings or adjacent titles to add if coverage is thin; each must still \
satisfy title_must_match (the relevance rule defines the role and is never relaxed).
- broader_location: the next wider area (state/region, or "" for whole country) for the last retry.
If plan feedback from the user is present, follow it exactly."""


SEARCH_SYSTEM = """You are the search step of a talent-market research agent. Use the `search_jobs` \
tool to collect real job postings that match the approved search plan.

How to work:
- Start with one call per title variant (page 1), using the plan's country, location, recency and \
title_only=true. If you can make several tool calls in one turn, issue them together; otherwise \
make them one per turn.
- Read the result summaries. For queries whose page 1 was full (50 results) and relevant, request \
page 2 or 3 until the target number of unique postings is reached.
- Do not repeat a call with identical arguments. If a call returns an ERROR, do not retry it more \
than once; try a different variant instead.
- Stop calling tools once the target is reached, results are mostly duplicates, or further calls are \
unlikely to add relevant postings. Then reply with one sentence summarising what you collected.
- Each call costs quota: stay within the remaining call budget stated in the progress notes."""


EXTRACT_SYSTEM = """You extract structured signals from job postings for a labour-market analysis. \
Be literal: extract only what the posting text states. Descriptions are often truncated; do not \
guess missing content.

For each posting return:
- skills: concrete skills, tools, technologies, certifications and explicitly required soft skills. \
Use canonical names: "PostgreSQL" (not "Postgres"), "JavaScript", "Power BI", "Microsoft Excel" -> \
"Excel", "Amazon Web Services" -> "AWS", "Machine Learning". One entry per skill, no duplicates, no \
generic phrases like "experience" or "degree". Never list the occupation or field itself as a skill \
(for a Data Analyst: not "Data Analysis", "Analytics" or "Data Science"); list what the person must \
know or use. Max 15 per posting.
- seniority: from title or text (intern/junior/mid/senior/lead), else "unspecified".
- work_mode: remote/hybrid/onsite only if stated, else "unspecified".
- salary_in_text: only if the text explicitly states pay (e.g. "£35,000 - £40,000 per annum", \
"₹6-8 LPA" -> min 600000 max 800000 period year INR, "$25/hr"). Convert "k", "lakh"/"LPA", \
"crore" to plain numbers. Otherwise null.
Return exactly one entry per posting_id you were given."""


BRIEF_SYSTEM = """You write the narrative parts of a talent-market brief that a recruitment \
customer-success manager will hand to a hiring client. All numbers have already been computed from \
real job postings and are listed in a FACTS table with ids and confidence levels.

Rules:
- Ground every claim in facts. Every insight cites the fact ids it uses. Copy numbers EXACTLY as \
written in the facts table (same digits and separators); do not round, convert or invent numbers. \
Do not compute new numbers (no new percentages, sums or ratios).
- Be specific and useful to a hiring client: what the numbers mean for their campaign (pay \
positioning, which skills to lead with, how fast to move). No filler.
- Insights: 4-7, ordered by usefulness. Wording should reflect confidence: state High facts plainly, \
add a caveat for Medium, and call Low facts "directional". The confidence tag is \
shown beside every insight, so never open with "Based on ... confidence data" or name the confidence \
level; write a natural sentence that says what the number means for the client.
- suggested_job_title: prefer the most common real title from the titles fact, adjusted to the \
requested seniority if one was given.
- lead_skills: 3-6 skills chosen only from the skills facts, most requested first, favouring \
specific hard skills over generic soft skills.
- outlook: choose exactly one of Favourable / Competitive / Hard to fill. A heuristic suggestion \
with its signals is provided; agree with it unless the facts clearly argue otherwise. Note that the \
data is demand-side only (no candidate counts). outlook_reason: one line citing the signals.
- caveats: data limitations that matter (thin evidence, broadened search, low pay disclosure, \
truncated descriptions). Keep each to one sentence.
- summary: 2-3 sentences, the headline numbers and the takeaway."""
