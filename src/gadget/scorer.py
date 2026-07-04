"""Two-stage scoring funnel: Haiku pre-score gate, then Opus final match.

The Haiku pre-score is cheap and drops clearly-irrelevant opportunities before
the more expensive Opus call ever runs. An opportunity is kept only if it clears
the pre-score gate, is judged eligible, and clears the final match threshold.
Results come back sorted best-first.
"""

from __future__ import annotations

import logging
from typing import Protocol

from .models import Opportunity, Profile, ScoredOpportunity, Thresholds

log = logging.getLogger(__name__)


class Scorer(Protocol):
    """The slice of ClaudeClient that scorer needs (eases testing)."""

    def prescore(self, profile_text: str, opp: Opportunity) -> float: ...

    def match(self, profile_text: str, opp: Opportunity) -> tuple[float, str, bool]: ...


def score_opportunities(
    opportunities: list[Opportunity],
    profile: Profile,
    client: Scorer,
    thresholds: Thresholds,
) -> list[ScoredOpportunity]:
    profile_text = profile.render()
    kept: list[ScoredOpportunity] = []
    for opp in opportunities:
        pre = client.prescore(profile_text, opp)
        if pre < thresholds.prescore_min:
            continue  # cheap gate: skip the expensive Opus call entirely
        score, reason, eligible = client.match(profile_text, opp)
        if eligible and score >= thresholds.match_min:
            kept.append(
                ScoredOpportunity(
                    opportunity=opp,
                    score=score,
                    eligible=eligible,
                    reason=reason,
                    prescore=pre,
                )
            )
    kept.sort(key=lambda s: s.score, reverse=True)
    log.info("scored %d opportunities -> %d matched", len(opportunities), len(kept))
    return kept
