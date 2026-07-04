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
    assert out == []
    assert scorer.match_calls == []  # expensive call never happened


def test_passes_prescore_but_low_match_score_skipped():
    scorer = FakeScorer({"Mid": (0.9, 0.6, "meh", True)})
    out = score_opportunities([_opp("Mid")], PROFILE, scorer, TH)
    assert out == []
    assert scorer.match_calls == ["Mid"]  # match was consulted


def test_eligible_false_skipped_even_with_high_score():
    scorer = FakeScorer({"Senior": (0.9, 0.95, "seniors only", False)})
    out = score_opportunities([_opp("Senior")], PROFILE, scorer, TH)
    assert out == []


def test_kept_when_all_gates_pass():
    scorer = FakeScorer({"Good": (0.8, 0.85, "fits", True)})
    out = score_opportunities([_opp("Good")], PROFILE, scorer, TH)
    assert len(out) == 1
    assert out[0].opportunity.title == "Good"
    assert out[0].prescore == 0.8
    assert out[0].reason == "fits"


def test_boundaries_are_inclusive():
    scorer = FakeScorer({"Edge": (0.5, 0.7, "exactly at bar", True)})
    out = score_opportunities([_opp("Edge")], PROFILE, scorer, TH)
    assert len(out) == 1  # prescore == min and score == min both pass (>=)


def test_results_sorted_best_first():
    scorer = FakeScorer(
        {
            "A": (0.9, 0.75, "ok", True),
            "B": (0.9, 0.95, "best", True),
            "C": (0.9, 0.80, "good", True),
        }
    )
    out = score_opportunities(
        [_opp("A"), _opp("B"), _opp("C")], PROFILE, scorer, TH
    )
    assert [s.opportunity.title for s in out] == ["B", "C", "A"]


def test_empty_input():
    assert score_opportunities([], PROFILE, FakeScorer({}), TH) == []
