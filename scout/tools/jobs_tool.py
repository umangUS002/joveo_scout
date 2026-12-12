"""The jobs API as a LangChain tool, bound to the model during the search step.

`response_format="content_and_artifact"` splits the result in two:
* content  - a short text summary the *model* reads (counts, sample titles, errors), so the
             tool-calling conversation stays small even after hundreds of postings;
* artifact - the full parsed postings, which the graph stores in state for analysis.
The tool never raises: API failures come back as an ERROR summary the model can react to.
"""

from __future__ import annotations

from collections import Counter
from typing import Optional

from langchain_core.tools import tool

from scout.tools.adzuna import AdzunaError, get_client


@tool(response_format="content_and_artifact", parse_docstring=True)
def search_jobs(
    what: str,
    country: str,
    where: str = "",
    page: int = 1,
    max_days_old: int = 30,
    title_only: bool = True,
    what_exclude: str = "",
    distance_km: Optional[int] = None,
) -> tuple[str, dict]:
    """Search live job postings (Adzuna). Returns up to 50 postings per call, newest first.

    Args:
        what: Job-title keywords, e.g. "data analyst". Keep it to the title words.
        country: Two-letter Adzuna country code from the search plan (gb, us, in, de, ...).
        where: City or region, e.g. "Bangalore" or "Texas". Empty string = whole country.
        page: Result page (1-based). Request page 2+ only when page 1 was full (50) and you
            still need more postings.
        max_days_old: Only return postings at most this many days old.
        title_only: True = keywords must appear in the job title (precise). False = match
            anywhere in the posting (broader, noisier).
        what_exclude: Space-separated words to exclude, e.g. "civil mechanical".
        distance_km: Radius around `where` in km (optional).
    """
    args = {
        "what": what, "country": country, "where": where, "page": page,
        "max_days_old": max_days_old, "title_only": title_only,
        "what_exclude": what_exclude, "distance_km": distance_km,
    }
    try:
        result = get_client().search(**args)
    except AdzunaError as exc:
        return f"ERROR: {exc}", {"args": args, "postings": [], "error": str(exc)}

    n = len(result.postings)
    titles = Counter(p.title for p in result.postings).most_common(6)
    sample = "; ".join(f"{t} (x{c})" if c > 1 else t for t, c in titles) or "none"
    total = f"{result.total_available:,}" if result.total_available is not None else "unknown"
    content = (
        f"'{what}' in '{where or country.upper()}' page {page}: {n} postings returned "
        f"(Adzuna reports {total} matching ads in total). Sample titles: {sample}."
    )
    if n == 0:
        content += " No results: consider broader keywords or location."
    return content, {
        "args": args,
        "postings": result.postings,
        "total_available": result.total_available,
        "cached": result.cached,
        "elapsed_ms": result.elapsed_ms,
        "error": None,
    }
