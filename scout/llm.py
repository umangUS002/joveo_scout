"""Model factory plus one reliable structured-output helper.

Three model tiers, all configurable as "provider:model" strings (default provider: Groq,
e.g. "groq:openai/gpt-oss-120b"; Anthropic, OpenAI and others work the same way):
* main      - reasoning-heavy steps: request assessment, planning, tool-calling search, brief.
* fast      - high-volume, low-judgement work: per-posting skill extraction in batches.
* fallback  - used when a tier keeps failing (API errors or malformed output).

`structured_call` is the only way nodes get structured data from a model:
schema-constrained output -> Pydantic validation -> optional semantic validation
-> on failure, re-ask with the error appended -> after N attempts, switch to fallback.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from functools import lru_cache
from typing import Callable, Literal, Optional, Sequence, TypeVar

from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage
from pydantic import BaseModel

from scout.config import get_settings

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)
Tier = Literal["main", "fast"]


class LLMCallError(RuntimeError):
    """Raised when every model and attempt failed to produce valid structured output."""


class TokenPacer:
    """Keeps each model under a tokens-per-minute budget, across parallel batches.

    Groq's free tier counts a request as prompt tokens + max_tokens. Without pacing, parallel
    analysis batches exceed the limit together, exhaust their retries and fail. With it, a
    request simply waits until the last minute's usage leaves room for it.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self._clock, self._sleep = clock, sleep
        self._lock = threading.Lock()
        self._sent: dict[str, deque] = {}

    def wait(self, key: str, tokens: int, tpm: int) -> float:
        """Block until `tokens` fit in the rolling 60-second window. Returns seconds waited."""
        if tpm <= 0:
            return 0.0
        tokens, waited = min(tokens, tpm), 0.0
        while True:
            with self._lock:
                now = self._clock()
                sent = self._sent.setdefault(key, deque())
                while sent and now - sent[0][0] >= 60:
                    sent.popleft()
                if sum(t for _, t in sent) + tokens <= tpm:
                    sent.append((now, tokens))
                    return waited
                pause = min(60 - (now - sent[0][0]) + 0.2, 5.0)
            self._sleep(pause)
            waited += pause


PACER = TokenPacer()


def estimate_tokens(messages: Sequence[BaseMessage], max_tokens: int) -> int:
    """Rough upper estimate of what the provider will count: prompt (~3.5 chars/token) + max_tokens."""
    chars = sum(len(m.content) if isinstance(m.content, str) else len(str(m.content)) for m in messages)
    return int(chars / 4) + 10 * len(messages) + max_tokens


def pace(spec: str, messages: Sequence[BaseMessage], max_tokens: int) -> None:
    waited = PACER.wait(spec, estimate_tokens(messages, max_tokens), get_settings().llm_tpm_limit)
    if waited:
        log.info("Paced %s for %.0fs to stay under the tokens-per-minute limit", spec, waited)


def tier_spec(tier: Tier) -> str:
    s = get_settings()
    return s.llm_fast_model if tier == "fast" else s.llm_model


def model_names() -> dict[str, str]:
    s = get_settings()
    return {"main": s.llm_model, "fast": s.llm_fast_model, "fallback": s.llm_fallback_model}


def _provider(spec: str) -> str:
    return spec.split(":", 1)[0] if ":" in spec else ""


@lru_cache(maxsize=16)
def get_chat_model(spec: str, effort: Optional[str] = None, max_tokens: Optional[int] = None) -> BaseChatModel:
    s = get_settings()
    provider = _provider(spec)
    kwargs: dict = {"timeout": s.llm_timeout_s, "max_retries": 2}
    if provider == "anthropic":
        # No temperature: current Claude models reject sampling params. Thinking stays
        # adaptive (the model default); effort trades depth for cost/latency per tier.
        kwargs["max_tokens"] = max_tokens or 16000
        if effort:
            kwargs["effort"] = effort
    elif provider == "groq":
        # Free tier: 429s are routine, and the SDK waits for Groq's retry-after header,
        # so allow more retries. gpt-oss models are reasoning models: effort bounds how
        # many reasoning tokens they spend (which count against tokens-per-minute).
        kwargs["max_retries"] = 6
        kwargs["max_tokens"] = max_tokens or 4000
        if effort and "gpt-oss" in spec:
            kwargs["reasoning_effort"] = effort
    elif max_tokens:
        kwargs["max_tokens"] = max_tokens
    return init_chat_model(spec, **kwargs)


