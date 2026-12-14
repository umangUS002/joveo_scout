# Talent Market Scout

A human-in-the-loop AI agent, built with **LangGraph** and **LangChain**, that turns a hiring request such as *"Data Analyst, Bangalore"* into an **evidence-backed talent market brief**: how many jobs are open, what they pay, which skills employers want, and how hard the role will be to hire.

It asks when the request is ambiguous ("Engineer, Texas" → *which kind of engineer? whole state or one city?*), lets you approve or edit the search plan, gathers **live postings from the Adzuna API through LLM tool calling**, analyses them in **parallel batches**, and writes a brief in **JSON and Markdown**. Every number in the brief can be traced to the postings it came from.

> **Design principle: the LLM reads and writes; Python counts.** Models make the judgement calls: interpreting the request, planning, choosing searches, extracting skills from text, and writing the narrative. Every statistic is computed deterministically and given an id in a *facts table*. The brief writer may only cite facts by id, and a grounding check rejects any number it cannot trace.

---

## Contents
[Features](#features) · [Architecture](#architecture) · [Human-in-the-loop](#human-in-the-loop) · [How numbers stay honest](#how-numbers-stay-honest) · [Edge cases](#edge-cases) · [Setup](#setup) · [Run](#run) · [Deploy](#deploy-the-web-app) · [Configuration](#configuration) · [Project layout](#project-layout) · [Known limitations](#known-limitations)

## Features

| Requirement | How it is met | Where |
|---|---|---|
| LangGraph `StateGraph` with a typed state | `ScoutState` TypedDict, with fields grouped by stage and reducers for logs and dedupe | [`scout/state.py`](scout/state.py), [`scout/graph.py`](scout/graph.py) |
| Pause with `interrupt()` and resume with `Command(resume=...)` | `clarify` node; CLI and web UI resume on the same `thread_id` | [`scout/nodes/intake.py`](scout/nodes/intake.py) |
| Checkpointer | `InMemorySaver` with a serializer allow-list for the state's Pydantic models | [`scout/graph.py`](scout/graph.py) |
| Conditional edges for both decisions | `route_after_assess` (clarify or skip), `route_after_coverage` (enough / broaden / proceed) | [`scout/nodes/intake.py`](scout/nodes/intake.py), [`scout/nodes/search.py`](scout/nodes/search.py) |
| Jobs API as a `@tool` bound to the model | `search_jobs` (`content_and_artifact`), bound with `bind_tools`; the model picks queries and pages | [`scout/tools/jobs_tool.py`](scout/tools/jobs_tool.py) |
| Structured output with Pydantic | every LLM step uses `with_structured_output(..., method="json_schema")` | [`scout/models.py`](scout/models.py), [`scout/llm.py`](scout/llm.py) |
| ➕ Web UI that handles the pauses | Streamlit app with clarification and plan-review forms, live node trace, charts, downloads | [`app.py`](app.py) |
| ➕ Second pause: approve or edit the plan | `review_plan` node: approve, edit fields, or give feedback to re-plan | [`scout/nodes/planning.py`](scout/nodes/planning.py) |
| ➕ Parallel batch analysis with `Send` | `route_to_batches` fans out one `Send` per batch; `aggregate_analysis` fans in | [`scout/nodes/analysis.py`](scout/nodes/analysis.py) |
| ➕ Retries and a fallback model | re-ask with the validation errors, then switch to the fallback model; the search model uses `with_fallbacks` | [`scout/llm.py`](scout/llm.py) |
| ➕ Runs on a free LLM tier | Groq `gpt-oss` models by default, with token caps, smaller batches and a `max_concurrency` limit that keep runs inside the free tier; any LangChain provider works | [`scout/config.py`](scout/config.py) |
| ⭐ Long-term memory with a LangGraph `Store` | `SqliteStore` remembers currency, usual country and recent searches across runs | [`scout/nodes/intake.py`](scout/nodes/intake.py), [`scout/nodes/brief.py`](scout/nodes/brief.py) |
| ➕ Tests | 28 offline tests: unit tests plus end-to-end graph, CLI and UI runs with a fake LLM and a mock API | [`tests/`](tests) |

## Architecture

```mermaid
flowchart TD
    S([START]) --> LM[load_memory<br/><i>Store: saved prefs</i>]
    LM --> AR[assess_request<br/><i>LLM: parse + clear?</i>]
    AR -- ask --> CL[[clarify<br/>⏸ interrupt #1]]
    CL -- "Command(resume=answers)" --> AR
    AR -- clear --> PS[plan_search<br/><i>LLM: SearchPlan</i>]
    PS --> RP[[review_plan<br/>⏸ interrupt #2, optional]]
    RP -- revise --> PS
    RP -- approved --> SA[search_agent<br/><i>LLM + bound @tool</i>]
    SA -- tool calls --> RT[run_search_tools<br/><i>Adzuna, dedupe, budget</i>]
    RT -- continue --> SA
    RT -- done --> EC{evaluate_coverage<br/>enough relevant?}
    SA -- done --> EC
    EC -- "too few (≤2×)" --> BS[broaden_search<br/><i>recency → phrasing → area</i>]
    BS --> SA
    EC -- "enough / retries used" --> PA[prepare_analysis]
    PA == "Send × N (parallel)" ==> AB[analyse_batch<br/><i>fast LLM: skills, seniority,<br/>work mode, pay in text</i>]
    AB --> AG[aggregate_analysis<br/><i>deterministic stats + facts</i>]
    PA -. no postings .-> AG
    AG --> WB[write_brief<br/><i>LLM narrative + grounding check</i>]
    WB --> SM[save_memory<br/><i>Store</i>]
    SM --> E([END])
    classDef pause fill:#fff4d6,stroke:#e0a100;
    classDef decide fill:#e9e5ff,stroke:#5b4bd6;
    class CL,RP pause;
    class EC decide;
```

The auto-generated diagram of the compiled graph is in [`docs/graph.md`](docs/graph.md); the web UI also renders it on its *Graph* tab.

### State, field by field ([`scout/state.py`](scout/state.py))

| Stage | Field | Type / reducer | Purpose |
|---|---|---|---|
| Intake | `raw_request` | `str` | The user's words, verbatim |
| | `preferences` | `dict` | Long-term memory loaded from the Store |
| | `request` | `HiringRequest` | Normalised role, location, Adzuna country, seniority, work mode, currency |
| Clarify | `assessment` | `ClarityAssessment` | Latest verdict: clear?, ambiguities, 1–3 questions |
| | `clarify_rounds` | `int` | Pauses so far (capped at 2) |
| | `clarifications` | `list[QAPair]` · **append** | Every question asked and the answer given (goes to run notes) |
| | `assumptions` | `list[str]` · **append** | Gaps the agent filled itself (goes to run notes) |
| Plan | `plan` | `SearchPlan` | Title variants, location, recency, target, **relevance rule**, broadening options |
| | `plan_status`, `plan_reviews`, `plan_feedback` | | Plan-review loop state and the user's edits |
| Search | `search_messages` | `list[AnyMessage]` · **add_messages** | The tool-calling conversation (summaries only, kept small) |
| | `search_round`, `search_steps` | `int` | Broaden retries used (0–2); model turns in this round |
| | `postings` | `list[Posting]` · **dedupe reducer** | Unique postings, by Adzuna id and by title+company+location fingerprint |
| | `api_calls`, `fetch_log` | `int`, `list` · **append** | Budget used; every call with status, counts and errors |
| | `broadening`, `relevant_ids` | | What was widened and why; postings that pass the relevance rule |
| Analysis | `analysis_ids` | `list[str]` | Relevant postings selected (most recent first, ≤ 400) |
| | `batch_results` | `list[BatchResult]` · **append** | One entry per parallel batch; the reducer lets the branches merge safely |
| | `stats` | `MarketStats` | Deterministic numbers plus the citable facts table |
| Output | `brief`, `brief_markdown` | `MarketBrief`, `str` | The final deliverable |
| | `warnings` | `list[str]` · **append** | Everything the brief must disclose |

**Why this shape:** the two required decisions are conditional edges whose routing functions read the state and nothing else, so they are easy to explain and test ([`tests/test_analytics.py`](tests/test_analytics.py)). Loops (clarify, plan review, the tool calls, broadening) have hard caps in the state, so no run can spin forever. Append-only fields use reducers, so parallel `Send` branches and repeated loops never overwrite each other.

### The two routing decisions
1. **Request clear?** The `assess_request` LLM judges specificity using explicit rules: "Engineer" spans professions, and "Texas" could mean the state or a metro. Deterministic guardrails sit on top (role and location required, country must be one Adzuna covers). The router sends ambiguous requests to `clarify`. After 2 rounds it proceeds with stated assumptions rather than asking forever.
2. **Enough postings?** `evaluate_coverage` applies the plan's title relevance rule. The router compares relevant postings with `min(25, target)`. If there are too few, `broaden_search` widens one step at a time (step 1: recency ×2 up to 90 days, extra phrasings, full-text matching; step 2: wider area or radius). After 2 retries it continues, and the brief says the evidence is thin.

### Tool calling
`search_jobs` is a LangChain `@tool` with `response_format="content_and_artifact"`. The **model** sees a compact summary (count, a sample of titles, total matches, budget left) and decides which title variants, pages and filters to request. The **graph** stores the full postings from the artifact in state. This keeps the conversation small even with 400 postings. The graph enforces the API budget, and every `tool_use` gets a matching result (a "skipped" result if the budget is spent), so the message history stays valid. If the model makes no tool calls, the plan's queries run directly, so the run still completes.

## Human-in-the-loop

| Pause | When | What the user sees | How it resumes |
|---|---|---|---|
| **#1 Clarify** (`clarify`) | Role or location ambiguous, or the country is unsupported | 1–3 targeted questions, each with clickable options | `Command(resume={"q1": "...", "q2": "..."})` → back to `assess_request`, which merges the answers. A vague answer ("any") is resolved with a recorded assumption. A second round happens only if an answer is unusable. |
| **#2 Plan review** (`review_plan`, optional) | `plan_approval: true` in the run config (on by default in the web UI, `--review-plan` in the CLI) | Title variants, location, recency, target, relevance rule | `Command(resume="approve")`, or `{"action": "edit", "plan": {...}}` (validated against `SearchPlan`), or `{"action": "revise", "feedback": "..."}`, which loops back to `plan_search` |

`interrupt()` saves the state through the checkpointer and returns control to the caller with a typed payload (`{"type": "clarification", ...}` or `{"type": "plan_review", ...}`). On resume, LangGraph re-runs the paused node from the top and `interrupt()` returns the answer, so nothing with side effects happens before it. The CLI and the UI both loop on *stream → hit an interrupt → collect input → stream `Command(resume=...)` on the same `thread_id`*.

## How numbers stay honest

1. **Extraction (LLM, fast model, parallel):** for each posting, the model returns skills, seniority, work mode and any pay written in the text. Hallucinated posting ids are rejected; missing ones trigger a re-ask.
2. **Computation (Python):** [`scout/analytics/`](scout/analytics)
   - **Skills:** canonical names come from the prompt, then a normalised key and an alias table merge variants (*Postgres / PostgreSQL / psql → PostgreSQL*). Each skill is counted **once per posting**.
   - **Pay:** Adzuna's *predicted* salaries (`salary_is_predicted=1`) are **excluded**, because they are estimates, not employer-stated pay. Pay written in the description is used when the API has none. The period is inferred per currency (e.g. £14.50 → hourly, ₹45,000 → monthly) and **annualised**. Ranges wider than 5× or implausible values are dropped. The brief reports the median, the middle 50% (p25–p75) and the disclosure rate in one currency per year (fixed approximate FX rates if you ask for another currency, which the brief discloses).
   - **Demand:** relevant counts, the live-ad count Adzuna reports, recency (posted in the last 7 days, median age), top employers and their concentration, and work-mode and seniority mix.
3. **Facts table:** each number becomes a fact with an id (`D1`, `C2`, `S3`, …), the number of postings behind it, and a **confidence** from fixed thresholds:

| Fact type | High | Medium | Low |
|---|---|---|---|
| Volume (counts, recency, employers, mixes) | ≥ 50 postings | 15–49 | < 15 |
| Pay | ≥ 30 postings with pay **and** p75/p25 ≤ 2 | ≥ 10 with pay | < 10 |
| Skill | ≥ 40 analysed **and** ≥ 10 mentions | ≥ 15 analysed and ≥ 4 mentions | otherwise |
| Caps | Pay capped at Medium if > 25% of figures were period-converted; skills capped at Medium if a batch failed; **everything** capped at Medium if the location was widened | | |

   *Why these thresholds:* below about 15 postings one employer's ads can dominate. Around 50, shares are stable to within a few points. Pay distributions are wide, so High also needs a reasonably tight middle 50%.

4. **Brief writing (LLM, structured):** the model receives the facts table and returns `BriefDraft`: a summary, insights citing fact ids, a title, lead skills and an outlook. A **grounding check** rejects any number that is not in the facts table, any fact id that does not exist, and any lead skill that was never counted, then asks again with the errors. Anything still failing is dropped and logged. Insight confidence is the *weakest* confidence among the facts it cites. The **salary band is computed, not generated:** p25–p75, or median–p75 when the outlook is *Hard to fill*.
5. **Outlook:** a transparent heuristic scores ad volume, freshness, the number of competing employers and the requested seniority. The LLM picks Favourable, Competitive or Hard to fill with a one-line reason and may override the heuristic only with a stated reason. Both are recorded.

The JSON brief includes an `evidence` list with every analysed posting (id, title, company, date, pay, link), plus run notes (questions and answers, plan, API calls, broadening steps, assumptions, warnings, confidence policy, models and thread id).

## Edge cases

| Case | Handling | Test |
|---|---|---|
| More than 200 postings | The most recent ones analysed (400 by default, 120 on Groq's free tier) in batches fanned out in parallel with `Send`, then merged deterministically | `test_large_market_is_batched_in_parallel` |
| Niche role or small location | Up to 2 broadening retries, then proceed; confidence drops and the brief warns that evidence is thin | `test_thin_results_broaden_twice_then_continue` |
| Vague request or vague answer | Clarify (≤ 3 questions, ≤ 2 rounds); vague answers resolved with recorded assumptions | `test_ambiguous_request_pauses_and_resumes` |
| Hourly vs annual pay, missing pay, estimated pay | Period inference and annualisation, text fallback, predicted pay excluded, inconsistent ranges dropped, disclosure rate reported, band withheld if fewer than 5 postings disclose pay | `test_salary_normalisation_rules` |
| Rate limits, timeouts, 5xx | Client-side throttle, exponential backoff honouring `Retry-After`, a per-run call budget, a disk cache, and errors returned to the model as text instead of raised | `test_rate_limit_is_retried`, `test_api_outage_does_not_crash` |
| Malformed or ungrounded LLM output | Schema-constrained output, a validation-error re-ask, a fallback model, then a deterministic fallback (plan, narrative) | `test_grounding_check_flags_invented_numbers` |
| Duplicate postings | Dedupe reducer by id and by title+company+location fingerprint | `test_dedupe_reducer_by_id_and_fingerprint` |
| Unsupported country | The intake rules ask for a supported market; after the cap, falls back to the saved country with an assumption | — |

## Setup

Requires Python 3.11+.

```bash
git clone <this repo> && cd <repo>
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # then fill in the three keys below
```

| Key | Where to get it |
|---|---|
| `GROQ_API_KEY` | Free at [console.groq.com/keys](https://console.groq.com/keys) |
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | Free at [developer.adzuna.com](https://developer.adzuna.com/signup) |

### LLM provider: Groq (free tier)
Default models, one per job:

| Role | Model | Used for |
|---|---|---|
| main | `groq:openai/gpt-oss-120b` | assessment, planning, tool-calling search, brief |
| fast | `groq:openai/gpt-oss-20b` | per-posting extraction in parallel batches |
| fallback | `groq:qwen/qwen3.8-27b` | when a model errors, runs out of quota, or returns invalid output |

All three support tool use and JSON-schema output on Groq. **Groq's free limits are per model, so three different models means three separate daily token pools,** and the fallback still has quota when the others run out. Qwen is a Groq *preview* model that can be withdrawn at short notice; if that happens, set `LLM_FALLBACK_MODEL=groq:openai/gpt-oss-20b`.

Groq's free tier allows roughly **30 requests and 8K tokens per minute, and 200K tokens per day, per model** (check your own limits at [console.groq.com/settings/limits](https://console.groq.com/settings/limits)). When `LLM_MODEL` is a Groq model, the defaults shrink to fit:

| Setting | Groq default | Why |
|---|---|---|
| `MAX_POSTINGS_ANALYSED` | 120 | keeps one run to about 60K tokens on the extraction model |
| `ANALYSIS_BATCH_SIZE` / `DESCRIPTION_CHARS` | 10 / 600 | each request stays well under the 8K tokens-per-minute limit |
| `LLM_MAX_CONCURRENCY` | 2 | LangGraph's `max_concurrency` caps the parallel `Send` batches |
| `LLM_MAX_TOKENS` / `LLM_FAST_MAX_TOKENS` | 4000 / 3000 | caps output, including gpt-oss reasoning tokens |
| `MAX_SEARCH_STEPS_PER_ROUND` | 6 | gpt-oss makes one tool call per turn |
| `LLM_TPM_LIMIT` | 7000 | client-side tokens-per-minute pacing per model; Groq counts input + `max_tokens`, so parallel batches queue instead of failing with 429 |
| `ANALYSIS_SPREAD_MODELS` | on | batches alternate between the fast and main models, using two per-minute quotas instead of one |
| retries | 6 | if a 429 still happens, Groq sends `retry-after` and the client waits and retries |

Groq's strict JSON mode does not allow optional fields, so the agent uses best-effort `json_schema`: Pydantic validates every response, and invalid output is re-asked and then sent to the fallback model. Expect a run to take about 2–4 minutes on the free tier.

**Other providers:** Claude works with `LLM_MODEL=anthropic:claude-opus-5-5`, `LLM_FAST_MODEL=anthropic:claude-haiku-5-5` and `ANTHROPIC_API_KEY` (larger batches switch on automatically). Any other LangChain chat provider works once its package is installed.

## Run

**Web UI** (handles both pauses, with a live trace, charts and downloads):
```bash
streamlit run app.py
```

**CLI**:
```bash
python -m scout "Data Analyst, Bangalore"                       # clear: goes straight through
python -m scout "Engineer, Texas"                               # ambiguous: asks you in the terminal
python -m scout "Engineer, Texas" --review-plan                  # also pause to approve/edit the plan
python -m scout "Engineer, Texas" --answer "Software engineer" --answer "Austin"   # scripted answers
python -m scout "Data Analyst, Bangalore" --out samples/01_clear_data_analyst_bangalore
```

**Tests** (offline: fake LLM and mock Adzuna; every node, router, reducer, interrupt and the Store run for real):
```bash
pytest
```

**Sample runs** live in [`samples/`](samples). Regenerate them with the commands in [`samples/README.md`](samples/README.md).

## Deploy the web app

[Streamlit Community Cloud](https://share.streamlit.io) (free): create an app from this repo with main file `app.py`. Under *Settings → Secrets*, add:
```toml
GROQ_API_KEY = "..."
ADZUNA_APP_ID = "..."
ADZUNA_APP_KEY = "..."
APP_ACCESS_CODE = "pick-a-code"   # optional: protects your free quotas
```
The app copies secrets into environment variables at start-up. Memory and checkpoints are per container (in-memory checkpointer, SQLite store on the container disk), so they reset when the app restarts.

## Configuration

All settings are environment variables ([`scout/config.py`](scout/config.py), [`.env.example`](.env.example)), with Groq-sized defaults when the main model is on Groq: models, effort and token caps, `LLM_MAX_CONCURRENCY`, `MIN_RELEVANT_POSTINGS` (25), `MAX_BROADEN_RETRIES` (2), `MAX_CLARIFY_ROUNDS` (2), `MAX_POSTINGS_ANALYSED` (120 on Groq / 400), `ANALYSIS_BATCH_SIZE` (10 / 40), `ADZUNA_MAX_CALLS_PER_RUN` (20), `ADZUNA_MIN_INTERVAL_S` (2.5), `ADZUNA_CACHE_TTL_S` (6 h).

## Project layout

```
scout/
  graph.py            graph assembly, checkpointer, Store
  state.py            typed state + reducers (dedupe, append)
  models.py           Pydantic schemas: LLM outputs, records, the brief
  prompts.py          all prompts
  llm.py              model tiers, structured_call (validate → re-ask → fallback)
  nodes/              intake (memory, assess, clarify) · planning · search · analysis · brief
  tools/              Adzuna client (throttle, retry, cache) · search_jobs @tool
  analytics/          salary normalisation · skill canonicalisation · stats, facts, confidence
  render.py           deterministic Markdown renderer
  runner.py, cli.py   progress lines, saving runs, CLI
app.py                Streamlit UI
tests/                28 offline tests (unit + end-to-end graph/CLI/UI)
samples/              two real runs (clear + ambiguous)
docs/                 write-up, demo script, auto-generated graph
```

## Known limitations

- **Newest ads first.** When more ads match than are collected, recency figures describe the newest slice only. The brief says so, rates that fact Low and leaves it out of the outlook.
- **Demand-side only.** Adzuna shows job ads, not candidates, so *Hard to fill* is inferred from competition and freshness, not from talent supply. The brief says so.
- **Truncated descriptions.** Adzuna returns only a snippet of each description (per its docs), so skill counts understate requirements listed further down. Shares are best read as *relative* demand.
- **Pay disclosure varies by market.** Many markets (India in particular) disclose pay in a minority of ads, and Adzuna's estimated salaries are deliberately excluded, so the pay band may be Medium or Low confidence or withheld.
- **Period inference is heuristic.** An INR monthly figure above ₹100,000 is read as annual, for example. The thresholds are documented in [`salary.py`](scout/analytics/salary.py), and converted figures cap confidence at Medium.
- **The relevance rule is title-based.** It is precise but can miss unusual titles. Broadening never relaxes it, by design.
- **FX rates are fixed approximations,** used only when you ask for a currency other than the market's own.
- **Adzuna parameters:** `title_only`, `max_days_old`, `distance` and `sort_by=date` follow Adzuna's interactive API reference. `what` is always sent as well, so a search is never unfiltered.
- **Groq free-tier quota:** about 200K tokens per model per day (spread across three models) allows a limited number of full runs a day, and a run that hits the cap falls back (another model, then a deterministic narrative) and says so in its warnings. On the free tier, only the 120 most recent relevant postings are analysed.
- **Persistence:** the checkpointer is in memory (as the brief allows), so a paused run resumes only within the same process. Swapping in `SqliteSaver` would make pauses survive restarts.

See the one-page [write-up](docs/WRITEUP.md) for design reasoning and an honest list of failure modes.
