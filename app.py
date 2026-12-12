"""Streamlit web UI for the Talent Market Scout agent.

    streamlit run app.py

The UI is a thin client over the same compiled graph the CLI uses. It streams node
updates, and when the graph pauses (interrupt) it renders a form; submitting the form
resumes the same thread with Command(resume=...).
"""

from __future__ import annotations

import json
import os
import uuid

import streamlit as st

# Streamlit Community Cloud passes secrets via st.secrets; expose them as env vars
# before the agent reads its settings.
try:
    for _k, _v in st.secrets.items():
        if isinstance(_v, (str, int, float)):
            os.environ.setdefault(_k, str(_v))
except Exception:
    pass

import altair as alt  # noqa: E402
import pandas as pd  # noqa: E402
import streamlit.components.v1 as components  # noqa: E402
from langgraph.types import Command  # noqa: E402

from scout.analytics.salary import fmt_money  # noqa: E402
from scout.config import get_settings, preflight  # noqa: E402
from scout.graph import make_app  # noqa: E402
from scout.runner import describe_update, run_config  # noqa: E402

st.set_page_config(page_title="Talent Market Scout", page_icon="🧭", layout="wide")

CONF_ICON = {"High": "🟢", "Medium": "🟡", "Low": "⚪"}
OUTLOOK_COLOR = {"Favourable": "green", "Competitive": "orange", "Hard to fill": "red"}
EXAMPLES = ["Data Analyst, Bangalore", "Engineer, Texas", "Registered Nurse, Manchester", "Senior Java Developer, Berlin"]


@st.cache_resource
def get_app():
    return make_app()


def _init_state():
    ss = st.session_state
    ss.setdefault("thread_id", None)
    ss.setdefault("pending", None)
    ss.setdefault("trace", [])
    ss.setdefault("done", False)
    ss.setdefault("request", "")


def _config() -> dict:
    ss = st.session_state
    return run_config(ss.thread_id, ss.get("user_id", "default"), ss.get("plan_approval", True))


def advance(payload) -> None:
    """Run the graph until it finishes or pauses, streaming progress into a status box."""
    ss = st.session_state
    ss.pending = None
    with st.status("Agent working…", expanded=True) as status:
        try:
            for chunk in get_app().stream(payload, _config(), stream_mode="updates"):
                for node, update in chunk.items():
                    if node == "__interrupt__":
                        ss.pending = update[0].value
                        continue
                    line = describe_update(node, update)
                    ss.trace.append((node, line))
                    status.write(f"✅ **{node}**: {line}")
        except Exception as exc:  # surface, don't crash the UI
            status.update(label="Run failed", state="error")
            st.exception(exc)
            return
        if ss.pending:
            status.update(label="Paused: waiting for your input", state="running", expanded=False)
        else:
            ss.done = True
            status.update(label="Brief ready", state="complete", expanded=False)


# ---------------------------------------------------------------------------------- forms
def clarification_form(p: dict) -> None:
    st.warning(f"**I need to check something before searching** (round {p['round']}).  \n"
               + ("  \n".join(f"• {a}" for a in p.get("ambiguities") or [])))
    with st.form("clarify"):
        answers = {}
        for q in p["questions"]:
            st.markdown(f"**{q['question']}**  \n<small>{q.get('why', '')}</small>", unsafe_allow_html=True)
            opts = q.get("options") or []
            choice = st.radio("Pick one", opts + ["Other…"], key=f"r_{q['id']}", horizontal=True,
                              label_visibility="collapsed") if opts else "Other…"
            other = st.text_input("Your answer", key=f"t_{q['id']}", placeholder="Type an answer",
                                  label_visibility="collapsed" if opts else "visible")
            answers[q["id"]] = other.strip() if choice == "Other…" else choice
        if st.form_submit_button("Continue", type="primary"):
            advance(Command(resume=answers))
            st.rerun()


