"""Two-stage scoring funnel: Haiku pre-score gate, then Opus final match.

The Haiku pre-score is cheap and drops clearly-irrelevant opportunities before
the more expensive Opus call ever runs. An opportunity is kept only if it clears
the pre-score gate, is judged eligible, and clears the final match threshold.

``max_matches`` caps the number of expensive Opus calls per run (a cost ceiling).
When the cap is hit, remaining opportunities are *deferred* — reported in
``ScoreOutcome.deferred`` and, crucially, NOT included in ``processed`` — so the
caller leaves them unseen and reconsiders them on the next run rather than
silently dropping them forever.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Protocol

from .models import Opportunity, Profile, ScoredOpportunity, Thresholds

log = logging.getLogger(__name__)


class Scorer(Protocol):
    """The slice of ClaudeClient that scorer needs (eases testing)."""

    def prescore(self, profile_text: str, opp: Opportunity) -> float: ...

    def match(self, profile_text: str, opp: Opportunity) -> tuple[float, str, bool]: ...


@dataclass
class ScoreOutcome:
    matched: list[ScoredOpportunity] = field(default_factory=list)
    processed: list[Opportunity] = field(default_factory=list)  # judged this run -> mark seen
    deferred: int = 0  # skipped by the per-run cap -> leave unseen for next run


def score_opportunities(
    opportunities: list[Opportunity],
    profile: Profile,
    client: Scorer,
    thresholds: Thresholds,
    *,
    max_matches: int | None = None,
) -> ScoreOutcome:
    profile_text = profile.render()
    outcome = ScoreOutcome()
    match_count = 0
    for opp in opportunities:
        # Cost ceiling: stop before an Opus call once the cap is reached. Everything
        # not yet processed is deferred (left unseen) rather than dropped.
        if max_matches is not None and match_count >= max_matches:
            break
        pre = client.prescore(profile_text, opp)
        outcome.processed.append(opp)
        if pre < thresholds.prescore_min:
            continue  # cheap gate: skip the expensive Opus call entirely
        score, reason, eligible = client.match(profile_text, opp)
        match_count += 1
        if eligible and score >= thresholds.match_min:
            outcome.matched.append(
                ScoredOpportunity(
                    opportunity=opp,
                    score=score,
                    eligible=eligible,
                    reason=reason,
                    prescore=pre,
                )
            )

    outcome.deferred = len(opportunities) - len(outcome.processed)
    outcome.matched.sort(key=lambda s: s.score, reverse=True)
    if outcome.deferred:
        log.warning(
            "hit per-run cap of %d matches; deferred %d opportunities to next run",
            max_matches,
            outcome.deferred,
        )
    log.info(
        "scored %d opportunities -> %d matched (%d processed, %d deferred)",
        len(opportunities),
        len(outcome.matched),
        len(outcome.processed),
        outcome.deferred,
    )
    return outcome
