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

from scout import ui_theme  # noqa: E402
from scout.analytics.salary import fmt_money  # noqa: E402
from scout.config import get_settings, preflight  # noqa: E402
from scout.graph import make_app  # noqa: E402
from scout.runner import describe_update, run_config  # noqa: E402

st.set_page_config(page_title="Talent Market Scout", page_icon="🧭", layout="wide",
                   initial_sidebar_state="collapsed")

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
    ss.pending, ss.error = None, None
    with st.status("Researching the market…", expanded=True) as status:
        try:
            for chunk in get_app().stream(payload, _config(), stream_mode="updates"):
                for node, update in chunk.items():
                    if node == "__interrupt__":
                        ss.pending = update[0].value
                        continue
                    line = describe_update(node, update)
                    ss.trace.append((node, line))
                    status.update(label=f"{ui_theme.NODE_LABEL.get(node, node)}…")
                    status.write(f":material/check_circle: **{ui_theme.NODE_LABEL.get(node, node)}** · {line}")
        except Exception as exc:  # kept in session_state so it survives the rerun
            ss.error = f"{type(exc).__name__}: {exc}"
            status.update(label="Run stopped by an error", state="error")
            return
        if ss.pending:
            status.update(label="Paused: waiting for your input", state="running", expanded=False)
        else:
            ss.done = True
            status.update(label="Brief ready", state="complete", expanded=False)


def recover(snapshot) -> None:
    """The run stopped before finishing (an error, or a click that restarted the page script).
    The checkpointer still holds everything done so far, so continue from there."""
    ss = st.session_state
    waiting = [i.value for t in snapshot.tasks for i in t.interrupts]
    if waiting:  # it had reached a pause: show that form again
        ss.pending = waiting[0]
        st.rerun()
    if ss.get("error"):
        st.error(f"**The run stopped:** {ss.error}", icon=":material/error:")
    if snapshot.next:
        st.warning(f"Paused part-way, before `{', '.join(dict.fromkeys(snapshot.next))}`. Finished steps are saved. "
                   "If this was a rate limit, wait a minute first.", icon=":material/pause_circle:")
        if st.button("▶ Resume run", type="primary"):
            advance(None)  # None = carry on from the last checkpoint
            st.rerun()
    else:
        st.error("This run can't be resumed (the app was restarted). Please start a new search.")


# ---------------------------------------------------------------------------------- forms
def clarification_form(p: dict) -> None:
    with st.form("clarify"):
        st.markdown(ui_theme.panel_head("help", "amber", "Before I search, a quick check",
                                        "Your request could mean different things. Pick the closest answer, "
                                        "or type your own."), unsafe_allow_html=True)
        st.markdown(ui_theme.ambiguities(p.get("ambiguities") or []), unsafe_allow_html=True)
        answers = {}
        for q in p["questions"]:
            st.markdown(ui_theme.question(q), unsafe_allow_html=True)
            opts = q.get("options") or []
            choice = st.radio("Pick one", opts + ["Other…"], key=f"r_{q['id']}", horizontal=True,
                              label_visibility="collapsed") if opts else "Other…"
            other = st.text_input("Your answer", key=f"t_{q['id']}", placeholder="Or type your own answer",
                                  label_visibility="collapsed")
            answers[q["id"]] = other.strip() if choice == "Other…" else choice
        if st.form_submit_button("Continue", type="primary", icon=":material/arrow_forward:"):
            advance(Command(resume=answers))
            st.rerun()


def plan_form(p: dict) -> None:
    plan = p["plan"]
    with st.form("plan"):
        st.markdown(ui_theme.panel_head("map", "teal", "Review the search plan",
                                        plan.get("rationale") or "Check what will be searched before it runs."),
                    unsafe_allow_html=True)
        c1, c2 = st.columns(2, gap="large")
        titles = c1.text_area("Job titles to search (one per line)", "\n".join(plan["title_variants"]), height=150)
        location = c1.text_input("Location (empty = whole country)", plan["location"])
        days = c2.number_input("Only postings from the last … days", 3, 90, int(plan["max_days_old"]))
        target = c2.number_input("Target number of postings", 30, 400, int(plan["target_postings"]), step=10)
        c2.caption(f"Country `{plan['country_code']}` · a title must contain `{plan['title_must_match']}` · "
                   f"excluded `{plan['exclude_keywords']}`")
        feedback = st.text_input("Or describe a change and let the agent re-plan (optional)",
                                 placeholder="e.g. focus on fintech, include 'MIS analyst'")
        a, b, _ = st.columns([1.2, 1.2, 3])
        approve = a.form_submit_button("Approve & search", type="primary", icon=":material/play_arrow:", width="stretch")
        replan = b.form_submit_button("Re-plan with feedback", icon=":material/refresh:", width="stretch")
    if approve:
        edits = {"title_variants": [t.strip() for t in titles.splitlines() if t.strip()],
                 "location": location.strip(), "max_days_old": int(days), "target_postings": int(target)}
        advance(Command(resume={"action": "edit", "plan": edits}))
        st.rerun()
    if replan and feedback.strip():
        advance(Command(resume={"action": "revise", "feedback": feedback.strip()}))
        st.rerun()