def plan_form(p: dict) -> None:
    plan = p["plan"]
    st.info(f"**Review the search plan** (review {p['review']}). {plan.get('rationale', '')}")
    with st.form("plan"):
        c1, c2 = st.columns(2)
        titles = c1.text_area("Title variants (one per line)", "\n".join(plan["title_variants"]))
        location = c1.text_input("Location (empty = whole country)", plan["location"])
        days = c2.number_input("Max posting age (days)", 3, 90, int(plan["max_days_old"]))
        target = c2.number_input("Target postings", 30, 400, int(plan["target_postings"]), step=10)
        c2.caption(f"Country: `{plan['country_code']}` · relevance rule: `{plan['title_must_match']}` · "
                   f"excluded: `{plan['exclude_keywords']}`")
        feedback = st.text_input("Or give feedback to re-plan (optional)",
                                 placeholder="e.g. focus on fintech, include 'MIS analyst'")
        a, b = st.columns([1, 1])
        approve = a.form_submit_button("Approve & search", type="primary")
        replan = b.form_submit_button("Re-plan with feedback")
    if approve:
        edits = {"title_variants": [t.strip() for t in titles.splitlines() if t.strip()],
                 "location": location.strip(), "max_days_old": int(days), "target_postings": int(target)}
        advance(Command(resume={"action": "edit", "plan": edits}))
        st.rerun()
    if replan and feedback.strip():
        advance(Command(resume={"action": "revise", "feedback": feedback.strip()}))
        st.rerun()


# ---------------------------------------------------------------------------------- brief
def show_brief(state: dict) -> None:
    b = state["brief"]
    s = b.market_snapshot
    st.subheader(f"{b.role} · {b.location} ({b.country})")
    color = OUTLOOK_COLOR[b.hiring_outlook.rating]
    st.markdown(f"### Hiring outlook: :{color}[{b.hiring_outlook.rating}]")
    st.caption(b.hiring_outlook.reason)
    st.write(b.summary)

    m = st.columns(5)
    m[0].metric("Postings analysed", s["postings_analysed"], help=f"{s['postings_relevant']} relevant of {s['postings_fetched']} fetched")
    m[1].metric("Posted last 7 days", s["posted_last_7_days"])
    m[2].metric("Employers", s["distinct_employers"])
    m[3].metric("Median pay / yr", fmt_money(s["pay_median"], s["pay_currency"]) if s["pay_median"] else "n/a",
                help=f"{s['postings_with_pay']} postings disclose pay")
    m[4].metric("Pay disclosed", f"{round(100 * s['pay_disclosure_rate'])}%")

    tabs = st.tabs(["Insights", "Recommendations", "Skills & employers", "Evidence", "Run notes", "Export", "Graph"])
    with tabs[0]:
        for ins in b.insights:
            st.markdown(f"{CONF_ICON[ins.confidence]} **{ins.confidence}** · {ins.evidence_postings} postings · "
                        f"`{', '.join(ins.fact_ids)}`  \n{ins.statement}")
        if b.caveats:
            st.markdown("**Caveats**\n" + "\n".join(f"- {c}" for c in b.caveats))
    with tabs[1]:
        r = b.recommendations
        st.markdown(f"**Suggested title:** {r.job_title}  \n{r.title_rationale}")
        if r.salary_band:
            sb = r.salary_band
            st.markdown(f"**Salary band:** {fmt_money(sb.low, sb.currency)} – {fmt_money(sb.high, sb.currency)} per year  \n"
                        f"{CONF_ICON[sb.confidence]} {sb.confidence} · {sb.basis}")
        else:
            st.markdown(f"**Salary band:** not recommended. {r.salary_band_note}")
        st.markdown("**Lead the JD with:** " + ", ".join(f"`{x}`" for x in r.lead_skills))
    with tabs[2]:
        if b.top_skills:
            df = pd.DataFrame([{"Skill": x.name, "Share of postings": x.share, "Postings": x.count,
                                "Variants merged": ", ".join(x.variants)} for x in b.top_skills])
            chart = (
                alt.Chart(df)
                .mark_bar(color="#3b6fd8", cornerRadiusEnd=4, height={"band": 0.6})
                .encode(
                    x=alt.X("Share of postings:Q", axis=alt.Axis(format="%", grid=True, gridOpacity=0.3), title=None),
                    y=alt.Y("Skill:N", sort="-x", title=None),
                    tooltip=["Skill", alt.Tooltip("Share of postings:Q", format=".0%"), "Postings", "Variants merged"],
                )
                .properties(height=max(160, 28 * len(df)), title="Share of postings requesting each skill")
            )
            st.altair_chart(chart, width="stretch")
            st.dataframe(df, hide_index=True, width="stretch",
                         column_config={"Share of postings": st.column_config.NumberColumn(format="percent")})
        if b.top_employers:
            st.markdown("**Top hiring employers**")
            st.dataframe(pd.DataFrame([{"Employer": e.name, "Postings": e.count} for e in b.top_employers]),
                         hide_index=True, width="stretch")
    with tabs[3]:
        st.dataframe(pd.DataFrame([e.model_dump() for e in b.evidence]), hide_index=True, width="stretch",
                     column_config={"url": st.column_config.LinkColumn("Link", display_text="view")})
    with tabs[4]:
        n = b.run_notes
        st.markdown("**Questions asked**\n" + ("\n".join(f"- (round {q.round}) {q.question} → **{q.answer}**"
                                                          for q in n.questions_asked) or "- none (request was clear)"))
        for title, items in [("Plan review", n.plan_feedback), ("Assumptions", n.assumptions), ("Warnings", n.warnings),
                             ("API errors (handled)", n.api_errors),
                             ("Broadening", [f"retry {x.step}: {x.reason}; {'; '.join(x.changes)}" for x in n.broadening_steps])]:
            if items:
                st.markdown(f"**{title}**\n" + "\n".join(f"- {x}" for x in items))
        st.markdown(f"**Postings:** {n.postings_fetched} fetched · {n.postings_relevant} relevant · "
                    f"{n.postings_analysed} analysed · {n.api_calls} API calls")
        st.markdown(f"**Confidence policy:** {n.confidence_policy}")
        st.json(n.search_plan, expanded=False)
        st.markdown("**Execution trace**\n" + "\n".join(f"{i}. `{node}` {line}" for i, (node, line) in enumerate(st.session_state.trace, 1)))
    with tabs[5]:
        st.download_button("Download brief.json", b.model_dump_json(indent=2), "brief.json", "application/json")
        st.download_button("Download brief.md", state["brief_markdown"], "brief.md", "text/markdown")
        with st.expander("Markdown preview"):
            st.markdown(state["brief_markdown"])
    with tabs[6]:
        mermaid = get_app().get_graph().draw_mermaid()
        components.html(
            f"""<div class="mermaid">{mermaid}</div>
            <script type="module">
              import mermaid from 'https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs';
              mermaid.initialize({{ startOnLoad: true, theme: 'neutral' }});
            </script>""",
            height=900, scrolling=True,
        )


