# Demo walkthrough script (about 3 minutes)

The plan: start a live run first. The agent pauses twice for you, then searches and analyses in the
background (2–4 minutes) while you walk through the code. You come back to the finished brief at the end.

Spoken text is about 430 words, which takes 3 minutes at a relaxed pace. Rehearse once with a timer.

## Before you record

1. Use a fresh Groq quota (record before any other runs that day).
2. Start the app locally: `streamlit run app.py`. Open it in the browser and leave it on the start page.
3. In VS Code, open these tabs **in this order** and zoom in (`Ctrl +`) so the code is readable:
   1. `scout/graph.py`
   2. `scout/state.py`
   3. `scout/nodes/intake.py`
   4. `scout/tools/jobs_tool.py`
   5. `scout/nodes/search.py`
   6. `scout/nodes/analysis.py`
   7. `scout/nodes/brief.py`
   8. `scout/llm.py`
4. Jump to a line with `Ctrl+G`. **Select** (highlight) the lines you talk about, so the viewer's eye follows you.
5. Backup: if the live run is still working when you return to the browser, say "it's still
   analysing, here's the saved run of the same request" and open `samples/02_ambiguous_engineer_texas/brief.md`.

## The script

### 1. Intro (0:00–0:12). Browser, start page

> "This is Talent Market Scout, a LangGraph agent that turns a hiring request into a market brief
> from live Adzuna job postings. One rule drives the design: **the LLM reads and writes, Python counts.**"

### 2. First pause: clarification (0:12–0:35). Browser

Type **`Engineer, Texas`** and click **Research market**. The questions appear in a few seconds. The model
writes the questions and options, so the wording varies: pick the closest option, or use the text box.

> "That request is ambiguous: which engineer, and where in Texas? So instead of guessing, the graph
> **pauses with `interrupt()`**. The checkpointer has saved the state." Choose **Software**, type
> **Austin**, click **Continue**. "My answers resume the same thread with **`Command(resume=...)`**."

### 3. Second pause: plan review (0:35–0:50). Browser

> "A second, optional pause: I can review the search plan. I'll tighten recency to 14 days and approve."

Change **Only postings from the last … days** to `14` and click **Approve & search**. Leave it running and switch to VS Code.

### 4. The graph (0:50–1:15). `scout/graph.py`

- **Lines 36–52** (`build_graph`: `StateGraph(ScoutState)` and the `add_node` calls):
  > "While it searches, here's the graph: one StateGraph over a typed state, with 14 nodes."
- **Line 57**, select it:
  > "Decision one, a conditional edge: is the request clear? If not, go to `clarify`; after the
  > answers, it loops back to re-assess."
- **Lines 64–68**:
  > "Decision two: are there enough relevant postings? If not, broaden the search, at most twice,
  > then proceed anyway and say so in the brief."
- **Line 71**:
  > "And analysis is a map-reduce: postings are fanned out to parallel batches."
- **Line 77** (`g.compile(checkpointer=..., store=...)`):
  > "It's compiled with a checkpointer, which makes the pauses possible, and a store for long-term memory."

### 5. State and reducers (1:15–1:30). `scout/state.py`

- **Lines 46–83** (`ScoutState`), scroll slowly:
  > "The state is typed and grouped by stage."
- Select **line 69** (`postings: Annotated[..., merge_postings]`), then **line 77** (`batch_results`):
  > "Reducers matter here. Postings use a de-duplicating reducer, and batch results append, so
  > parallel branches and retries never overwrite each other."

### 6. Human in the loop (1:30–1:45). `scout/nodes/intake.py`

- **Lines 160–180** (`clarify`), select the `interrupt({...})` call at **line 170**:
  > "This is the pause. On resume the node re-runs from the top and `interrupt` returns my answers,
  > so nothing with side effects happens before it. Clarifying is capped at two rounds; after that
  > the agent records assumptions instead of asking forever."

### 7. Tool calling and guardrails (1:45–2:05). `scout/tools/jobs_tool.py`, then `scout/nodes/search.py`

- `jobs_tool.py` **line 20** (`@tool(response_format="content_and_artifact")`):
  > "The jobs API is a LangChain tool bound to the model. The model decides the queries. The tool
  > returns a short summary to the model and the full postings to the state, so the conversation stays small."
- `search.py` **lines 138–141** (the `args.update(...)` guardrail):
  > "Guardrail: the model picks keywords and pages, but country, location and recency always come
  > from the plan I approved, so it can't quietly research a different market."

### 8. Parallel analysis (2:05–2:15). `scout/nodes/analysis.py`

- **Lines 54–70** (`route_to_batches`), select the `Send(...)` at **line 63**:
  > "One `Send` per batch of postings. A small, fast model extracts skills and pay from each batch in
  > parallel, and Python aggregates the counts."

### 9. Trustworthy output (2:15–2:35). `scout/nodes/brief.py`, then `scout/llm.py`

- `brief.py` **lines 69–95** (`_validator`), select **line 82** (`ungrounded_numbers(...)`):
  > "Every number in the brief must exist in a facts table that Python computed. This validator
  > rejects any insight with a number that isn't in the table, or that doesn't cite a fact."
- `llm.py` **lines 98–155** (`structured_call`): scroll to **line 120** (`for spec in specs`, the fallback model)
  and **line 148** (the re-ask message):
  > "Structured output is Pydantic. Invalid output is re-asked with the errors, then a fallback model
  > is tried, and if everything fails a deterministic template still produces the brief."

### 10. The result (2:35–2:55). Browser

Switch back; the brief should be ready.

- Outlook card and stat cards:
  > "Here's the brief: the hiring outlook, and stats computed from the postings."
- **Insights** tab:
  > "Each insight has a confidence level, the number of postings behind it, and the facts it cites."
- **Run notes** tab:
  > "And the run notes record the questions I answered and every assumption."
- **How it ran** tab (the graph diagram), briefly.

### 11. Close (2:55–3:05). Browser

> "Preferences are remembered across runs in a LangGraph Store, it's deployed on Streamlit Cloud,
> and 28 offline tests cover the pauses, retries, rate limits and outages. Thanks for watching."

## Key design decisions, if you're asked

| Decision | Why | Where |
|---|---|---|
| The LLM reads and writes, Python counts | Numbers can be checked against postings; no invented statistics | `scout/analytics/market.py`, `brief.py` `_validator` |
| Two pauses: clarify (required) and plan review (optional) | Ask instead of guessing; the human approves what gets researched | `intake.py` `clarify`, `planning.py` `review_plan` |
| The plan overrides the model's tool arguments | The model can't drift to another location or date range | `search.py` lines 138–141 |
| Tool returns a summary to the model, postings to state | Keeps the tool-calling conversation small with hundreds of postings | `jobs_tool.py` |
| Map-reduce with `Send` plus reducers | Parallel batches without race conditions | `analysis.py`, `state.py` |
| Bounded loops | At most 2 clarification rounds, 2 broadening retries, and a per-run API call budget | `config.py`, `route_after_coverage` |
| Re-ask, then fallback model, then deterministic template | A bad LLM answer degrades the brief instead of crashing the run | `llm.py` `structured_call`, `brief.py` |
| Confidence from a written policy | Low pay disclosure or few postings show up as Low, not hidden | `market.py` `CONFIDENCE_POLICY` |
| Three Groq models | A separate free quota per model; a fast model for bulk extraction | `config.py`, `.env.example` |
