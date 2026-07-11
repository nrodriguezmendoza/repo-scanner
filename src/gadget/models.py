"""Typed data models for the pipeline.

These are the objects that flow between stages: a raw ``Opportunity`` extracted
from a repo, and a ``ScoredOpportunity`` once Claude has judged it against the
``Profile``. ``SourcesConfig`` mirrors ``config/sources.yaml``.
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class OpportunityType(str, Enum):
    """Coarse category used to group the email digest."""

    INTERNSHIP = "internship"
    FELLOWSHIP = "fellowship"
    SCHOLARSHIP = "scholarship"
    HACKATHON = "hackathon"
    CONFERENCE = "conference"
    WOMEN_IN_TECH = "women_in_tech"
    OTHER = "other"

    @classmethod
    def coerce(cls, value: str | None) -> "OpportunityType":
        """Best-effort map an arbitrary string to a known type, defaulting to OTHER."""
        if not value:
            return cls.OTHER
        key = value.strip().lower().replace(" ", "_").replace("-", "_")
        for member in cls:
            if member.value == key:
                return member
        return cls.OTHER


class Opportunity(BaseModel):
    """A single opportunity extracted from a source, before scoring.

    Date fields are kept as free-form strings (e.g. "2027-06-01", "Rolling",
    "March 15") — GitHub sources are inconsistent, and we never fabricate a date.
    ``None`` means "not stated" and renders as "Not specified" in the email.
    """

    title: str
    type: OpportunityType = OpportunityType.OTHER
    link: str | None = None
    date_opened: str | None = None
    deadline: str | None = None
    source_repo: str | None = Field(
        default=None, description="owner/name the opportunity was discovered in"
    )
    raw_text: str | None = Field(
        default=None, description="original snippet, kept for scoring context"
    )


class RawCandidate(BaseModel):
    """A chunk of text discovered in a repo, before any extraction.

    One README, one issue, or one search hit becomes a candidate. ``prefilter``
    decides which of these are worth sending to extraction.
    """

    source_repo: str = Field(description="owner/name")
    url: str = Field(description="link back to the source (repo, issue, or file)")
    text: str = Field(description="the discovered content to scan")
    kind: str = Field(description="readme | issue | repo_search")


class ScoredOpportunity(BaseModel):
    """An ``Opportunity`` after the Claude matching stage."""

    opportunity: Opportunity
    score: float = Field(ge=0.0, le=1.0, description="Opus final match score 0-1")
    eligible: bool = Field(description="whether the profile is eligible for this opportunity")
    reason: str = Field(description="one-line explanation of the match")
    prescore: float | None = Field(
        default=None, ge=0.0, le=1.0, description="Haiku pre-score, if run"
    )


class Profile(BaseModel):
    """The user profile from ``config/profile.yaml``.

    Extra keys in the YAML are preserved (``model_config`` allows them) so the
    file can carry free-form context without breaking loading.
    """

    model_config = {"extra": "allow"}

    summary: str = ""
    weighting: dict[str, list[str]] = Field(default_factory=dict)
    prioritize: list[str] = Field(default_factory=list)
    eligibility_notes: str = ""
    nice_to_have: list[str] = Field(default_factory=list)

    def render(self) -> str:
        """Render the profile as plain text for a Claude prompt."""
        lines: list[str] = []
        if self.summary:
            lines.append(self.summary.strip())
        for label, items in self.weighting.items():
            if items:
                lines.append(f"\nWeighted {label}:")
                lines.extend(f"  - {it}" for it in items)
        if self.prioritize:
            lines.append("\nPrioritize:")
            lines.extend(f"  - {it}" for it in self.prioritize)
        if self.eligibility_notes:
            lines.append(f"\nEligibility notes:\n{self.eligibility_notes.strip()}")
        if self.nice_to_have:
            lines.append("\nNice to have:")
            lines.extend(f"  - {it}" for it in self.nice_to_have)
        return "\n".join(lines).strip()


class Thresholds(BaseModel):
    prescore_min: float = 0.5
    match_min: float = 0.7


class Limits(BaseModel):
    max_search_pages_per_query: int = 3
    max_candidates: int = 300
    # Hard ceiling on expensive Opus match calls per run (cost cap). Extra new
    # opportunities beyond this are deferred to the next run, not dropped.
    max_scored_per_run: int = 60


class SourcesConfig(BaseModel):
    """Mirrors ``config/sources.yaml``."""

    thresholds: Thresholds = Field(default_factory=Thresholds)
    send_on_empty: bool = True
    seed_repos: list[str] = Field(default_factory=list)
    search_queries: list[str] = Field(default_factory=list)
    keyword_prefilter: list[str] = Field(default_factory=list)
    limits: Limits = Field(default_factory=Limits)