# ---------------------------------------------------------------------------------- page
def main() -> None:
    _init_state()
    ss = st.session_state
    s = get_settings()

    access_code = os.getenv("APP_ACCESS_CODE")
    if access_code and ss.get("unlocked") is not True:
        code = st.text_input("Access code", type="password")
        if code == access_code:
            ss.unlocked = True
            st.rerun()
        st.stop()

    with st.sidebar:
        st.header("🧭 Talent Market Scout")
        st.caption("LangGraph agent · human-in-the-loop · live Adzuna postings · LLMs via Groq")
        ss.user_id = st.text_input("User id (long-term memory)", ss.get("user_id", "default"))
        ss.plan_approval = st.toggle("Pause to review the search plan", value=ss.get("plan_approval", True))
        st.divider()
        st.markdown(f"**Models**  \nmain `{s.llm_model}`  \nfast `{s.llm_fast_model}`  \nfallback `{s.llm_fallback_model}`")
        for problem in preflight():
            st.error(problem)
        try:
            item = get_app().store.get(("users", ss.user_id), "preferences")
            if item:
                st.markdown("**Remembered for you**")
                st.json({k: v for k, v in item.value.items()}, expanded=False)
        except Exception:
            pass
        if st.button("New search", width="stretch"):
            for k in ("thread_id", "pending", "trace", "done", "request"):
                ss.pop(k, None)
            st.rerun()

    st.title("Talent Market Scout")
    st.caption("Describe the role and location you're hiring for. The agent asks if anything is unclear, "
               "searches live postings, and writes an evidence-backed market brief.")

    if not ss.thread_id:
        with st.form("start"):
            req = st.text_input("Hiring request", placeholder="e.g. Data Analyst, Bangalore")
            go = st.form_submit_button("Research market", type="primary")
        st.caption("Examples: " + " · ".join(f"`{e}`" for e in EXAMPLES))
        cols = st.columns(len(EXAMPLES))
        picked = next((e for c, e in zip(cols, EXAMPLES) if c.button(e, width="stretch")), None)
        req = picked or (req if go else "")
        if req.strip():
            ss.thread_id, ss.request, ss.trace, ss.done = f"web-{uuid.uuid4().hex[:8]}", req.strip(), [], False
            advance({"raw_request": ss.request})
            st.rerun()
        return

    st.markdown(f"**Request:** {ss.request} · thread `{ss.thread_id}`")
    if ss.pending:
        with st.expander("Progress so far", expanded=False):
            st.markdown("\n".join(f"- `{n}` {l}" for n, l in ss.trace))
        if ss.pending["type"] == "clarification":
            clarification_form(ss.pending)
        else:
            plan_form(ss.pending)
        return

    state = get_app().get_state(_config()).values
    if state.get("brief"):
        show_brief(state)
    else:
        st.error("The run ended without a brief. Check the logs, then start a new search.")


main()
