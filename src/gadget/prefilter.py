"""Cheap keyword gate applied before any Claude call.

A candidate passes if its text contains at least one configured keyword
(case-insensitive, substring match). This is the main cost control — it drops
irrelevant snippets for free before extraction/scoring. An empty keyword list
means "no gate" (everything passes), which is the safe default.
"""

from __future__ import annotations

from .models import RawCandidate


def keyword_match(text: str, keywords: list[str]) -> bool:
    """True if ``text`` contains any keyword (case-insensitive substring)."""
    if not keywords:
        return True
    haystack = text.lower()
    return any(kw.lower() in haystack for kw in keywords if kw.strip())


def prefilter(candidates: list[RawCandidate], keywords: list[str]) -> list[RawCandidate]:
    """Keep only candidates whose text matches at least one keyword."""
    return [c for c in candidates if keyword_match(c.text, keywords)]
