"""Look and feel for the web UI: CSS plus small HTML builders.

Job titles, company names and model text are untrusted, so every value is HTML-escaped.
"""

from __future__ import annotations

from html import escape

from scout.analytics.salary import fmt_money
from scout.models import MarketBrief

# ink #0B1B2B · muted #5B6B7C · line #E2E7ED · surface #FFFFFF · bg #F6F7F9
# primary teal #0F766E (strong #115E59, soft #E6F4F1) · accent amber #F59E0B
CSS = """
<style>
:root {--ink:#0B1B2B; --muted:#5B6B7C; --line:#E2E7ED; --surface:#fff; --teal:#0F766E; --teal-d:#115E59;
       --teal-s:#E6F4F1; --amber:#F59E0B; --shadow:0 1px 2px rgba(11,27,43,.04), 0 8px 24px rgba(11,27,43,.06);}
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="stExpandSidebarButton"],
[data-testid="stDecoration"] {display:none !important;}
header[data-testid="stHeader"] {background:transparent; height:2.6rem;}
[data-testid="stMainBlockContainer"], .block-container {max-width:1180px; padding-top:1.4rem; padding-bottom:3rem;}
h1, h2, h3 {letter-spacing:-.02em;}
code {font-size:.82em;}

/* ---------- nav */
.st-key-nav {background:rgba(255,255,255,.85); backdrop-filter:blur(8px); border:1px solid var(--line);
             border-radius:16px; padding:8px 10px 8px 16px; box-shadow:var(--shadow); margin-bottom:18px;}
/* Streamlit gives HTML-only markdown a -16px bottom margin, which throws off vertical centring in the bar. */
.st-key-nav [data-testid="stMarkdownContainer"] {margin-bottom:0 !important;}
.st-key-nav [data-testid="stMarkdownContainer"] p {margin:0;}
.badge-wrap {display:flex; justify-content:flex-end;}
.brand {display:flex; align-items:center; gap:12px; text-decoration:none;}
.brand .mark {width:38px; height:38px; border-radius:11px; display:grid; place-items:center;
              background:linear-gradient(135deg,#0F766E,#0B2A33); box-shadow:0 4px 12px rgba(15,118,110,.35);}
.brand .name {font-weight:800; font-size:1.12rem; color:var(--ink); line-height:1.1; letter-spacing:-.02em;}
.brand .tag {font-size:.74rem; color:var(--muted); font-weight:500;}
.live {display:inline-flex; align-items:center; gap:7px; font-size:.76rem; font-weight:600; color:var(--teal-d);
       background:var(--teal-s); border-radius:99px; padding:5px 11px;}
.dot {width:7px; height:7px; border-radius:50%; background:#10B981; box-shadow:0 0 0 0 rgba(16,185,129,.6);
      animation:pulse 2s infinite;}
@keyframes pulse {0%{box-shadow:0 0 0 0 rgba(16,185,129,.55)} 70%{box-shadow:0 0 0 8px rgba(16,185,129,0)}
                  100%{box-shadow:0 0 0 0 rgba(16,185,129,0)}}

/* ---------- landing */
.hero {position:relative; overflow:hidden; border-radius:26px; padding:60px 52px 92px; color:#DDF5F0;
       background:radial-gradient(900px 380px at 88% -15%, rgba(45,212,191,.38), transparent 62%),
                  radial-gradient(700px 360px at -8% 125%, rgba(245,158,11,.26), transparent 60%),
                  linear-gradient(135deg,#06131D 0%,#0B2A33 55%,#0E4A47 100%);}
.hero::before {content:""; position:absolute; inset:0; pointer-events:none;
       background-image:linear-gradient(rgba(255,255,255,.055) 1px, transparent 1px),
                        linear-gradient(90deg, rgba(255,255,255,.055) 1px, transparent 1px);
       background-size:38px 38px; -webkit-mask-image:radial-gradient(ellipse at 70% 20%, #000 10%, transparent 70%);
       mask-image:radial-gradient(ellipse at 70% 20%, #000 10%, transparent 70%);}
.hero > * {position:relative;}
.eyebrow {display:inline-flex; align-items:center; gap:8px; font-size:.78rem; font-weight:600; letter-spacing:.02em;
          background:rgba(255,255,255,.08); border:1px solid rgba(255,255,255,.14); border-radius:99px; padding:6px 13px;}
.hero h1 {color:#fff; font-size:3.15rem; line-height:1.06; font-weight:800; letter-spacing:-.035em; margin:20px 0 14px;
          padding:0; max-width:760px;}
.hero h1 span {background:linear-gradient(90deg,#5EEAD4,#FCD34D); -webkit-background-clip:text; background-clip:text;
               color:transparent;}
.hero p {font-size:1.08rem; line-height:1.6; max-width:640px; margin:0; color:#B8D9D3;}
.st-key-search {background:var(--surface); border:1px solid var(--line); border-radius:20px; padding:18px 18px 8px;
                box-shadow:0 18px 40px rgba(6,19,29,.16); margin:-62px auto 0; width:calc(100% - 56px) !important;
                box-sizing:border-box; position:relative; z-index:2;}
.st-key-search [data-testid="stForm"] {border:none; padding:0;}
.st-key-search input {font-size:1.05rem; padding-top:.7rem; padding-bottom:.7rem;}
.st-key-search button[kind="primaryFormSubmit"], .st-key-search button[data-testid="stBaseButton-primaryFormSubmit"]
   {height:3.05rem; font-weight:700;}
.try {font-size:.8rem; font-weight:600; color:var(--muted); margin:2px 2px 0;}
.st-key-examples button {border-radius:99px; background:#F6F7F9; border:1px solid var(--line); min-height:2.1rem;
                         padding:0 14px; font-size:.86rem; font-weight:500;}
.st-key-examples button:hover {border-color:var(--teal); color:var(--teal); background:var(--teal-s);}
.section-title {font-size:.78rem; font-weight:700; letter-spacing:.09em; text-transform:uppercase; color:var(--teal);
                margin:48px 0 6px;}
.section-sub {font-size:1.6rem; font-weight:800; letter-spacing:-.025em; color:var(--ink); margin:0 0 18px;}
.grid3 {display:grid; grid-template-columns:repeat(3,1fr); gap:16px;}
.grid4 {display:grid; grid-template-columns:repeat(4,1fr); gap:16px;}
.feature {background:var(--surface); border:1px solid var(--line); border-radius:18px; padding:22px; box-shadow:var(--shadow);}
.feature .ico {width:42px; height:42px; border-radius:12px; display:grid; place-items:center; background:var(--teal-s);
               color:var(--teal); margin-bottom:14px;}
.feature b {display:block; font-size:1.02rem; color:var(--ink); margin-bottom:6px;}
.feature span {color:var(--muted); font-size:.9rem; line-height:1.55;}
.step {position:relative; padding:18px 18px 18px 0;}
.step .n {width:34px; height:34px; border-radius:50%; display:grid; place-items:center; font-weight:800; font-size:.9rem;
          background:var(--ink); color:#fff; margin-bottom:12px; position:relative; z-index:1;}
.step::before {content:""; position:absolute; left:34px; right:0; top:35px; height:2px;
               background:repeating-linear-gradient(90deg,#C9D3DC 0 6px,transparent 6px 12px);}
.step:last-child::before {display:none;}
.step b {display:block; color:var(--ink); margin-bottom:4px;}
.step span {color:var(--muted); font-size:.88rem; line-height:1.5;}
.footer {margin-top:56px; padding:20px 0 4px; border-top:1px solid var(--line); display:flex; justify-content:space-between;
         align-items:center; flex-wrap:wrap; gap:14px; color:var(--muted); font-size:.82rem;}
.footer a {color:var(--muted);}
.footer .about {line-height:1.6;}
.footer .maker {display:flex; align-items:center; gap:10px;}
.footer .maker b {color:var(--ink); font-weight:700;}
.footer .social {width:34px; height:34px; border-radius:10px; display:grid; place-items:center; color:var(--ink);
                 background:var(--surface); border:1px solid var(--line); box-shadow:var(--shadow);
                 transition:color .15s, border-color .15s, transform .15s;}
.footer .social:hover {color:var(--teal); border-color:var(--teal); transform:translateY(-1px);}
.footer .social svg {display:block;}

/* ---------- run page */
.runhead {background:var(--surface); border:1px solid var(--line); border-radius:20px; padding:22px 26px;
          box-shadow:var(--shadow); margin-bottom:18px;}
.runhead .kicker {font-size:.76rem; font-weight:700; letter-spacing:.08em; text-transform:uppercase; color:var(--muted);}
.runhead h2 {font-size:1.7rem; font-weight:800; margin:4px 0 2px; padding:0; color:var(--ink);}
.runhead .meta {color:var(--muted); font-size:.84rem;}
.stepper {display:flex; align-items:center; gap:0; margin-top:18px; flex-wrap:wrap;}
.stepper .s {display:flex; align-items:center; gap:9px; font-size:.86rem; font-weight:600; color:#94A3B8;}
.stepper .s i {width:26px; height:26px; border-radius:50%; display:grid; place-items:center; font-style:normal;
               font-size:.78rem; border:2px solid #CBD5E1; background:#fff;}
.stepper .s.done {color:var(--ink);} .stepper .s.done i {background:var(--teal); border-color:var(--teal); color:#fff;}
.stepper .s.now {color:var(--teal-d);}
.stepper .s.now i {border-color:var(--teal); color:var(--teal); box-shadow:0 0 0 4px var(--teal-s);}
.stepper .bar {flex:1; min-width:24px; height:2px; background:#E2E7ED; margin:0 12px;}
.stepper .bar.done {background:var(--teal);}
.panel-head {display:flex; gap:14px; align-items:flex-start; margin:4px 0 14px;}
.panel-head .ico {flex:none; width:44px; height:44px; border-radius:12px; display:grid; place-items:center;}
.panel-head .ico.amber {background:#FEF3C7; color:#B45309;} .panel-head .ico.teal {background:var(--teal-s); color:var(--teal);}
.panel-head b {display:block; font-size:1.15rem; color:var(--ink);}
.panel-head span {color:var(--muted); font-size:.92rem; line-height:1.5;}
.amb {display:flex; flex-wrap:wrap; gap:6px; margin:-4px 0 12px 58px;}
.amb span {background:#FFFBEB; border:1px solid #FDE68A; color:#92400E; border-radius:99px; padding:3px 11px; font-size:.8rem;}
.q {font-weight:700; color:var(--ink); margin-top:8px;} .q small {display:block; font-weight:400; color:var(--muted);}
[data-testid="stForm"] {background:var(--surface); border:1px solid var(--line); border-radius:20px; padding:24px 26px;
                        box-shadow:var(--shadow);}

/* ---------- brief */
.briefhead {display:grid; grid-template-columns:1.35fr 1fr; gap:16px; margin-bottom:16px;}
.titlecard {background:linear-gradient(135deg,#06131D,#0B2A33 60%,#0E4A47); color:#CDE9E4; border-radius:20px;
            padding:24px 26px; position:relative; overflow:hidden;}
.titlecard::after {content:""; position:absolute; width:260px; height:260px; right:-80px; top:-120px; border-radius:50%;
                   background:radial-gradient(circle, rgba(94,234,212,.35), transparent 65%);}
.titlecard .kicker {font-size:.74rem; letter-spacing:.09em; text-transform:uppercase; font-weight:700; color:#5EEAD4;}
.titlecard h2 {color:#fff; font-size:1.9rem; font-weight:800; margin:6px 0 4px; padding:0; letter-spacing:-.03em;}
.titlecard p {margin:12px 0 0; color:#B8D9D3; line-height:1.55; font-size:.94rem; position:relative; z-index:1;}
.outlook {border-radius:20px; padding:22px 24px; border:1px solid; display:flex; flex-direction:column; gap:6px;}
.outlook .label {font-size:.74rem; letter-spacing:.09em; text-transform:uppercase; font-weight:700; opacity:.8;}
.outlook .rating {font-size:1.75rem; font-weight:800; letter-spacing:-.02em; display:flex; align-items:center; gap:10px;}
.outlook .meter {display:flex; gap:5px; margin:4px 0 6px;} .outlook .meter i {flex:1; height:6px; border-radius:99px; background:currentColor; opacity:.18;}
.outlook .meter i.on {opacity:1;}
.outlook .why {font-size:.9rem; line-height:1.5; color:var(--ink); opacity:.85;}
.favourable {background:#F0FDF4; border-color:#BBF7D0; color:#15803D;}
.competitive {background:#FFFBEB; border-color:#FDE68A; color:#B45309;}
.hard {background:#FEF2F2; border-color:#FECACA; color:#B91C1C;}
.kpis {display:grid; grid-template-columns:repeat(5,1fr); gap:12px; margin:0 0 20px;}
.kpi {background:var(--surface); border:1px solid var(--line); border-radius:16px; padding:16px 18px; box-shadow:var(--shadow);}
.kpi .k {font-size:.72rem; letter-spacing:.07em; text-transform:uppercase; font-weight:700; color:var(--muted);}
.kpi .v {font-size:1.55rem; font-weight:800; color:var(--ink); letter-spacing:-.02em; margin:6px 0 2px; line-height:1.2;}
.kpi .s {font-size:.8rem; color:var(--muted);}
[data-testid="stTabs"] [role="tablist"] {gap:4px; background:#EAEEF2; padding:5px; border-radius:14px; width:fit-content;
       max-width:100%; overflow-x:auto; border:none; box-shadow:none;}
[data-testid="stTabs"] [role="tablist"]::after, [data-testid="stTabs"] [role="tablist"]::before {display:none;}
[data-testid="stTabs"] [data-testid="stTab"] {height:2.35rem; border-radius:10px; padding:0 16px; display:flex;
       align-items:center; color:var(--muted); border:none; transition:background .15s, color .15s;}
[data-testid="stTabs"] [data-testid="stTab"] p {font-weight:600; font-size:.9rem;}
[data-testid="stTabs"] [data-testid="stTab"]:hover {color:var(--ink);}
[data-testid="stTabs"] [data-testid="stTab"][data-selected="true"] {background:#fff; color:var(--ink);
       box-shadow:0 1px 3px rgba(11,27,43,.12);}
[data-testid="stTabs"] .react-aria-SelectionIndicator {display:none;}
[data-testid="stTabs"] [role="tabpanel"] {padding-top:18px;}
.st-key-chartcard {background:var(--surface); border:1px solid var(--line) !important; border-radius:18px !important;
       box-shadow:var(--shadow); padding:20px 22px 10px;}
.card {background:var(--surface); border:1px solid var(--line); border-radius:18px; padding:20px 22px; box-shadow:var(--shadow);
       margin-bottom:12px;}
.card h4 {font-size:.76rem; letter-spacing:.08em; text-transform:uppercase; color:var(--muted); font-weight:700; margin:0 0 10px; padding:0;}
.insight {display:flex; gap:16px; align-items:flex-start;}
.insight .num {flex:none; width:32px; height:32px; border-radius:10px; background:var(--teal-s); color:var(--teal);
               display:grid; place-items:center; font-weight:800; font-size:.88rem;}
.insight .text {color:var(--ink); font-size:1rem; line-height:1.55; font-weight:500;}
.insight .meta {margin-top:8px; display:flex; flex-wrap:wrap; gap:8px; align-items:center; color:var(--muted); font-size:.8rem;}
.insight .meta code {background:#F1F4F7; color:#334155; border-radius:6px; padding:1px 6px;}
.pill {display:inline-flex; align-items:center; gap:5px; border-radius:99px; padding:3px 10px; font-size:.74rem; font-weight:700;}
.pill::before {content:""; width:6px; height:6px; border-radius:50%; background:currentColor;}
.High {background:#DCFCE7; color:#15803D;} .Medium {background:#FEF3C7; color:#B45309;} .Low {background:#EEF1F4; color:#475569;}
.caveat {background:#FFFBEB; border:1px solid #FDE68A; border-radius:14px; padding:14px 18px; color:#78350F; font-size:.9rem;}
.caveat ul {margin:6px 0 0 1.1rem; padding:0;}
.jt {font-size:1.45rem; font-weight:800; color:var(--ink); letter-spacing:-.02em; margin-bottom:6px;}
.muted {color:var(--muted); font-size:.88rem; line-height:1.55;}
.skill {display:inline-block; background:var(--teal-s); color:var(--teal-d); border:1px solid #B7E1D9; border-radius:10px;
        padding:6px 12px; margin:6px 6px 0 0; font-weight:600; font-size:.88rem;}
.band {height:14px; border-radius:99px; background:#EEF1F4; position:relative; margin:30px 0 10px;}
.band i {position:absolute; top:0; bottom:0; border-radius:99px; background:linear-gradient(90deg,#14B8A6,#0F766E);}
.band em {position:absolute; top:-6px; width:4px; height:26px; border-radius:3px; background:var(--ink);}
.band em::after {content:"median"; position:absolute; top:-20px; left:50%; transform:translateX(-50%); font-size:.68rem;
                 font-style:normal; font-weight:700; color:var(--ink);}
.ends {display:flex; justify-content:space-between; align-items:baseline;}
.ends b {font-size:1.05rem; color:var(--ink);}
.emp {display:grid; grid-template-columns:1fr auto; gap:4px 12px; align-items:center; margin-bottom:12px;}
.emp .nm {font-weight:600; color:var(--ink); font-size:.92rem;} .emp .ct {font-weight:700; color:var(--muted); font-size:.85rem;}
.emp .tr {grid-column:1 / -1; height:6px; border-radius:99px; background:#EEF1F4;}
.emp .tr i {display:block; height:100%; border-radius:99px; background:var(--amber);}
.qa {border-left:3px solid var(--teal); padding:4px 0 4px 14px; margin-bottom:12px;}
.qa .qq {color:var(--muted); font-size:.88rem;} .qa .aa {color:var(--ink); font-weight:700;}
@media (max-width: 900px) {
  .kpis, .grid4 {grid-template-columns:repeat(2,1fr);} .grid3, .briefhead {grid-template-columns:1fr;}
  .kpi:last-child:nth-child(odd) {grid-column:1 / -1;}
  .hero {padding:40px 26px 84px;} .hero h1 {font-size:2.2rem;}
  .st-key-search {width:calc(100% - 20px) !important; margin-top:-58px;}
  .step::before {display:none;}
}
@media (max-width: 640px) {
  [data-testid="stMainBlockContainer"], .block-container {padding-left:.9rem; padding-right:.9rem;}
  /* Top bar: brand on its own line, the buttons side by side under it (Streamlit would stack every column). */
  .st-key-nav {padding:12px;}
  .st-key-nav [data-testid="stHorizontalBlock"] {flex-direction:row !important; flex-wrap:wrap !important; gap:10px !important;}
  .st-key-nav [data-testid="stColumn"] {flex:1 1 0 !important; min-width:0 !important; width:auto !important;}
  .st-key-nav [data-testid="stColumn"]:first-child {flex:1 1 100% !important;}
  .st-key-nav [data-testid="stColumn"]:has(.badge-wrap) {display:none !important;}
  .brand .tag {font-size:.7rem;}
  /* Stacked form columns don't need desktop-sized gaps. */
  [data-testid="stHorizontalBlock"] {gap:.6rem !important;}
  .hero {padding:32px 20px 80px; border-radius:20px;} .hero h1 {font-size:1.95rem;} .hero p {font-size:.98rem;}
  .st-key-search {padding:14px 14px 6px;}
  .section-sub {font-size:1.3rem;}
  .runhead, [data-testid="stForm"] {padding:18px;} .runhead h2 {font-size:1.35rem;}
  .stepper {flex-wrap:nowrap;} .stepper .bar {min-width:10px; margin:0 6px;}
  .stepper .s span {display:none;} .stepper .s.now span {display:inline;}
  .titlecard h2 {font-size:1.55rem;} .outlook .rating {font-size:1.45rem;}
  .kpi {padding:14px;} .kpi .v {font-size:1.3rem;}
  .insight {gap:12px;}
  .footer {flex-direction:column; align-items:flex-start;}
}
</style>
"""