# ---------------------------------------------------------------------------------- brief
def _skills_chart(b) -> None:
    df = pd.DataFrame([{"Skill": x.name, "Share of postings": x.share, "Postings": x.count,
                        "Variants merged": ", ".join(x.variants)} for x in b.top_skills])
    chart = (
        alt.Chart(df)
        .mark_bar(color="#0F766E", cornerRadiusEnd=5, height={"band": 0.62})
        .encode(
            x=alt.X("Share of postings:Q", axis=alt.Axis(format="%", grid=True, gridColor="#EEF1F4", domain=False,
                                                         tickCount=5), title=None),
            y=alt.Y("Skill:N", sort="-x", title=None, axis=alt.Axis(domain=False, ticks=False, labelPadding=8)),
            tooltip=["Skill", alt.Tooltip("Share of postings:Q", format=".0%"), "Postings", "Variants merged"],
        )
        .properties(height=max(180, 30 * len(df)), background="#FFFFFF")
        .configure_view(strokeWidth=0)
        .configure_axis(labelFont="Plus Jakarta Sans", labelFontSize=12, labelColor="#334155")
    )
    with st.container(key="chartcard"):
        st.markdown('<div class="card" style="all:unset"><h4 style="font-size:.76rem;letter-spacing:.08em;'
                    'text-transform:uppercase;color:#5B6B7C;font-weight:700;margin:0">Share of postings asking for each '
                    "skill</h4></div>", unsafe_allow_html=True)
        st.altair_chart(chart, width="stretch")


