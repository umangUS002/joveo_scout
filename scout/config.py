"""Runtime settings, read once from environment variables (and a local .env file).

Every knob that changes agent behaviour lives here so it can be explained and tuned in
one place. Defaults are chosen for the Adzuna free tier and a short interactive demo.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


DEFAULT_MODEL = "groq:openai/gpt-oss-120b"


# On Groq each model has its own free quota, so main / fast / fallback use three different
# models: three daily token pools instead of one, and a fallback that still has quota left
# when the others run out.


def _on_groq() -> bool:
    """Groq's free tier is ~30 requests and ~8K tokens per minute per model, so a few
    defaults shrink (smaller batches, less parallelism, more turns because gpt-oss makes
    one tool call per turn). Every value can still be overridden by its env variable."""
    return os.getenv("LLM_MODEL", DEFAULT_MODEL).startswith("groq:")


def _pd(groq_value, other_value):
    return groq_value if _on_groq() else other_value


@dataclass(frozen=True)
class Settings:
    # --- LLMs ("provider:model", resolved by langchain's init_chat_model) -----------
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", DEFAULT_MODEL))
    llm_fast_model: str = field(
        default_factory=lambda: os.getenv("LLM_FAST_MODEL", _pd("groq:openai/gpt-oss-20b", "anthropic:claude-haiku-5-5"))
    )
    llm_fallback_model: str = field(
        default_factory=lambda: os.getenv("LLM_FALLBACK_MODEL", _pd("groq:qwen/qwen3.8-27b", "anthropic:claude-sonnet-5-5"))
    )
    llm_effort: str = field(default_factory=lambda: os.getenv("LLM_EFFORT", "medium"))
    llm_timeout_s: float = field(default_factory=lambda: _float("LLM_TIMEOUT_S", 180.0))
    # Output caps include reasoning tokens. On Groq, prompt + cap must stay under the 8K TPM limit.
    llm_max_tokens: int = field(default_factory=lambda: _int("LLM_MAX_TOKENS", _pd(4000, 16000)))
    llm_fast_max_tokens: int = field(default_factory=lambda: _int("LLM_FAST_MAX_TOKENS", _pd(3000, 16000)))
    llm_max_concurrency: int = field(default_factory=lambda: _int("LLM_MAX_CONCURRENCY", _pd(2, 8)))
    # Client-side tokens-per-minute budget per model (0 = off). Groq's free tier allows 8,000 TPM per
    # model and counts input + max_tokens, so pacing below that queues requests instead of hitting 429s.
    llm_tpm_limit: int = field(default_factory=lambda: _int("LLM_TPM_LIMIT", _pd(7000, 0)))
    # Alternate analysis batches between the fast and main models: on Groq each has its own
    # per-minute quota, so this roughly doubles extraction throughput on the free tier.
    analysis_spread_models: bool = field(default_factory=lambda: _bool("ANALYSIS_SPREAD_MODELS", _pd(True, False)))

    # --- Jobs API --------------------------------------------------------------------
    adzuna_app_id: str = field(default_factory=lambda: os.getenv("ADZUNA_APP_ID", ""))
    adzuna_app_key: str = field(default_factory=lambda: os.getenv("ADZUNA_APP_KEY", ""))
    api_timeout_s: float = field(default_factory=lambda: _float("ADZUNA_TIMEOUT_S", 20.0))
    api_min_interval_s: float = field(default_factory=lambda: _float("ADZUNA_MIN_INTERVAL_S", 2.5))
    api_backoff_s: float = field(default_factory=lambda: _float("ADZUNA_BACKOFF_S", 1.5))
    api_max_calls_per_run: int = field(default_factory=lambda: _int("ADZUNA_MAX_CALLS_PER_RUN", 20))
    api_cache_ttl_s: int = field(default_factory=lambda: _int("ADZUNA_CACHE_TTL_S", 6 * 3600))
    cache_dir: str = field(default_factory=lambda: os.getenv("SCOUT_CACHE_DIR", ".cache"))

    # --- Agent policy ----------------------------------------------------------------
    max_clarify_rounds: int = field(default_factory=lambda: _int("MAX_CLARIFY_ROUNDS", 2))
    max_plan_reviews: int = field(default_factory=lambda: _int("MAX_PLAN_REVIEWS", 3))
    max_broaden_retries: int = field(default_factory=lambda: _int("MAX_BROADEN_RETRIES", 2))
    min_relevant_postings: int = field(default_factory=lambda: _int("MIN_RELEVANT_POSTINGS", 25))
    max_search_steps_per_round: int = field(default_factory=lambda: _int("MAX_SEARCH_STEPS_PER_ROUND", _pd(6, 3)))
    max_postings_analysed: int = field(default_factory=lambda: _int("MAX_POSTINGS_ANALYSED", _pd(120, 400)))
    batch_size: int = field(default_factory=lambda: _int("ANALYSIS_BATCH_SIZE", _pd(10, 40)))
    description_chars: int = field(default_factory=lambda: _int("DESCRIPTION_CHARS", _pd(600, 900)))

    # --- Persistence -----------------------------------------------------------------
    store_path: str = field(default_factory=lambda: os.getenv("SCOUT_STORE_PATH", ".data/scout_store.sqlite"))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


# Adzuna serves these country endpoints; each maps to the currency salaries are quoted in.
ADZUNA_COUNTRIES: dict[str, tuple[str, str]] = {
    "gb": ("United Kingdom", "GBP"),
    "us": ("United States", "USD"),
    "at": ("Austria", "EUR"),
    "au": ("Australia", "AUD"),
    "be": ("Belgium", "EUR"),
    "br": ("Brazil", "BRL"),
    "ca": ("Canada", "CAD"),
    "ch": ("Switzerland", "CHF"),
    "de": ("Germany", "EUR"),
    "es": ("Spain", "EUR"),
    "fr": ("France", "EUR"),
    "in": ("India", "INR"),
    "it": ("Italy", "EUR"),
    "mx": ("Mexico", "MXN"),
    "nl": ("Netherlands", "EUR"),
    "nz": ("New Zealand", "NZD"),
    "pl": ("Poland", "PLN"),
    "sg": ("Singapore", "SGD"),
    "za": ("South Africa", "ZAR"),
}


_PROVIDER_KEYS = {"groq": "GROQ_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "google_genai": "GOOGLE_API_KEY"}


def preflight(s: Settings | None = None) -> list[str]:
    """Configuration problems that would make a run useless; shown before starting."""
    s = s or get_settings()
    problems = []
    if not (s.adzuna_app_id and s.adzuna_app_key):
        problems.append("ADZUNA_APP_ID / ADZUNA_APP_KEY are not set (free key: https://developer.adzuna.com/signup).")
    missing: dict[str, list[str]] = {}
    for spec in (s.llm_model, s.llm_fast_model):
        env = _PROVIDER_KEYS.get(spec.split(":", 1)[0])
        if env and not os.getenv(env):
            missing.setdefault(env, []).append(spec)
    problems += [f"{env} is not set (needed for {', '.join(specs)})." for env, specs in missing.items()]
    return problems