_MARK = ('<svg width="22" height="22" viewBox="0 0 24 24" fill="none"><circle cx="12" cy="12" r="9" stroke="#5EEAD4" '
         'stroke-width="2"/><path d="M15.5 8.5l-2 5-5 2 2-5 5-2z" fill="#fff"/></svg>')


def _icon(path: str, size: int = 22) -> str:
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
            f'stroke-linecap="round" stroke-linejoin="round">{path}</svg>')


ICONS = {
    "chat": '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    "check": '<path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/>',
    "shield": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="M9 12l2 2 4-4"/>',
    "help": '<circle cx="12" cy="12" r="10"/><path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3"/><path d="M12 17h.01"/>',
    "map": '<path d="M9 18l-6 3V6l6-3 6 3 6-3v15l-6 3-6-3z"/><path d="M9 3v15M15 6v15"/>',
}

STAGES = ["Understand", "Plan", "Search", "Analyse", "Brief"]
NODE_STAGE = {"load_memory": 0, "assess_request": 0, "clarify": 0, "plan_search": 1, "review_plan": 1,
              "search_agent": 2, "run_search_tools": 2, "evaluate_coverage": 2, "broaden_search": 2,
              "prepare_analysis": 3, "analyse_batch": 3, "aggregate_analysis": 3,
              "write_brief": 4, "save_memory": 4}
