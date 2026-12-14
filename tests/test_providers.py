"""Provider configuration: Groq defaults, model construction, and the concurrency cap."""

from __future__ import annotations

import threading
import time
import uuid

from scout import config as scout_config
from scout import llm as scout_llm
from scout.graph import build_graph, make_checkpointer
from scout.runner import run_config
from tests.conftest import FakeChatModel, Script


def _fresh_settings(monkeypatch, **env):
    for k in ("LLM_MODEL", "LLM_FAST_MODEL", "LLM_FALLBACK_MODEL", "ANALYSIS_BATCH_SIZE",
              "MAX_POSTINGS_ANALYSED", "MAX_SEARCH_STEPS_PER_ROUND"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    scout_config.get_settings.cache_clear()
    return scout_config.get_settings()


def test_groq_is_default_with_free_tier_sized_policy(monkeypatch):
    s = _fresh_settings(monkeypatch)
    assert s.llm_model == "groq:openai/gpt-oss-120b"
    assert s.llm_fast_model == "groq:openai/gpt-oss-20b"
    assert s.llm_fallback_model == "groq:qwen/qwen3.8-27b"
    assert len({s.llm_model, s.llm_fast_model, s.llm_fallback_model}) == 3  # three separate quota pools
    assert (s.batch_size, s.max_postings_analysed, s.llm_max_concurrency, s.max_search_steps_per_round) == (10, 120, 2, 6)
    s = _fresh_settings(monkeypatch, LLM_MODEL="anthropic:claude-opus-5-5")
    assert (s.batch_size, s.max_postings_analysed, s.llm_fast_model) == (40, 400, "anthropic:claude-haiku-5-5")
    scout_config.get_settings.cache_clear()


def test_groq_model_construction_and_structured_method(monkeypatch):
    _fresh_settings(monkeypatch)
    scout_llm.get_chat_model.cache_clear()
    m = scout_llm.get_chat_model("groq:openai/gpt-oss-120b", "low", 3000)
    assert type(m).__name__ == "ChatGroq"
    assert (m.model_name, m.reasoning_effort, m.max_tokens, m.max_retries) == ("openai/gpt-oss-120b", "low", 3000, 6)
    assert scout_llm.structured_method("groq:openai/gpt-oss-20b") == "json_schema"
    assert scout_llm.structured_method("groq:qwen/qwen3.8-27b") == "json_schema"
    assert scout_llm.structured_method("groq:llama-3.3-70b-versatile") == "function_calling"
    assert scout_llm.structured_method("anthropic:claude-opus-5-5") == "json_schema"
    scout_llm.get_chat_model.cache_clear()
    scout_config.get_settings.cache_clear()


def test_max_concurrency_caps_parallel_batches(harness, monkeypatch):
    script = Script(titles=["Data Analyst", "Data Analyst II", "Data Analyst III"])
    harness(script)
    monkeypatch.setenv("ANALYSIS_BATCH_SIZE", "10")
    monkeypatch.setenv("LLM_MAX_CONCURRENCY", "2")
    scout_config.get_settings.cache_clear()

    active, peak, lock = [0], [0], threading.Lock()

    class SlowFake(FakeChatModel):
        def with_structured_output(self, schema, **kw):
            inner = super().with_structured_output(schema, **kw)

            class Wrapped:
                def invoke(self_, messages):
                    with lock:
                        active[0] += 1
                        peak[0] = max(peak[0], active[0])
                    time.sleep(0.05)
                    try:
                        return inner.invoke(messages)
                    finally:
                        with lock:
                            active[0] -= 1
            return Wrapped()

    monkeypatch.setattr(scout_llm, "get_chat_model", lambda spec, effort=None, max_tokens=None: SlowFake(script))
    app = build_graph(make_checkpointer())
    cfg = run_config(str(uuid.uuid4()))
    for _ in app.stream({"raw_request": "Data Analyst, Bangalore"}, cfg, stream_mode="updates"):
        pass
    state = app.get_state(cfg).values
    assert len(state["batch_results"]) == 15
    assert peak[0] == 2


def test_token_pacer_queues_requests_instead_of_exceeding_the_limit():
    from scout.llm import TokenPacer

    now = [0.0]
    pacer = TokenPacer(clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    assert pacer.wait("m", 4000, 7000) == 0          # first batch goes straight away
    waited = pacer.wait("m", 4000, 7000)             # second would exceed 7000/min: it waits
    assert 59 <= waited <= 66 and now[0] >= 60
    assert pacer.wait("other-model", 4000, 7000) == 0  # each model has its own budget
    assert pacer.wait("m", 10**6, 0) == 0            # limit 0 = pacing off
