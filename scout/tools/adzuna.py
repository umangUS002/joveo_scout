"""Adzuna jobs API client.

Robustness features, each mapped to an edge case in the brief:
* Rate limits  - a client-side minimum interval between calls (free tier is ~25/min) and
                 honouring Retry-After on HTTP 429.
* Timeouts     - per-request timeout; timeouts and 5xx are retried with exponential backoff.
* Errors       - 4xx (bad keys, bad params) are not retried; they raise AdzunaError with a
                 readable message that the tool hands back to the model instead of crashing.
* Cost / quota - responses are cached on disk for a few hours, so re-runs and demos do not
                 burn the daily quota.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import httpx
from tenacity import Retrying, retry_if_exception_type, stop_after_attempt, wait_exponential

from scout.config import ADZUNA_COUNTRIES, get_settings
from scout.models import Posting

log = logging.getLogger(__name__)

BASE_URL = "https://api.adzuna.com/v1/api/jobs"
RESULTS_PER_PAGE = 50  # Adzuna maximum


class AdzunaError(RuntimeError):
    """Non-retryable API problem (bad credentials, bad parameters, exhausted retries)."""


class _Retryable(RuntimeError):
    def __init__(self, msg: str, retry_after: Optional[float] = None):
        super().__init__(msg)
        self.retry_after = retry_after


@dataclass
class SearchResult:
    postings: list[Posting]
    total_available: Optional[int]
    cached: bool
    elapsed_ms: int


def _to_float(v: Any) -> Optional[float]:
    try:
        f = float(v)
        return f if f > 0 else None
    except (TypeError, ValueError):
        return None


def _parse_posting(raw: dict, found_by: str) -> Optional[Posting]:
    if not raw.get("id") or not raw.get("title"):
        return None
    created = None
    if raw.get("created"):
        try:
            created = datetime.fromisoformat(str(raw["created"]).replace("Z", "+00:00"))
        except ValueError:
            created = None
    loc = raw.get("location") or {}
    return Posting(
        id=str(raw["id"]),
        title=" ".join(str(raw.get("title", "")).split()),
        company=((raw.get("company") or {}).get("display_name") or "Unknown").strip(),
        location=(loc.get("display_name") or "").strip(),
        area=[str(a) for a in (loc.get("area") or [])],
        description=" ".join(str(raw.get("description", "")).split()),
        created=created,
        url=raw.get("redirect_url") or "",
        salary_min=_to_float(raw.get("salary_min")),
        salary_max=_to_float(raw.get("salary_max")),
        # Adzuna fills salaries it *estimates* and flags them with salary_is_predicted="1".
        # Those are not employer-disclosed pay, so analysis excludes them.
        salary_is_predicted=str(raw.get("salary_is_predicted", "0")) in {"1", "true", "True"},
        contract_type=raw.get("contract_type"),
        contract_time=raw.get("contract_time"),
        category=(raw.get("category") or {}).get("label"),
        found_by=found_by,
    )


class AdzunaClient:
    def __init__(self, transport: Optional[httpx.BaseTransport] = None):
        s = get_settings()
        self.app_id, self.app_key = s.adzuna_app_id, s.adzuna_app_key
        self.min_interval = s.api_min_interval_s
        self.cache_ttl = s.api_cache_ttl_s
        self.backoff_s = s.api_backoff_s
        self.cache_dir = Path(s.cache_dir) / "adzuna"
        self._http = httpx.Client(timeout=s.api_timeout_s, transport=transport)
        self._lock = threading.Lock()
        self._last_call = 0.0

    @property
    def configured(self) -> bool:
        return bool(self.app_id and self.app_key)

    # ---- cache ------------------------------------------------------------------------
    def _cache_path(self, key: dict) -> Path:
        digest = hashlib.sha1(json.dumps(key, sort_keys=True).encode()).hexdigest()
        return self.cache_dir / f"{digest}.json"

    def _cache_get(self, key: dict) -> Optional[dict]:
        if self.cache_ttl <= 0:
            return None
        path = self._cache_path(key)
        if path.exists() and time.time() - path.stat().st_mtime < self.cache_ttl:
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return None
        return None

    def _cache_put(self, key: dict, data: dict) -> None:
        if self.cache_ttl <= 0:
            return
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            self._cache_path(key).write_text(json.dumps(data), encoding="utf-8")
        except OSError:
            pass

    # ---- HTTP ---------------------------------------------------------------------------
    def _throttle(self) -> None:
        with self._lock:
            wait = self.min_interval - (time.monotonic() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()

    def _get(self, url: str, params: dict) -> dict:
        """GET with up to 4 attempts and exponential backoff on 429/5xx/timeouts."""
        retrying = Retrying(
            retry=retry_if_exception_type((_Retryable, httpx.TimeoutException, httpx.TransportError)),
            stop=stop_after_attempt(4),
            wait=wait_exponential(multiplier=self.backoff_s, min=self.backoff_s, max=20),
            reraise=True,
        )
        return retrying(self._get_once, url, params)

    def _get_once(self, url: str, params: dict) -> dict:
        self._throttle()
        resp = self._http.get(url, params=params)
        if resp.status_code == 429 or resp.status_code >= 500:
            retry_after = resp.headers.get("Retry-After")
            if retry_after and retry_after.isdigit():
                time.sleep(min(int(retry_after), 30))
            raise _Retryable(f"HTTP {resp.status_code}")
        if resp.status_code in (401, 403):
            raise AdzunaError("Adzuna rejected the credentials (check ADZUNA_APP_ID / ADZUNA_APP_KEY).")
        if resp.status_code >= 400:
            raise AdzunaError(f"Adzuna returned HTTP {resp.status_code}: {resp.text[:200]}")
        try:
            return resp.json()
        except json.JSONDecodeError as exc:
            raise _Retryable("Malformed JSON from Adzuna") from exc

    def search(
        self,
        *,
        country: str,
        what: str,
        where: str = "",
        page: int = 1,
        max_days_old: int = 30,
        title_only: bool = True,
        what_exclude: str = "",
        distance_km: Optional[int] = None,
    ) -> SearchResult:
        country = (country or "").lower()
        if country not in ADZUNA_COUNTRIES:
            raise AdzunaError(
                f"Country '{country}' is not covered by Adzuna. Supported: {', '.join(sorted(ADZUNA_COUNTRIES))}."
            )
        if not self.configured:
            raise AdzunaError("Jobs API is not configured: set ADZUNA_APP_ID and ADZUNA_APP_KEY in .env.")

        params: dict[str, Any] = {
            "results_per_page": RESULTS_PER_PAGE,
            "max_days_old": max_days_old,
            "sort_by": "date",
            "content-type": "application/json",
        }
        # `title_only` is Adzuna's "keywords that must appear in the title" parameter. `what`
        # is always sent too, so results stay keyword-filtered even if title_only were ignored.
        params["what"] = what
        if title_only:
            params["title_only"] = what
        if where:
            params["where"] = where
        if what_exclude:
            params["what_exclude"] = what_exclude
        if distance_km and where:
            params["distance"] = int(distance_km)

        cache_key = {"country": country, "page": page, **params}
        started = time.monotonic()
        data = self._cache_get(cache_key)
        cached = data is not None
        if data is None:
            url = f"{BASE_URL}/{country}/search/{max(1, int(page))}"
            try:
                data = self._get(url, {"app_id": self.app_id, "app_key": self.app_key, **params})
            except _Retryable as exc:
                raise AdzunaError(f"Adzuna unavailable after retries ({exc}).") from exc
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                raise AdzunaError(f"Network problem reaching Adzuna after retries ({type(exc).__name__}).") from exc
            self._cache_put(cache_key, data)

        postings = [p for raw in data.get("results", []) if (p := _parse_posting(raw, what))]
        return SearchResult(
            postings=postings,
            total_available=data.get("count"),
            cached=cached,
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )


_client: Optional[AdzunaClient] = None


def get_client() -> AdzunaClient:
    global _client
    if _client is None:
        _client = AdzunaClient()
    return _client


def set_client(client: Optional[AdzunaClient]) -> None:
    """Test hook: inject a client with a mock transport."""
    global _client
    _client = client