NODE_LABEL = {"load_memory": "Recalled your preferences", "assess_request": "Read the request",
              "clarify": "Applied your answers", "plan_search": "Drafted a search plan", "review_plan": "Plan approved",
              "search_agent": "Chose the next searches", "run_search_tools": "Searched live job postings",
              "evaluate_coverage": "Checked coverage", "broaden_search": "Broadened the search",
              "prepare_analysis": "Prepared postings for analysis", "analyse_batch": "Analysed a batch of postings",
              "aggregate_analysis": "Computed market statistics", "write_brief": "Wrote the brief",
              "save_memory": "Saved preferences"}


def nav() -> str:
    return (f'<div class="brand"><div class="mark">{_MARK}</div><div><div class="name">Talent Market Scout</div>'
            '<div class="tag">Hiring-market intelligence from live job postings</div></div></div>')


def live_badge() -> str:
    return '<div class="badge-wrap"><span class="live"><span class="dot"></span>Live data</span></div>'


def hero() -> str:
    return ('<div class="hero"><span class="eyebrow"><span class="dot"></span>Live postings · updated every search</span>'
            "<h1>Know the market<br><span>before you post the job.</span></h1>"
            "<p>Describe the role you're hiring for. Scout searches live job ads, asks when something is unclear, "
            "and returns a brief with demand, pay, skills and how hard the role will be to fill. "
            "Every number links back to real postings.</p></div>")


