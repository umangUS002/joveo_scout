# Demo walkthrough script (2–3 minutes)

Record the screen with the repo open in your editor and the web UI running (`streamlit run app.py`).
Before recording, run both sample requests once so Adzuna responses are cached (fast, no quota surprises).

| Time | Show | Say (roughly) |
|---|---|---|
| 0:00–0:15 | README top | "Talent Market Scout turns a hiring request into an evidence-backed market brief, using Groq-hosted gpt-oss models and live Adzuna postings. One rule drives the design: the LLM reads and writes, Python counts." |
| 0:15–0:45 | `scout/graph.py` (docstring diagram + edges) | "It's one StateGraph with 14 nodes. Here are the two required decisions as conditional edges: `route_after_assess` (clarify or skip) and `route_after_coverage` (enough, broaden at most twice, or proceed). Search is a real tool-calling loop, and analysis is a map-reduce with `Send`." |
| 0:45–1:00 | `scout/state.py` | "The state is grouped by stage. Logs use append reducers, and postings use a dedupe reducer, so parallel batches and retries never clobber each other." |
| 1:00–1:35 | UI: type `Engineer, Texas` | "The request is ambiguous, so the graph calls `interrupt()` and pauses. The checkpointer saved the state. I answer, and the UI resumes the same thread with `Command(resume=...)`. Then a second, optional pause: I can approve or edit the search plan." Edit max days and approve. |
| 1:35–1:55 | Live trace in the status box | "The model chooses which `search_jobs` calls to make. The tool returns a short summary to the model and the full postings to state. Then batches are analysed in parallel." |
| 1:55–2:30 | Brief tabs: Insights, Recommendations, Run notes | "Every insight cites fact ids, with a confidence and the number of postings behind it. A grounding check rejects any number not in the facts table. The salary band is computed, not generated, and excludes Adzuna's estimated salaries. Run notes list the questions asked, the assumptions and any broadening." |
| 2:30–2:50 | `scout/nodes/brief.py` `_validator` + tests folder | "Malformed output is re-asked with the errors, then falls back to another model. Twenty-seven offline tests run the whole graph, including the pauses, rate limits, outages and more than 200 postings." |
| 2:50–3:00 | Settings menu → "Remembered for this workspace" | "Finally, a LangGraph Store remembers preferences like currency across runs. Thanks!" |
