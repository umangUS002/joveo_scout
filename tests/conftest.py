"""Offline test harness: a scripted fake LLM and a mock Adzuna HTTP transport.

The fakes stand in only for the network. Every graph node, router, reducer, the
checkpointer, interrupts and the Store run for real.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone

import httpx
import pytest

os.environ.update({
    # Pin the policy knobs so tests don't depend on which provider's defaults apply.
    "ANALYSIS_BATCH_SIZE": "40", "MAX_POSTINGS_ANALYSED": "400", "MAX_SEARCH_STEPS_PER_ROUND": "3",
    "GROQ_API_KEY": "test-not-used",
    "ADZUNA_APP_ID": "test", "ADZUNA_APP_KEY": "test", "ADZUNA_MIN_INTERVAL_S": "0",
    "ADZUNA_CACHE_TTL_S": "0", "ANTHROPIC_API_KEY": "test-not-used", "ADZUNA_BACKOFF_S": "0", "LLM_FALLBACK_MODEL": "",
    "LLM_TPM_LIMIT": "0",  # fake models: no pacing
})

from langchain_core.messages import AIMessage  # noqa: E402

from scout import config as scout_config  # noqa: E402
from scout import llm as scout_llm  # noqa: E402
from scout.models import (  # noqa: E402
    BatchExtraction, BriefDraft, ClarifyingQuestion, ClarityAssessment, HiringRequest,
    InsightDraft, PostingSignals, SearchPlan,
)
from scout.nodes import search as search_nodes  # noqa: E402
from scout.tools import adzuna  # noqa: E402

SKILL_POOL = ["SQL", "Python", "Power BI", "Excel", "Tableau", "Postgres", "PostgreSQL", "Statistics"]


# ---------------------------------------------------------------------------------- fake LLM
class _Structured:
    def __init__(self, schema, script):
        self.schema, self.script = schema, script

    def invoke(self, messages):
        text = "\n".join(str(m.content) for m in messages)
        parsed = self.script.respond(self.schema, text)
        return {"parsed": parsed, "raw": AIMessage(content=json.dumps(parsed.model_dump(), default=str)),
                "parsing_error": None}


class FakeChatModel:
    def __init__(self, script):
        self.script = script

    def with_structured_output(self, schema, **_):
        return _Structured(schema, self.script)


class FakeToolModel:
    """Searches each plan title (page 1) on the first step of a round, then stops."""

    def __init__(self, script):
        self.script = script

    def invoke(self, messages):
        self.script.tool_turns += 1
        last = messages[-1]
        if last.type == "tool":
            return AIMessage(content="Collected postings; done.")
        titles = re.findall(r"title variants: (\[.*?\])", "\n".join(str(m.content) for m in messages))[-1]
        where = re.findall(r"location \(where\): '([^']*)'", "\n".join(str(m.content) for m in messages))[-1]
        country = re.findall(r"country: ([a-z]{2});", "\n".join(str(m.content) for m in messages))[-1]
        calls = [{"name": "search_jobs", "id": f"call_{self.script.tool_turns}_{i}", "type": "tool_call",
                  "args": {"what": t, "country": country, "where": where, "page": 1}}
                 for i, t in enumerate(json.loads(titles.replace("'", '"')))]
        return AIMessage(content="", tool_calls=calls)


class Script:
    """Deterministic responses per schema, driven by the prompt text."""

    def __init__(self, role="Data Analyst", location="Bangalore", country="in", ambiguous=False, titles=None):
        self.role, self.location, self.country, self.ambiguous = role, location, country, ambiguous
        self.titles = titles or [role, f"{role} II"]
        self.tool_turns = 0
        self.calls: dict[str, int] = {}

    def respond(self, schema, text):
        self.calls[schema.__name__] = self.calls.get(schema.__name__, 0) + 1
        if schema is ClarityAssessment:
            if self.ambiguous and "Clarification Q&A so far" not in text:
                return ClarityAssessment(
                    request=HiringRequest(role="Engineer", location="Texas", country_code="us"),
                    is_clear=False, ambiguities=["engineer type", "state vs city"],
                    questions=[ClarifyingQuestion(id="q1", question="Which kind of engineer?", why="different markets",
                                                  options=["Software", "Civil"]),
                               ClarifyingQuestion(id="q2", question="Whole state or a city?", why="search area",
                                                  options=["Whole state", "Austin"])])
            return ClarityAssessment(
                request=HiringRequest(role=self.role, location=self.location, country_code=self.country),
                is_clear=True)
        if schema is SearchPlan:
            return SearchPlan(title_variants=self.titles, location=self.location,
                              country_code=self.country, max_days_old=30, target_postings=150,
                              title_must_match=[[self.role.split()[-1].lower()]], exclude_keywords=["intern"],
                              broader_titles=[f"Associate {self.role}"], broader_location="",
                              rationale="test plan")
        if schema is BatchExtraction:
            ids = re.findall(r"posting_id: (\S+)", text)
            return BatchExtraction(postings=[
                PostingSignals(posting_id=pid, skills=[SKILL_POOL[k % len(SKILL_POOL)] for k in range(i % 4, i % 4 + 3)],
                               seniority="mid", work_mode="hybrid" if i % 2 else "onsite")
                for i, pid in enumerate(ids)])
        if schema is BriefDraft:
            facts = re.findall(r"^\| ([A-Z]\d+) \| \w+ \| (.*?) \| \d+ \| \w+ \|$", text, flags=re.M)
            skills = re.findall(r"Skills available for lead_skills: (\[.*?\])", text)
            lead = json.loads(skills[0].replace("'", '"'))[:4] if skills else []
            return BriefDraft(
                summary=facts[0][1] + "." if facts else "No data.",
                insights=[InsightDraft(statement=v + ".", fact_ids=[fid]) for fid, v in facts[:5]],
                suggested_job_title=self.role, title_rationale="Most common title.",
                lead_skills=lead, outlook="Competitive", outlook_reason="Many employers hiring.", caveats=[])
        raise AssertionError(f"unexpected schema {schema}")


# ------------------------------------------------------------------------------- fake Adzuna
def make_postings(query: str, page: int, n: int, prefix: str = "", salary_every: int = 3):
    now = datetime.now(timezone.utc)
    out = []
    for i in range(n):
        k = (page - 1) * 50 + i
        pid = f"{prefix}{re.sub(r'[^a-z]', '', query.lower())}-{k}"
        row = {
            "id": pid, "title": f"{query} {['', 'Senior ', 'Lead '][k % 3]}".strip() + f" #{k}",
            "company": {"display_name": f"Company {k % 17}"},
            "location": {"display_name": "Bangalore, Karnataka", "area": ["India", "Karnataka", "Bangalore"]},
            "description": f"We need {query}. Skills: SQL, Python, Power BI.",
            "created": (now - timedelta(days=k % 20)).isoformat().replace("+00:00", "Z"),
            "redirect_url": f"https://example.test/{pid}",
        }
        if k % salary_every == 0:
            row.update(salary_min=600000 + 10000 * (k % 10), salary_max=900000 + 10000 * (k % 10), salary_is_predicted="0")
        elif k % salary_every == 1:
            row.update(salary_min=700000, salary_max=700000, salary_is_predicted="1")
        out.append(row)
    return out


class AdzunaMock:
    """Route-level behaviour switches for edge-case tests."""

    def __init__(self, per_page=50, pages=4, fail_first_with_429=False, always_fail=False):
        self.per_page, self.pages = per_page, pages
        self.fail_first_with_429, self.always_fail = fail_first_with_429, always_fail
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.always_fail:
            return httpx.Response(503, text="unavailable")
        if self.fail_first_with_429 and len(self.requests) == 1:
            return httpx.Response(429, headers={"Retry-After": "0"}, text="slow down")
        page = int(request.url.path.rsplit("/", 1)[-1])
        q = request.url.params.get("title_only") or request.url.params.get("what") or ""
        n = self.per_page if page <= self.pages else 0
        return httpx.Response(200, json={"count": self.per_page * self.pages * 7, "results": make_postings(q, page, n)})


# ---------------------------------------------------------------------------------- fixtures
@pytest.fixture
def harness(monkeypatch, tmp_path):
    scout_config.get_settings.cache_clear()
    monkeypatch.setenv("SCOUT_STORE_PATH", str(tmp_path / "store.sqlite"))

    def install(script: Script, mock: AdzunaMock | None = None):
        mock = mock or AdzunaMock()
        scout_config.get_settings.cache_clear()
        adzuna.set_client(adzuna.AdzunaClient(transport=httpx.MockTransport(mock.handler)))
        monkeypatch.setattr(scout_llm, "get_chat_model", lambda spec, effort=None, max_tokens=None: FakeChatModel(script))
        monkeypatch.setattr(search_nodes, "tool_calling_model", lambda tools: FakeToolModel(script))
        return mock

    yield install
    adzuna.set_client(None)
    scout_config.get_settings.cache_clear()