def landing_sections() -> str:
    feats = [("help", "Asks before it guesses", "Vague request like “Engineer, Texas”? Scout asks which engineer and "
              "which city, instead of quietly assuming."),
             ("check", "You stay in control", "Review the search plan before anything runs: edit titles, "
              "location and date range, or send feedback to re-plan."),
             ("shield", "Numbers you can trust", "Counts and pay are computed in code from the postings, never "
              "invented. Each insight carries a confidence level and its evidence.")]
    steps = [("Describe", "Type a role and a place, as you would to a recruiter."),
             ("Clarify & plan", "Answer a quick question if needed, then approve the plan."),
             ("Search", "Live postings are fetched, de-duplicated and filtered for relevance."),
             ("Brief", "Get the outlook, salary band, skills and a shareable report.")]
    f = "".join(f'<div class="feature"><div class="ico">{_icon(ICONS[i])}</div><b>{t}</b><span>{d}</span></div>'
                for i, t, d in feats)
    s = "".join(f'<div class="step"><div class="n">{n}</div><b>{t}</b><span>{d}</span></div>'
                for n, (t, d) in enumerate(steps, 1))
    return (f'<div class="section-title">Why Scout</div><div class="section-sub">Research that holds up in a hiring meeting</div>'
            f'<div class="grid3">{f}</div>'
            f'<div class="section-title">How it works</div><div class="section-sub">From one line to a market brief in minutes</div>'
            f'<div class="grid4">{s}</div>')


