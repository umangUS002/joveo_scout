# Talent Market Scout: design write-up

## Architecture
The agent is one LangGraph `StateGraph` with 14 nodes in five stages: **intake → clarify → plan → search → analyse → brief**. The governing rule is *the LLM reads and writes; Python counts*. Models make the judgement calls: whether a request is clear, which titles to search, which tool calls to make, which skills a posting asks for, and the narrative. Every number is computed deterministically and stored as a **fact with an id, a posting count and a confidence**. The brief writer can only cite facts, and a grounding check rejects any number it cannot trace back to the table. That is how "every number traces back to real postings" holds by construction rather than by prompting alone.

The **state** (`ScoutState`, a TypedDict) is grouped by stage. Append-only fields (Q&A, fetch log, batch results, warnings) use `operator.add` reducers so loops and parallel branches never overwrite each other. `postings` uses a custom **dedupe reducer** that matches by Adzuna id and by a title+company+location fingerprint, so duplicates are impossible wherever new postings come from. Loop counters (clarify rounds, search steps, broaden rounds, API calls) live in the state, so every cap is visible and testable.

Both required decisions are **conditional edges** with pure routing functions. `route_after_assess` chooses ask or clear. `route_after_coverage` chooses enough, broaden (at most 2×) or proceed anyway. Search is a real **tool-calling loop** inside the graph (`search_agent ⇄ run_search_tools`): the model chooses queries and pages, while the graph enforces the call budget and answers every tool call. `@tool(response_format="content_and_artifact")` gives the model a short summary and puts the full postings in state, so the context stays small at 400 postings. Analysis is a **map-reduce**: `Send` fans out batches to a cheaper model in parallel, and `aggregate_analysis` fans in. The LLMs run on **Groq's free tier** (`gpt-oss-120b` for reasoning, `gpt-oss-20b` for extraction, `qwen3.8-27b` as the fallback: Groq's limits are per model, so three models give three quota pools), so the defaults are sized to its limits: small batches, `max_concurrency=2`, output caps that include reasoning tokens, and retries that honour `retry-after`. Any LangChain provider can be swapped in through one environment variable.

## Human-in-the-loop
**Pause 1, clarify.** `assess_request` returns a `ClarityAssessment`. If the role is ambiguous ("Engineer") or the location is ("Texas": the state or a metro?), the router sends the run to `clarify`, which calls `interrupt()` with 1–3 questions and suggested options. The checkpointer saves the state, and the CLI or UI resumes the **same `thread_id`** with `Command(resume={...})`. The node re-runs, `interrupt()` returns the answers, and they are appended to `clarifications` before going back to `assess_request` to merge. Vague answers are resolved with recorded assumptions, and after 2 rounds the agent proceeds rather than nagging.
**Pause 2, plan review (optional).** The user can approve the plan, edit fields (validated by Pydantic), or give free-text feedback, which loops back to `plan_search`.
Long-term memory is a `SqliteStore` that remembers currency and usual country per user, so "Cambridge" or the pay currency need no question next time.

## Failure modes (honest)
- **Outlook is demand-side only.** No candidate-supply data exists in job ads, so *Hard to fill* is inferred from ad volume, freshness and competing employers. It is a reasoned guess, labelled as such.
- **Skill counts are lower bounds.** Adzuna returns only a description snippet, so skills listed late in an ad are missed. The relative ranking is more trustworthy than absolute shares.
- **Pay is thin in some markets.** Excluding Adzuna's *predicted* salaries is correct but often leaves a minority of ads with pay, especially in India. Period inference (hourly, monthly or annual from the amount) is heuristic and can misread unusual figures. These figures cap confidence and the brief discloses them.
- **The relevance rule can be too strict or too loose.** The LLM writes the title rule. A poor rule (e.g. missing "SDE" for software engineers) under-counts, and broadening never relaxes it. The plan-review pause exists partly to catch this.
- **Ambiguity judgement is a model call.** It can over-ask ("Hyderabad") or under-ask. The prompt has explicit rules and examples, but it is not perfect.
- **Free-tier quota:** Groq's free tier allows about 200K tokens per model per day, so only a few full runs fit in a day, and only the 120 most recent relevant postings are analysed. When a quota runs out the agent degrades to the fallback model and then a deterministic narrative, and says so.
- **Persistence:** the in-memory checkpointer means a paused run only resumes within the same process, and a Streamlit restart loses it.

## What's next
1. **Supply-side signal:** add candidate data (a CV database or LinkedIn talent insights) or proxy signals (repost rate, time-to-fill from ad lifetimes via Adzuna's history endpoint) to make the outlook evidence-based.
2. **Full descriptions** through a licensed feed, so skill extraction sees the whole ad.
3. **Evaluation set:** 30 requests with hand-labelled clarity and relevance, scored on question precision, relevance-filter accuracy and grounding pass rate, to tune prompts against numbers rather than impressions.
4. **Durable runs:** `SqliteSaver`/`PostgresSaver` so pauses survive restarts, plus LangSmith tracing.
5. **Benchmarks over time:** compare against last month's run (stored in the Store) to show whether pay and demand are trending up or down.
