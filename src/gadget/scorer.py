"""Two-stage scoring funnel: Haiku pre-score gate, then Opus final match.

Both stages run **concurrently** (bounded thread pool) so a large first-run
backlog finishes in a couple of minutes instead of serially over many minutes.

Flow:
1. Pre-score every new opportunity (cheap Haiku) in parallel.
2. Keep those above ``prescore_min``, and take the **top N by pre-score** where
   ``N = max_matches`` — so the cost cap spends the expensive Opus calls on the
   most promising candidates, not just the first ones seen.
3. Match those N (Opus) in parallel.

``ScoreOutcome.processed`` lists opportunities fully judged this run (mark them
seen). Opportunities above the pre-score bar but beyond the cap are *deferred*
(counted, not processed) so the caller leaves them unseen for the next run
rather than dropping them.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Protocol, TypeVar

from .models import Opportunity, Profile, ScoredOpportunity, Thresholds

log = logging.getLogger(__name__)

DEFAULT_MAX_WORKERS = 8

T = TypeVar("T")
R = TypeVar("R")


class Scorer(Protocol):
    """The slice of ClaudeClient that scorer needs (eases testing)."""

    def prescore(self, profile_text: str, opp: Opportunity) -> float: ...

    def match(self, profile_text: str, opp: Opportunity) -> tuple[float, str, bool]: ...


@dataclass
class ScoreOutcome:
    matched: list[ScoredOpportunity] = field(default_factory=list)
    processed: list[Opportunity] = field(default_factory=list)  # judged this run -> mark seen
    deferred: int = 0  # above pre-score bar but beyond the cap -> leave unseen


def _map_concurrent(fn: Callable[[T], R], items: list[T], max_workers: int) -> list[R]:
    """Run fn over items concurrently, preserving input order in the results."""
    if not items:
        return []
    with ThreadPoolExecutor(max_workers=min(max_workers, len(items))) as pool:
        return list(pool.map(fn, items))


def score_opportunities(
    opportunities: list[Opportunity],
    profile: Profile,
    client: Scorer,
    thresholds: Thresholds,
    *,
    max_matches: int | None = None,
    max_workers: int = DEFAULT_MAX_WORKERS,
) -> ScoreOutcome:
    profile_text = profile.render()
    outcome = ScoreOutcome()
    if not opportunities:
        return outcome

    # 1. Pre-score everything in parallel (cheap Haiku).
    prescores = _map_concurrent(
        lambda o: client.prescore(profile_text, o), opportunities, max_workers
    )
    passed: list[tuple[Opportunity, float]] = []
    for opp, pre in zip(opportunities, prescores):
        if pre >= thresholds.prescore_min:
            passed.append((opp, pre))
        else:
            outcome.processed.append(opp)  # judged (rejected cheaply) -> mark seen

    # 2. Take the top-N by pre-score for the expensive Opus match (cost cap).
    passed.sort(key=lambda op: op[1], reverse=True)
    to_match = passed if max_matches is None else passed[:max_matches]
    deferred = passed if max_matches is None else passed[max_matches:]
    outcome.deferred = len(deferred) if max_matches is not None else 0

    # 3. Match the survivors in parallel (Opus).
    results = _map_concurrent(
        lambda op: client.match(profile_text, op[0]), to_match, max_workers
    )
    for (opp, pre), (score, reason, eligible) in zip(to_match, results):
        outcome.processed.append(opp)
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