AUTHOR = "Umang Srivastava"
LINKEDIN_URL = "https://www.linkedin.com/in/umang-srivastava-339b131b6/"
GITHUB_URL = "https://github.com/umangUS002"
_LINKEDIN_SVG = ('<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M20.45 '
                 "20.45h-3.55v-5.57c0-1.33-.03-3.04-1.85-3.04-1.85 0-2.14 1.45-2.14 2.94v5.67H9.35V9h3.41v1.56h.05c.48-.9 "
                 "1.64-1.85 3.37-1.85 3.6 0 4.27 2.37 4.27 5.46v6.28zM5.34 7.43a2.06 2.06 0 1 1 0-4.12 2.06 2.06 0 0 1 0 "
                 "4.12zM7.12 20.45H3.56V9h3.56v11.45zM22.23 0H1.77C.79 0 0 .77 0 1.73v20.54C0 23.23.79 24 1.77 24h20.45c.98 "
                 '0 1.78-.77 1.78-1.73V1.73C24 .77 23.2 0 22.22 0z"/></svg>')
_GITHUB_SVG = ('<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 .3a12 '
               "12 0 0 0-3.8 23.38c.6.12.83-.26.83-.57l-.02-2.04c-3.34.72-4.04-1.61-4.04-1.61-.55-1.39-1.34-1.76-1.34-1.76"
               "-1.08-.74.09-.73.09-.73 1.2.09 1.84 1.24 1.84 1.24 1.07 1.83 2.81 1.3 3.5 1 .1-.78.42-1.31.76-1.61-2.67-.3"
               "-5.47-1.33-5.47-5.93 0-1.31.47-2.38 1.24-3.22-.14-.3-.54-1.52.1-3.18 0 0 1-.32 3.3 1.23a11.5 11.5 0 0 1 6 0"
               "c2.28-1.55 3.29-1.23 3.29-1.23.64 1.66.24 2.88.12 3.18a4.65 4.65 0 0 1 1.23 3.22c0 4.61-2.8 5.63-5.48 5.92"
               '.42.36.81 1.1.81 2.22l-.01 3.29c0 .31.2.69.82.57A12 12 0 0 0 12 .3"/></svg>')