def structured_method(spec: str) -> str:
    """json_schema where the provider supports it; tool-calling based output otherwise.

    On Groq, json_schema works on gpt-oss / qwen3 / muse models (best-effort mode: our
    schemas have optional fields, which Groq's strict mode does not allow; Pydantic
    validation plus the re-ask loop catch anything off-schema).
    """
    provider = _provider(spec)
    if provider == "groq":
        name = spec.split(":", 1)[1]
        return "json_schema" if any(k in name for k in ("gpt-oss", "qwen3", "muse")) else "function_calling"
    return "json_schema"


def _effort_for(tier: Tier) -> str:
    return "low" if tier == "fast" else get_settings().llm_effort


def _max_tokens_for(tier: Tier) -> int:
    s = get_settings()
    return s.llm_fast_max_tokens if tier == "fast" else s.llm_max_tokens


def structured_call(
    schema: type[T],
    messages: Sequence[BaseMessage],
    *,
    tier: Tier = "main",
    validate: Optional[Callable[[T], list[str]]] = None,
    attempts: int = 2,
    model_spec: Optional[str] = None,
) -> tuple[T, str, list[str]]:
    """Return (parsed, model_spec, unresolved_problems).

    `validate` returns a list of human-readable problems; they are fed back to the model.
    If a schema-valid answer still has problems after all attempts on a model, the best
    answer is returned with its problems so the caller can repair it deterministically
    (for example by dropping an ungrounded insight) instead of failing the whole run.
    """
    s = get_settings()
    specs = [model_spec or tier_spec(tier)]  # model_spec: a different model with this tier's settings
    if s.llm_fallback_model and s.llm_fallback_model not in specs:
        specs.append(s.llm_fallback_model)

    last_error = "no attempt made"
    best: Optional[tuple[T, str, list[str]]] = None
    for spec in specs:
        convo = list(messages)
        for attempt in range(1, attempts + 1):
            try:
                pace(spec, convo, _max_tokens_for(tier))
                model = get_chat_model(spec, _effort_for(tier), _max_tokens_for(tier))
                runnable = model.with_structured_output(schema, method=structured_method(spec), include_raw=True)
                out = runnable.invoke(convo)
            except Exception as exc:  # API error, timeout, refusal, ...
                last_error = f"{spec} attempt {attempt}: {type(exc).__name__}: {exc}"[:500]
                log.warning("LLM call failed: %s", last_error)
                continue

            parsed, raw, parse_err = out.get("parsed"), out.get("raw"), out.get("parsing_error")
            if parse_err is not None or parsed is None:
                problems = [f"output did not match the schema ({parse_err})"]
            else:
                problems = validate(parsed) if validate else []
                if not problems:
                    return parsed, spec, []
                if best is None or len(problems) < len(best[2]):
                    best = (parsed, spec, problems)

            last_error = f"{spec} attempt {attempt}: " + "; ".join(problems)
            log.info("Re-asking after invalid output: %s", last_error)
            if raw is not None:
                convo = convo + [
                    raw,
                    HumanMessage(
                        content="Your previous answer had these problems:\n- "
                        + "\n- ".join(problems)
                        + "\nReturn a corrected, complete answer in the same format."
                    ),
                ]
        if best is not None:
            return best
    raise LLMCallError(last_error)


def tool_calling_model(tools: list) -> object:
    """Main model with tools bound; transparently falls back to the fallback model."""
    s = get_settings()
    primary = get_chat_model(s.llm_model, s.llm_effort, s.llm_max_tokens).bind_tools(tools)
    if s.llm_fallback_model and s.llm_fallback_model != s.llm_model:
        backup = get_chat_model(s.llm_fallback_model, s.llm_effort, s.llm_max_tokens).bind_tools(tools)
        return primary.with_fallbacks([backup])
    return primary
