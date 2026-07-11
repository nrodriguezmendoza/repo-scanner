"""Anthropic-backed extraction (and, in M6, scoring).

Uses ``claude-haiku-4-5`` for cheap structured extraction from messy text via
``messages.parse`` + a Pydantic schema. Per the Claude API rules: Haiku does not
take an ``effort`` param, and we never set ``temperature``/``budget_tokens``.

The underlying ``anthropic.Anthropic`` client is injectable so tests run without
network or an API key.
"""

from __future__ import annotations

import logging

import anthropic
from pydantic import BaseModel, ValidationError

from .models import Opportunity, OpportunityType

log = logging.getLogger(__name__)

HAIKU_MODEL = "claude-haiku-4-5"
OPUS_MODEL = "claude-opus-4-8"
MAX_EXTRACT_CHARS = 6000  # cap input chars per snippet
MAX_EXTRACT_TOKENS = 2048  # output budget; chunking keeps each call well under this

# Errors from a single Claude call that should be logged and skipped rather than
# crashing the whole (unattended) run: API failures and truncated/invalid output.
_RECOVERABLE = (anthropic.APIError, ValidationError, ValueError)


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, float(x)))

_EXTRACT_SYSTEM = """You extract concrete opportunities (jobs, internships, \
fellowships, scholarships, hackathons, conferences, or women-in-tech programs) \
from the provided text, which comes from a GitHub repository.

Rules:
- Return one entry per DISTINCT concrete opportunity you can identify.
- If the text is just a description of a repo/list with no specific opportunity, \
return an empty list.
- For each field that is NOT explicitly present in the text, return null. NEVER \
guess or invent a date, deadline, or link.
- `type` must be one of: internship, fellowship, scholarship, hackathon, \
conference, women_in_tech, other.
- Keep `title` concise (the role/program name, optionally with the organization).
"""


class _ExtractedOpp(BaseModel):
    title: str
    type: str = "other"
    link: str | None = None
    date_opened: str | None = None
    deadline: str | None = None


class _Extraction(BaseModel):
    opportunities: list[_ExtractedOpp]


_PRESCORE_INSTRUCTIONS = """You are quickly screening opportunities for relevance \
to the person described below. Output a relevance score from 0.0 (irrelevant) to \
1.0 (clearly relevant), plus a one-line reason. Be generous at this stage — this \
is a cheap first pass, and a more careful judge runs afterward."""

_MATCH_INSTRUCTIONS = """You are carefully judging whether a specific opportunity \
is a good match for the person described below.

Consider their field weighting, what they want prioritized, and especially their \
eligibility notes (including internship timing). Output:
- `score`: 0.0-1.0 overall match quality for THIS person.
- `eligible`: true only if the person plausibly qualifies (respect the eligibility \
notes — e.g. do not mark a seniors-only or wrong-cycle internship eligible).
- `reason`: one concise sentence a busy student can skim, saying why it fits (or not)."""


class _PreScore(BaseModel):
    relevance: float
    reason: str = ""


class _Match(BaseModel):
    score: float
    eligible: bool
    reason: str


def _opp_to_text(opp: Opportunity) -> str:
    parts = [
        f"Title: {opp.title}",
        f"Type: {opp.type.value}",
        f"Date opened: {opp.date_opened or 'not stated'}",
        f"Deadline: {opp.deadline or 'not stated'}",
        f"Link: {opp.link or 'none'}",
        f"Source repo: {opp.source_repo or 'unknown'}",
    ]
    if opp.raw_text:
        parts.append(f"Context: {opp.raw_text[:800]}")
    return "\n".join(parts)


def _profile_system(instructions: str, profile_text: str) -> list[dict]:
    """System block carrying the profile, marked cacheable so it's reused across
    the many scoring calls in a single run (prompt caching)."""
    return [
        {
            "type": "text",
            "text": f"{instructions}\n\nPERSON PROFILE:\n{profile_text}",
            "cache_control": {"type": "ephemeral"},
        }
    ]


class ClaudeClient:
    def __init__(
        self,
        api_key: str | None = None,
        *,
        client: anthropic.Anthropic | None = None,
    ) -> None:
        self._client = client or anthropic.Anthropic(api_key=api_key)

    def extract_opportunities(
        self, text: str, source_repo: str | None = None, url: str | None = None
    ) -> list[Opportunity]:
        """Extract structured opportunities from free-form text via Claude Haiku."""
        snippet = (text or "").strip()
        if not snippet:
            return []
        try:
            resp = self._client.messages.parse(
                model=HAIKU_MODEL,
                max_tokens=MAX_EXTRACT_TOKENS,
                system=_EXTRACT_SYSTEM,
                messages=[{"role": "user", "content": snippet[:MAX_EXTRACT_CHARS]}],
                output_format=_Extraction,
            )
        except _RECOVERABLE as exc:
            log.warning("extraction failed for %s (skipping): %s", source_repo, exc)
            return []
        parsed = resp.parsed_output
        if parsed is None:
            return []
        out: list[Opportunity] = []
        for e in parsed.opportunities:
            if not e.title or not e.title.strip():
                continue
            out.append(
                Opportunity(
                    title=e.title.strip(),
                    type=OpportunityType.coerce(e.type),
                    link=e.link or url,
                    date_opened=e.date_opened,
                    deadline=e.deadline,
                    source_repo=source_repo,
                    raw_text=snippet[:1000],
                )
            )
        return out

    def prescore(self, profile_text: str, opp: Opportunity) -> float:
        """Cheap Haiku relevance pass; returns a clamped 0-1 score (0.0 on error)."""
        try:
            resp = self._client.messages.parse(
                model=HAIKU_MODEL,
                max_tokens=256,
                system=_profile_system(_PRESCORE_INSTRUCTIONS, profile_text),
                messages=[{"role": "user", "content": _opp_to_text(opp)}],
                output_format=_PreScore,
            )
        except _RECOVERABLE as exc:
            log.warning("prescore failed for %r (skipping): %s", opp.title, exc)
            return 0.0
        parsed = resp.parsed_output
        return _clamp01(parsed.relevance) if parsed else 0.0

    def match(self, profile_text: str, opp: Opportunity) -> tuple[float, str, bool]:
        """Careful Opus judgment; returns (score 0-1, reason, eligible)."""
        try:
            # No adaptive thinking: this is a bounded score+eligibility judgment, and
            # structured output keeps the response tight — thinking would add latency
            # and cost for little gain. (Opus 4.8 accepts an omitted thinking param.)
            resp = self._client.messages.parse(
                model=OPUS_MODEL,
                max_tokens=1024,
                system=_profile_system(_MATCH_INSTRUCTIONS, profile_text),
                messages=[{"role": "user", "content": _opp_to_text(opp)}],
                output_format=_Match,
            )
        except _RECOVERABLE as exc:
            log.warning("match failed for %r (skipping): %s", opp.title, exc)
            return 0.0, "scoring error", False
        parsed = resp.parsed_output
        if parsed is None:
            return 0.0, "no judgment returned", False
        return _clamp01(parsed.score), parsed.reason, bool(parsed.eligible)