def footer() -> str:
    return ('<div class="footer"><div class="about">Talent Market Scout · LangGraph agent with human-in-the-loop review'
            '<br>Jobs data from <a href="https://www.adzuna.co.uk" target="_blank" rel="noopener">Adzuna</a></div>'
            f'<div class="maker"><span>Made by <b>{AUTHOR}</b></span>'
            f'<a class="social" href="{LINKEDIN_URL}" target="_blank" rel="noopener" aria-label="{AUTHOR} on LinkedIn" '
            f'title="LinkedIn">{_LINKEDIN_SVG}</a>'
            f'<a class="social" href="{GITHUB_URL}" target="_blank" rel="noopener" aria-label="{AUTHOR} on GitHub" '
            f'title="GitHub">{_GITHUB_SVG}</a></div></div>')


def run_header(request: str, stage: int, done: bool, note: str = "") -> str:
    parts = []
    for i, name in enumerate(STAGES):
        state = "done" if done or i < stage else "now" if i == stage else ""
        mark = "✓" if state == "done" else str(i + 1)
        if i:
            parts.append(f'<div class="bar {"done" if done or i <= stage else ""}"></div>')
        parts.append(f'<div class="s {state}"><i>{mark}</i><span>{name}</span></div>')
    return (f'<div class="runhead"><div class="kicker">Market research</div><h2>{escape(request)}</h2>'
            f'<div class="meta">{escape(note)}</div><div class="stepper">{"".join(parts)}</div></div>')


