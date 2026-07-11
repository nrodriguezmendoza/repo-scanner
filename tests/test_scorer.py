from gadget.models import Opportunity, Profile, Thresholds
from gadget.scorer import score_opportunities


class FakeScorer:
    """Canned prescore/match keyed by opportunity title; records match calls."""

    def __init__(self, table):
        # title -> (prescore, score, reason, eligible)
        self.table = table
        self.match_calls = []

    def prescore(self, profile_text, opp):
        return self.table[opp.title][0]

    def match(self, profile_text, opp):
        self.match_calls.append(opp.title)
        _, score, reason, eligible = self.table[opp.title]
        return score, reason, eligible


PROFILE = Profile(summary="test")
TH = Thresholds(prescore_min=0.5, match_min=0.7)


def _opp(title):
    return Opportunity(title=title)


def test_below_prescore_is_skipped_without_match_call():
    scorer = FakeScorer({"Low": (0.3, 0.9, "great", True)})
    out = score_opportunities([_opp("Low")], PROFILE, scorer, TH)
    assert out.matched == []
    assert scorer.match_calls == []  # expensive call never happened
    assert out.processed == [_opp("Low")]  # prescore-rejected still counts as processed


def test_passes_prescore_but_low_match_score_skipped():
    scorer = FakeScorer({"Mid": (0.9, 0.6, "meh", True)})
    out = score_opportunities([_opp("Mid")], PROFILE, scorer, TH)
    assert out.matched == []
    assert scorer.match_calls == ["Mid"]


def test_eligible_false_skipped_even_with_high_score():
    scorer = FakeScorer({"Senior": (0.9, 0.95, "seniors only", False)})
    out = score_opportunities([_opp("Senior")], PROFILE, scorer, TH)
    assert out.matched == []


def test_kept_when_all_gates_pass():
    scorer = FakeScorer({"Good": (0.8, 0.85, "fits", True)})
    out = score_opportunities([_opp("Good")], PROFILE, scorer, TH)
    assert len(out.matched) == 1
    assert out.matched[0].opportunity.title == "Good"
    assert out.matched[0].prescore == 0.8
    assert out.matched[0].reason == "fits"


def test_boundaries_are_inclusive():
    scorer = FakeScorer({"Edge": (0.5, 0.7, "exactly at bar", True)})
    out = score_opportunities([_opp("Edge")], PROFILE, scorer, TH)
    assert len(out.matched) == 1


def test_results_sorted_best_first():
    scorer = FakeScorer(
        {
            "A": (0.9, 0.75, "ok", True),
            "B": (0.9, 0.95, "best", True),
            "C": (0.9, 0.80, "good", True),
        }
    )
    out = score_opportunities([_opp("A"), _opp("B"), _opp("C")], PROFILE, scorer, TH)
    assert [s.opportunity.title for s in out.matched] == ["B", "C", "A"]


def test_empty_input():
    out = score_opportunities([], PROFILE, FakeScorer({}), TH)
    assert out.matched == []
    assert out.processed == []
    assert out.deferred == 0


# --------------------------------------------------------------------------- #
# per-run cap / deferral
# --------------------------------------------------------------------------- #


def test_cap_limits_match_calls_and_defers_rest():
    table = {t: (0.9, 0.9, "fit", True) for t in ["A", "B", "C", "D"]}
    scorer = FakeScorer(table)
    out = score_opportunities(
        [_opp(t) for t in ["A", "B", "C", "D"]], PROFILE, scorer, TH, max_matches=2
    )
    # Only 2 Opus calls happened; the other 2 are deferred and NOT processed.
    assert len(scorer.match_calls) == 2
    assert len(out.processed) == 2
    assert out.deferred == 2
    # deferred opps must be left unseen (so the caller reconsiders them next run)
    processed_titles = {o.title for o in out.processed}
    assert processed_titles == {"A", "B"}


def test_cap_does_not_count_prescore_rejections_against_budget():
    # Prescore rejects don't consume the Opus budget; the cap is on match() calls.
    table = {
        "skip1": (0.1, 0.9, "x", True),  # prescore-rejected (no match call)
        "match1": (0.9, 0.9, "x", True),
        "match2": (0.9, 0.9, "x", True),
    }
    scorer = FakeScorer(table)
    out = score_opportunities(
        [_opp("skip1"), _opp("match1"), _opp("match2")], PROFILE, scorer, TH, max_matches=2
    )
    # both matches ran (order is nondeterministic under concurrency)
    assert set(scorer.match_calls) == {"match1", "match2"}
    assert out.deferred == 0  # nothing deferred; cap not exceeded
    assert len(out.processed) == 3


def test_cap_matches_highest_prescore_first():
    # Under the cap, the expensive match should go to the top-N by pre-score,
    # not just the first N encountered.
    table = {
        "low-a": (0.55, 0.9, "x", True),
        "high-a": (0.95, 0.9, "x", True),
        "low-b": (0.60, 0.9, "x", True),
        "high-b": (0.90, 0.9, "x", True),
    }
    scorer = FakeScorer(table)
    order = [_opp("low-a"), _opp("high-a"), _opp("low-b"), _opp("high-b")]
    out = score_opportunities(order, PROFILE, scorer, TH, max_matches=2)
    # Only the two highest pre-scores get matched; the two low ones are deferred.
    assert set(scorer.match_calls) == {"high-a", "high-b"}
    assert out.deferred == 2
    matched_titles = {s.opportunity.title for s in out.matched}
    assert matched_titles == {"high-a", "high-b"}


def test_no_cap_processes_everything():
    table = {t: (0.9, 0.9, "fit", True) for t in ["A", "B", "C"]}
    out = score_opportunities(
        [_opp(t) for t in ["A", "B", "C"]], PROFILE, FakeScorer(table), TH
    )
    assert out.deferred == 0
    assert len(out.processed) == 3
    assert len(out.matched) == 3