def show_brief(state: dict) -> None:
    b = state["brief"]
    st.markdown(ui_theme.brief_header(b, "live Adzuna postings"), unsafe_allow_html=True)
    st.markdown(ui_theme.kpis(b), unsafe_allow_html=True)

    tabs = st.tabs([":material/lightbulb: Insights", ":material/task_alt: Recommendations",
                    ":material/bar_chart: Skills & employers", ":material/list_alt: Evidence",
                    ":material/fact_check: Run notes", ":material/download: Export", ":material/account_tree: How it ran"])
    with tabs[0]:
        st.markdown(ui_theme.insight_cards(b) + ui_theme.caveats(b.caveats), unsafe_allow_html=True)
    with tabs[1]:
        left, right = st.columns(2, gap="medium")
        left.markdown(ui_theme.title_and_skills_card(b), unsafe_allow_html=True)
        right.markdown(ui_theme.salary_card(b), unsafe_allow_html=True)
    with tabs[2]:
        left, right = st.columns([1.6, 1], gap="medium")
        with left:
            if b.top_skills:
                _skills_chart(b)
            else:
                st.info("No skills were mentioned often enough to chart.")
        right.markdown(ui_theme.employers_card(b), unsafe_allow_html=True)
        if b.top_skills:
            with st.expander("Skill table, with the spelling variants merged into each skill"):
                st.dataframe(pd.DataFrame([{"Skill": x.name, "Share of postings": x.share, "Postings": x.count,
                                            "Variants merged": ", ".join(x.variants)} for x in b.top_skills]),
                             hide_index=True, width="stretch",
                             column_config={"Share of postings": st.column_config.NumberColumn(format="percent")})
    with tabs[3]:
        st.caption(f"The {len(b.evidence)} postings behind this brief. Open any of them to check the numbers.")
        st.dataframe(pd.DataFrame([e.model_dump() for e in b.evidence]), hide_index=True, width="stretch",
                     column_config={"url": st.column_config.LinkColumn("Link", display_text="Open ad ↗")})
    with tabs[4]:
        n = b.run_notes
        left, right = st.columns(2, gap="medium")
        with left:
            st.markdown('<div class="card"><h4>Questions asked</h4>' + ui_theme.qa_list(n.questions_asked) + "</div>",
                        unsafe_allow_html=True)
            st.markdown(f'<div class="card"><h4>Coverage</h4><div class="muted">{n.postings_fetched} fetched · '
                        f"{n.postings_relevant} relevant · {n.postings_analysed} analysed · {n.api_calls} API calls</div></div>",
                        unsafe_allow_html=True)
        with right:
            for title, items in [("Plan review", n.plan_feedback), ("Assumptions", n.assumptions), ("Warnings", n.warnings),
                                 ("API errors (handled)", n.api_errors),
                                 ("Broadening", [f"retry {x.step}: {x.reason}; {'; '.join(x.changes)}"
                                                 for x in n.broadening_steps])]:
                if items:
                    st.markdown(f"**{title}**\n" + "\n".join(f"- {x}" for x in items))
        with st.expander("Confidence policy"):
            st.markdown(n.confidence_policy)
        with st.expander("Search plan (JSON)"):
            st.json(n.search_plan, expanded=True)
        with st.expander("Execution trace"):
            st.markdown("\n".join(f"{i}. `{node}` {line}" for i, (node, line) in enumerate(st.session_state.trace, 1))
                        or "Not available for this run.")
    with tabs[5]:
        st.markdown('<div class="card"><h4>Take the brief with you</h4><div class="muted">JSON for tools and '
                    "spreadsheets, Markdown for docs, email or Slack.</div></div>", unsafe_allow_html=True)
        c1, c2, _ = st.columns([1, 1, 2])
        c1.download_button("Download brief.json", b.model_dump_json(indent=2), "brief.json", "application/json",
                           icon=":material/data_object:", width="stretch")
        c2.download_button("Download brief.md", state["brief_markdown"], "brief.md", "text/markdown",
                           icon=":material/description:", width="stretch", type="primary")
        with st.expander("Markdown preview"):
            st.markdown(state["brief_markdown"])
    with tabs[6]:
        st.caption("The LangGraph state graph this run went through. Dotted lines are conditional edges.")
        # Passed to Mermaid as a JavaScript string: inside HTML, the diagram's <p> tags would be
        # parsed as page elements and break its syntax.
        diagram = json.dumps(get_app().get_graph().draw_mermaid()).replace("</", "<\\/")
        components.html(
            f"""<link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@500;600&display=swap" rel="stylesheet">
            <div id="graph" style="font-family:'Plus Jakarta Sans',sans-serif;color:#5B6B7C">Loading diagram...</div>
            <script type="module">
              import mermaid from 'https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs';
              mermaid.initialize({{ startOnLoad: false, theme: 'base', themeVariables: {{
                fontFamily: 'Plus Jakarta Sans, sans-serif', primaryColor: '#E6F4F1', primaryBorderColor: '#0F766E',
                primaryTextColor: '#0B1B2B', lineColor: '#94A3B8', tertiaryColor: '#F6F7F9' }} }});
              const box = document.getElementById('graph');
              let drawn = false;
              // Draw only once the tab is visible: Mermaid cannot measure text in a hidden frame.
              new ResizeObserver(async () => {{
                if (drawn || !document.body.clientWidth) return;
                drawn = true;
                box.innerHTML = (await mermaid.render('scout-graph', {diagram})).svg;
              }}).observe(document.body);
            </script>""",
            height=900, scrolling=True,
        )


# ---------------------------------------------------------------------------------- page
def _reset() -> None:
    for k in ("thread_id", "pending", "trace", "done", "request", "error"):
        st.session_state.pop(k, None)