def stage_of(trace: list, pending: dict | None) -> int:
    if pending:
        return 0 if pending.get("type") == "clarification" else 1
    return max((NODE_STAGE.get(n, 0) for n, _ in trace), default=0)


def panel_head(icon: str, tone: str, title: str, text: str) -> str:
    return (f'<div class="panel-head"><div class="ico {tone}">{_icon(ICONS[icon])}</div>'
            f"<div><b>{escape(title)}</b><span>{escape(text)}</span></div></div>")


def ambiguities(items: list[str]) -> str:
    return '<div class="amb">' + "".join(f"<span>{escape(a)}</span>" for a in items) + "</div>" if items else ""


def question(q: dict) -> str:
    return f'<div class="q">{escape(q["question"])}<small>{escape(q.get("why") or "")}</small></div>'


_OUTLOOK = {"Favourable": ("favourable", 1, "Easier to hire"), "Competitive": ("competitive", 2, "You will compete for talent"),
            "Hard to fill": ("hard", 3, "Expect a long search")}


def brief_header(b: MarketBrief, generated: str = "") -> str:
    o = b.hiring_outlook
    cls, level, gist = _OUTLOOK[o.rating]
    meter = "".join(f'<i class="{"on" if n <= level else ""}"></i>' for n in (1, 2, 3))
    return (f'<div class="briefhead"><div class="titlecard"><div class="kicker">Talent market brief</div>'
            f"<h2>{escape(b.role)}</h2><div>{escape(b.location)} · {escape(b.country)}"
            f'{" · " + escape(generated) if generated else ""}</div><p>{escape(b.summary)}</p></div>'
            f'<div class="outlook {cls}"><div class="label">Hiring outlook</div><div class="rating">{escape(o.rating)}</div>'
            f'<div class="meter">{meter}</div><div class="label" style="opacity:1">{gist}</div>'
            f'<div class="why">{escape(o.reason)}</div></div></div>')


