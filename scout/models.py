"""Pydantic schemas.

Three groups:
1. LLM-facing schemas: what a model must return (structured output). They are kept
   flat and free of numeric/length constraints, which structured-output backends do not
   all support. Limits are enforced by validators after parsing.
2. Records: data the graph produces deterministically (postings, stats, facts).
3. The final MarketBrief, serialised to JSON and rendered to Markdown.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

Seniority = Literal["intern", "junior", "mid", "senior", "lead", "any"]
WorkMode = Literal["remote", "hybrid", "onsite", "any"]
Confidence = Literal["High", "Medium", "Low"]
OutlookRating = Literal["Favourable", "Competitive", "Hard to fill"]
Period = Literal["hour", "day", "week", "month", "year"]


# ----------------------------------------------------------------------------------
# 1. LLM-facing schemas
# ----------------------------------------------------------------------------------
class HiringRequest(BaseModel):
    """The normalised hiring request, as understood so far."""

    role: str = Field(description="Normalised role title, e.g. 'Data Analyst'. Empty if unknown.")
    location: str = Field(description="City/region as the user meant it, e.g. 'Bangalore'. Empty if unknown.")
    country_code: Optional[str] = Field(
        default=None, description="Two-letter Adzuna country code (gb, us, in, de, ...) or null if unknown."
    )
    seniority: Seniority = Field(default="any", description="Requested seniority, 'any' if unspecified.")
    work_mode: WorkMode = Field(default="any", description="remote / hybrid / onsite, 'any' if unspecified.")
    currency: Optional[str] = Field(default=None, description="ISO currency the user wants pay reported in, or null.")
    extra_details: Optional[str] = Field(
        default=None, description="Other constraints worth keeping (industry, must-have skills, contract type)."
    )

    @field_validator("country_code")
    @classmethod
    def _lower(cls, v: Optional[str]) -> Optional[str]:
        return v.strip().lower() if v else v

    @field_validator("currency")
    @classmethod
    def _upper(cls, v: Optional[str]) -> Optional[str]:
        return v.strip().upper() if v else v


class ClarifyingQuestion(BaseModel):
    id: str = Field(description="Short id such as 'q1'.")
    question: str = Field(description="One targeted question the user can answer in a few words.")
    why: str = Field(description="What the answer changes in the search, in under 15 words.")
    options: list[str] = Field(default_factory=list, description="2-4 likely answers the user can pick from.")


class ClarityAssessment(BaseModel):
    """Output of the assess node: the parsed request and whether it is clear enough."""

    request: HiringRequest
    is_clear: bool = Field(description="True only if role AND location are specific enough to search.")
    ambiguities: list[str] = Field(default_factory=list, description="What is still ambiguous, if anything.")
    questions: list[ClarifyingQuestion] = Field(
        default_factory=list, description="1-3 questions when is_clear is false; empty otherwise."
    )
    assumptions: list[str] = Field(
        default_factory=list, description="Assumptions made to fill gaps (e.g. 'Texas = whole state')."
    )

    @field_validator("questions")
    @classmethod
    def _cap_questions(cls, v: list[ClarifyingQuestion]) -> list[ClarifyingQuestion]:
        return v[:3]


class SearchPlan(BaseModel):
    title_variants: list[str] = Field(description="2-5 job-title search strings, most common first.")
    location: str = Field(description="Adzuna 'where' value. Empty string means the whole country.")
    country_code: str = Field(description="Two-letter Adzuna country code.")
    distance_km: Optional[int] = Field(default=None, description="Search radius around location in km, or null.")
    max_days_old: int = Field(default=30, description="Only postings newer than this many days.")
    target_postings: int = Field(default=150, description="Unique postings to aim for (50-300).")
    title_must_match: list[list[str]] = Field(
        description=(
            "Relevance rule on posting titles: a list of keyword groups. A posting is relevant when its "
            "title contains at least one keyword from EVERY group (whole-word, case-insensitive). "
            "Example for Data Analyst: [['data','analytics','bi','business intelligence','reporting'],"
            "['analyst']]."
        )
    )
    exclude_keywords: list[str] = Field(
        default_factory=list, description="Title words that mark an irrelevant posting (e.g. 'civil' for software)."
    )
    broader_titles: list[str] = Field(
        default_factory=list,
        description="Extra phrasings/adjacent titles to add if too few postings are found; they must still "
        "satisfy title_must_match.",
    )
    broader_location: str = Field(
        default="", description="Wider area to use on the last retry (region or '' for whole country)."
    )
    rationale: str = Field(description="One or two sentences explaining the plan.")

    @field_validator("country_code")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.strip().lower()

    @field_validator("title_variants")
    @classmethod
    def _cap_titles(cls, v: list[str]) -> list[str]:
        seen: list[str] = []
        for t in v:
            t = t.strip()
            if t and t.lower() not in {s.lower() for s in seen}:
                seen.append(t)
        return seen[:6]

    @field_validator("target_postings")
    @classmethod
    def _clamp_target(cls, v: int) -> int:
        return max(30, min(int(v), 400))

    @field_validator("max_days_old")
    @classmethod
    def _clamp_days(cls, v: int) -> int:
        return max(3, min(int(v), 90))


class SalaryMention(BaseModel):
    min: Optional[float] = Field(default=None, description="Lower bound as a plain number, e.g. 45000.")
    max: Optional[float] = Field(default=None, description="Upper bound as a plain number, or null.")
    currency: Optional[str] = Field(default=None, description="ISO code if stated or obvious, else null.")
    period: Optional[Period] = Field(default=None, description="Pay period if stated, else null.")


class PostingSignals(BaseModel):
    """What the LLM extracts from one posting."""

    posting_id: str
    skills: list[str] = Field(
        default_factory=list,
        description="Skills/tools/qualifications explicitly required, canonical names (e.g. 'PostgreSQL').",
    )
    seniority: Literal["intern", "junior", "mid", "senior", "lead", "unspecified"] = "unspecified"
    work_mode: Literal["remote", "hybrid", "onsite", "unspecified"] = "unspecified"
    salary_in_text: Optional[SalaryMention] = Field(
        default=None, description="Pay stated in the description text, only if explicitly written."
    )


class BatchExtraction(BaseModel):
    postings: list[PostingSignals]


class InsightDraft(BaseModel):
    statement: str = Field(description="One specific finding. Copy numbers exactly from the facts table.")
    fact_ids: list[str] = Field(description="IDs of the facts that support the statement, e.g. ['C2','D1'].")


class BriefDraft(BaseModel):
    """What the brief-writing LLM returns. Numbers are attached afterwards from the facts table."""

    summary: str = Field(description="2-3 sentences on the market for this role and location.")
    insights: list[InsightDraft] = Field(description="4-7 insights, each grounded in fact ids.")
    suggested_job_title: str = Field(description="Title to advertise, ideally the most common real title.")
    title_rationale: str = Field(description="One sentence on why this title.")
    lead_skills: list[str] = Field(description="3-6 skills to lead the JD with, chosen from the skills facts.")
    outlook: OutlookRating
    outlook_reason: str = Field(description="One line citing the signals behind the rating.")
    caveats: list[str] = Field(default_factory=list, description="Data limitations a client should know.")


# ----------------------------------------------------------------------------------
# 2. Records produced by the graph
# ----------------------------------------------------------------------------------
class QAPair(BaseModel):
    round: int
    question: str
    answer: str


class Posting(BaseModel):
    id: str
    title: str
    company: str = "Unknown"
    location: str = ""
    area: list[str] = Field(default_factory=list)
    description: str = ""
    created: Optional[datetime] = None
    url: str = ""
    salary_min: Optional[float] = None
    salary_max: Optional[float] = None
    salary_is_predicted: bool = False
    contract_type: Optional[str] = None
    contract_time: Optional[str] = None
    category: Optional[str] = None
    found_by: str = ""  # the query that surfaced it


class FetchLogEntry(BaseModel):
    round: int
    query: str
    where: str
    page: int
    title_only: bool
    status: Literal["ok", "cached", "error", "skipped"]
    returned: int = 0
    new_unique: int = 0
    total_available: Optional[int] = None
    error: Optional[str] = None
    elapsed_ms: int = 0


class BroadeningStep(BaseModel):
    step: int
    reason: str
    changes: list[str]
    widened_location: bool = False


class BatchResult(BaseModel):
    batch_id: int
    posting_ids: list[str]
    signals: list[PostingSignals] = Field(default_factory=list)
    ok: bool = True
    model: str = ""
    error: Optional[str] = None


class SkillStat(BaseModel):
    name: str
    count: int
    share: float
    variants: list[str] = Field(default_factory=list)
    example_posting_ids: list[str] = Field(default_factory=list)


class CountStat(BaseModel):
    name: str
    count: int
    share: float


class SalaryStats(BaseModel):
    currency: str
    period: Literal["year"] = "year"
    n_postings: int
    n_disclosed: int
    disclosure_rate: float
    n_predicted_excluded: int = 0
    n_period_converted: int = 0
    n_from_text: int = 0
    n_fx_converted: int = 0
    median: Optional[float] = None
    p25: Optional[float] = None
    p75: Optional[float] = None
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    notes: list[str] = Field(default_factory=list)


class DemandStats(BaseModel):
    n_fetched: int
    n_relevant: int
    n_analysed: int
    total_available: Optional[int] = None
    posted_last_7d: int = 0
    posted_last_30d: int = 0
    newest_only: bool = False  # more ads matched than were analysed, newest first
    median_age_days: Optional[float] = None
    distinct_employers: int = 0
    top_employers: list[CountStat] = Field(default_factory=list)
    top_titles: list[CountStat] = Field(default_factory=list)
    work_mode_mix: list[CountStat] = Field(default_factory=list)
    seniority_mix: list[CountStat] = Field(default_factory=list)


class Fact(BaseModel):
    """One computed, citable number. Insights must reference facts by id."""

    id: str
    category: Literal["demand", "compensation", "skills", "mix", "titles"]
    label: str
    value: str
    n_postings: int
    confidence: Confidence
    basis: str


class MarketStats(BaseModel):
    demand: DemandStats
    salary: SalaryStats
    skills: list[SkillStat]
    n_with_signals: int
    failed_batches: int
    facts: list[Fact]
    outlook_signals: dict[str, str]
    heuristic_outlook: OutlookRating
    heuristic_reason: str


# ----------------------------------------------------------------------------------
# 3. The market brief
# ----------------------------------------------------------------------------------
class Insight(BaseModel):
    statement: str
    category: str
    confidence: Confidence
    evidence_postings: int
    fact_ids: list[str]


class SalaryBand(BaseModel):
    currency: str
    period: Literal["year"] = "year"
    low: float
    high: float
    basis: str
    confidence: Confidence


class Recommendations(BaseModel):
    job_title: str
    title_rationale: str
    salary_band: Optional[SalaryBand] = None
    salary_band_note: Optional[str] = None
    lead_skills: list[str]


class HiringOutlook(BaseModel):
    rating: OutlookRating
    reason: str


class EvidencePosting(BaseModel):
    id: str
    title: str
    company: str
    location: str
    created: Optional[str] = None
    salary: Optional[str] = None
    url: str


class RunNotes(BaseModel):
    thread_id: str
    generated_at: str
    data_source: str
    models: dict[str, str]
    questions_asked: list[QAPair]
    plan_feedback: list[str]
    search_plan: dict
    postings_fetched: int
    postings_relevant: int
    postings_analysed: int
    api_calls: int
    api_errors: list[str]
    broadening_steps: list[BroadeningStep]
    assumptions: list[str]
    warnings: list[str]
    confidence_policy: str


class MarketBrief(BaseModel):
    role: str
    location: str
    country: str
    summary: str
    insights: list[Insight]
    recommendations: Recommendations
    hiring_outlook: HiringOutlook
    market_snapshot: dict
    top_skills: list[SkillStat]
    top_employers: list[CountStat]
    caveats: list[str]
    run_notes: RunNotes
    evidence: list[EvidencePosting]