def top_bar() -> None:
    ss = st.session_state
    s = get_settings()
    with st.container(key="nav"):
        # Same widths either way; before a run starts there is no "New search", so the brand takes its room.
        if ss.thread_id:
            brand, badge, settings, new = st.columns([4, 1.2, 1.5, 1.7], vertical_alignment="center")
        else:
            (brand, badge, settings), new = st.columns([5.7, 1.2, 1.5], vertical_alignment="center"), None
        brand.markdown(ui_theme.nav(), unsafe_allow_html=True)
        badge.markdown(ui_theme.live_badge(), unsafe_allow_html=True)
        with settings.popover("Settings", icon=":material/tune:", width="stretch"):
            st.markdown("**Search settings**")
            ss.plan_approval = st.toggle("Let me review the search plan", value=ss.get("plan_approval", True),
                                         help="Pause before searching so you can edit titles, location and dates.")
            ss.user_id = st.text_input("Workspace", ss.get("user_id", "default"),
                                       help="Scout remembers your preferred location and seniority per workspace.")
            try:
                item = get_app().store.get(("users", ss.user_id), "preferences")
                if item and item.value:
                    shown = {k.replace("_", " ").capitalize(): ", ".join(map(str, v)) if isinstance(v, list) else v
                             for k, v in item.value.items() if v}
                    st.caption("**Remembered for this workspace**  \n" +
                               "  \n".join(f"{k}: {v}" for k, v in shown.items()))
            except Exception:
                pass
            with st.expander("Under the hood"):
                st.caption(f"Reasoning model `{s.llm_model}`  \nExtraction model `{s.llm_fast_model}`  \n"
                           f"Fallback model `{s.llm_fallback_model}`  \nJobs data: Adzuna API")
        if ss.thread_id:
            if new.button("New search", icon=":material/add:", type="primary", width="stretch"):
                _reset()
                st.rerun()


def landing() -> None:
    ss = st.session_state
    st.markdown(ui_theme.hero(), unsafe_allow_html=True)
    with st.container(key="search"):
        with st.form("start", border=False):
            c1, c2 = st.columns([5, 1.3], vertical_alignment="bottom")
            req = c1.text_input("Hiring request", placeholder="Which role, and where?  e.g. Data Analyst, Bangalore",
                                label_visibility="collapsed")
            go = c2.form_submit_button("Research market", type="primary", icon=":material/travel_explore:",
                                       width="stretch")
        st.markdown('<div class="try">Try an example</div>', unsafe_allow_html=True)
        with st.container(key="examples", horizontal=True, gap="small"):
            picked = next((e for e in EXAMPLES if st.button(e, key=f"ex_{e}")), None)
    st.markdown(ui_theme.landing_sections() + ui_theme.footer(), unsafe_allow_html=True)
    req = picked or (req if go else "")
    if req.strip():
        ss.thread_id, ss.request, ss.trace, ss.done = f"web-{uuid.uuid4().hex[:8]}", req.strip(), [], False
        advance({"raw_request": ss.request})
        st.rerun()


def access_gate(code: str) -> None:
    _, mid, _ = st.columns([1, 1.4, 1])
    with mid:
        st.markdown('<div style="height:10vh"></div>' + ui_theme.nav(), unsafe_allow_html=True)
        with st.form("gate"):
            st.markdown("**Enter the access code**  \n<span class='muted'>This demo uses free API quotas, so access "
                        "is limited to invited reviewers.</span>", unsafe_allow_html=True)
            entered = st.text_input("Access code", type="password")
            if st.form_submit_button("Unlock", type="primary", width="stretch"):
                if entered == code:
                    st.session_state.unlocked = True
                    st.rerun()
                st.error("That code isn't right.")


def main() -> None:
    _init_state()
    ss = st.session_state
    st.markdown(ui_theme.CSS, unsafe_allow_html=True)

    access_code = os.getenv("APP_ACCESS_CODE")
    if access_code and ss.get("unlocked") is not True:
        access_gate(access_code)
        st.stop()

    top_bar()
    for problem in preflight():
        st.error(problem, icon=":material/key_off:")

    if not ss.thread_id:
        landing()
        return

    snapshot = None if ss.pending else get_app().get_state(_config())
    finished = bool(snapshot and snapshot.values.get("brief") and not snapshot.next)
    if not finished:  # the finished brief has its own title card
        st.markdown(ui_theme.run_header(ss.request, ui_theme.stage_of(ss.trace, ss.pending), False,
                                        f"Session {ss.thread_id}"), unsafe_allow_html=True)
    if ss.pending:
        if ss.trace:
            with st.expander(f"Progress so far · {len(ss.trace)} steps", icon=":material/history:"):
                st.markdown("\n".join(f"- **{ui_theme.NODE_LABEL.get(n, n)}** · {l}" for n, l in ss.trace))
        if ss.pending["type"] == "clarification":
            clarification_form(ss.pending)
        else:
            plan_form(ss.pending)
        return

    if finished:
        show_brief(snapshot.values)
    else:
        recover(snapshot)
    st.markdown(ui_theme.footer(), unsafe_allow_html=True)


main()