def kpis(b: MarketBrief) -> str:
    s = b.market_snapshot
    median = fmt_money(s["pay_median"], s["pay_currency"]) if s["pay_median"] else "n/a"
    items = [("Postings analysed", s["postings_analysed"], f"of {s['postings_fetched']} fetched"),
             ("New this week", s["posted_last_7_days"],
              "newest ads only" if s.get("newest_ads_only") else "posted in the last 7 days"),
             ("Employers", s["distinct_employers"], "distinct companies hiring"),
             ("Median pay", median, f"per year · {s['postings_with_pay']} ads state pay"),
             ("Pay disclosed", f"{round(100 * s['pay_disclosure_rate'])}%", "of analysed postings")]
    return '<div class="kpis">' + "".join(
        f'<div class="kpi"><div class="k">{k}</div><div class="v">{escape(str(v))}</div><div class="s">{escape(sub)}</div></div>'
        for k, v, sub in items) + "</div>"


def insight_cards(b: MarketBrief) -> str:
    return "".join(
        f'<div class="card insight"><div class="num">{n}</div><div><div class="text">{escape(i.statement)}</div>'
        f'<div class="meta"><span class="pill {i.confidence}">{i.confidence} confidence</span>'
        f"<span>{i.evidence_postings} postings</span><span>facts <code>{escape(', '.join(i.fact_ids))}</code></span>"
        f"</div></div></div>" for n, i in enumerate(b.insights, 1))


def caveats(items: list[str]) -> str:
    if not items:
        return ""
    return '<div class="caveat"><b>Read with care</b><ul>' + "".join(f"<li>{escape(c)}</li>" for c in items) + "</ul></div>"


def salary_card(b: MarketBrief) -> str:
    r = b.recommendations
    sb = r.salary_band
    if not sb:
        return (f'<div class="card"><h4>Recommended salary band</h4><div class="jt">Not enough pay data</div>'
                f'<div class="muted">{escape(r.salary_band_note or "")}</div></div>')
    median = b.market_snapshot.get("pay_median") or (sb.low + sb.high) / 2
    lo, hi = min(sb.low, median) * 0.85, max(sb.high, median) * 1.15
    pos = lambda v: 100 * (v - lo) / (hi - lo)  # noqa: E731
    return (f'<div class="card"><h4>Recommended salary band · per year</h4>'
            f'<div class="jt">{fmt_money(sb.low, sb.currency)} – {fmt_money(sb.high, sb.currency)}</div>'
            f'<span class="pill {sb.confidence}">{sb.confidence} confidence</span>'
            f'<div class="band"><i style="left:{pos(sb.low):.1f}%;width:{pos(sb.high) - pos(sb.low):.1f}%"></i>'
            f'<em style="left:{pos(median):.1f}%" title="median {fmt_money(median, sb.currency)}"></em></div>'
            f'<div class="ends"><span class="muted">{fmt_money(sb.low, sb.currency)}</span>'
            f'<b>{fmt_money(median, sb.currency)}</b><span class="muted">{fmt_money(sb.high, sb.currency)}</span></div>'
            f'<div class="muted" style="margin-top:12px">{escape(sb.basis)}</div></div>')


def title_and_skills_card(b: MarketBrief) -> str:
    r = b.recommendations
    skills = "".join(f'<span class="skill">{escape(x)}</span>' for x in r.lead_skills) or '<span class="muted">n/a</span>'
    return (f'<div class="card"><h4>Suggested job title</h4><div class="jt">{escape(r.job_title)}</div>'
            f'<div class="muted">{escape(r.title_rationale)}</div></div>'
            f'<div class="card"><h4>Lead the job description with</h4>{skills}</div>')


def employers_card(b: MarketBrief) -> str:
    if not b.top_employers:
        return ""
    top = max(e.count for e in b.top_employers) or 1
    rows = "".join(f'<div class="emp"><span class="nm">{escape(e.name)}</span><span class="ct">{e.count}</span>'
                   f'<span class="tr"><i style="width:{100 * e.count / top:.0f}%"></i></span></div>'
                   for e in b.top_employers)
    return f'<div class="card"><h4>Top hiring employers</h4>{rows}</div>'


def qa_list(pairs) -> str:
    if not pairs:
        return '<div class="muted">None: the request was clear enough to search straight away.</div>'
    return "".join(f'<div class="qa"><div class="qq">{escape(q.question)}</div><div class="aa">{escape(q.answer)}</div></div>'
                   for q in pairs)
