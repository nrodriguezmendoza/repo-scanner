import pytest
from pydantic import ValidationError

from gadget.models import (
    Opportunity,
    OpportunityType,
    Profile,
    ScoredOpportunity,
    SourcesConfig,
)

# --------------------------------------------------------------------------- #
# Opportunity
# --------------------------------------------------------------------------- #


def test_opportunity_minimal_defaults():
    opp = Opportunity(title="SWE Intern")
    assert opp.title == "SWE Intern"
    assert opp.type is OpportunityType.OTHER
    assert opp.link is None
    assert opp.date_opened is None
    assert opp.deadline is None
    assert opp.source_repo is None
    assert opp.raw_text is None


def test_opportunity_title_is_required():
    with pytest.raises(ValidationError):
        Opportunity()  # type: ignore[call-arg]


def test_opportunity_accepts_valid_enum_string_for_type():
    # Extraction produces plain strings; Pydantic must accept a valid enum value.
    opp = Opportunity(title="X", type="fellowship")  # type: ignore[arg-type]
    assert opp.type is OpportunityType.FELLOWSHIP


def test_opportunity_rejects_unknown_type_string():
    # Callers must OpportunityType.coerce() arbitrary strings before constructing;
    # an unmapped raw string must NOT silently pass.
    with pytest.raises(ValidationError):
        Opportunity(title="X", type="startup-grant")  # type: ignore[arg-type]


def test_opportunity_preserves_dates_verbatim():
    opp = Opportunity(title="X", date_opened="Rolling", deadline="March 15")
    assert opp.date_opened == "Rolling"
    assert opp.deadline == "March 15"


# --------------------------------------------------------------------------- #
# OpportunityType.coerce
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Internship", OpportunityType.INTERNSHIP),
        ("INTERNSHIP", OpportunityType.INTERNSHIP),
        ("  internship  ", OpportunityType.INTERNSHIP),
        ("women in tech", OpportunityType.WOMEN_IN_TECH),
        ("Women-In-Tech", OpportunityType.WOMEN_IN_TECH),
        ("women_in_tech", OpportunityType.WOMEN_IN_TECH),
        (None, OpportunityType.OTHER),
        ("", OpportunityType.OTHER),
        ("   ", OpportunityType.OTHER),
        ("nonsense", OpportunityType.OTHER),
        ("AI/ML", OpportunityType.OTHER),  # slash isn't normalized -> OTHER
    ],
)
def test_opportunity_type_coerce(raw, expected):
    assert OpportunityType.coerce(raw) is expected


def test_opportunity_type_coerce_covers_every_member():
    # Every enum value should round-trip through coerce().
    for member in OpportunityType:
        assert OpportunityType.coerce(member.value) is member


# --------------------------------------------------------------------------- #
# ScoredOpportunity
# --------------------------------------------------------------------------- #


def test_scored_opportunity_valid_and_prescore_optional():
    opp = Opportunity(title="Fellowship")
    scored = ScoredOpportunity(opportunity=opp, score=0.9, eligible=True, reason="good fit")
    assert scored.score == 0.9
    assert scored.prescore is None


@pytest.mark.parametrize("bad_score", [-0.01, 1.01, 2.0, -1.0])
def test_scored_opportunity_score_out_of_bounds(bad_score):
    opp = Opportunity(title="X")
    with pytest.raises(ValidationError):
        ScoredOpportunity(opportunity=opp, score=bad_score, eligible=True, reason="x")


@pytest.mark.parametrize("edge_score", [0.0, 1.0])
def test_scored_opportunity_score_boundaries_ok(edge_score):
    opp = Opportunity(title="X")
    scored = ScoredOpportunity(opportunity=opp, score=edge_score, eligible=False, reason="x")
    assert scored.score == edge_score


def test_scored_opportunity_prescore_out_of_bounds():
    opp = Opportunity(title="X")
    with pytest.raises(ValidationError):
        ScoredOpportunity(
            opportunity=opp, score=0.5, eligible=True, reason="x", prescore=1.5
        )


def test_scored_opportunity_requires_eligible_and_reason():
    opp = Opportunity(title="X")
    with pytest.raises(ValidationError):
        ScoredOpportunity(opportunity=opp, score=0.5)  # type: ignore[call-arg]


# --------------------------------------------------------------------------- #
# Profile.render
# --------------------------------------------------------------------------- #


def test_profile_render_contains_key_sections():
    profile = Profile(
        summary="Rising sophomore in CS.",
        weighting={"high": ["Women in Tech", "SWE"], "lower": ["AI/ML"]},
        prioritize=["Sophomore-eligible internships"],
        eligibility_notes="Only a rising sophomore.",
        nice_to_have=["Mentorship"],
    )
    text = profile.render()
    assert "Rising sophomore in CS." in text
    assert "Women in Tech" in text
    assert "Weighted high:" in text
    assert "Prioritize:" in text
    assert "Eligibility notes:" in text
    assert "Mentorship" in text


def test_profile_render_empty_is_empty_string():
    assert Profile().render() == ""


def test_profile_render_skips_empty_weighting_lists():
    # A weighting category with no items should not emit a header.
    profile = Profile(summary="hi", weighting={"high": [], "lower": ["AI/ML"]})
    text = profile.render()
    assert "Weighted high:" not in text
    assert "Weighted lower:" in text


def test_profile_render_only_summary():
    text = Profile(summary="Just me.").render()
    assert text == "Just me."


def test_profile_allows_and_preserves_extra_keys():
    profile = Profile.model_validate({"summary": "hi", "made_up_field": [1, 2, 3]})
    assert profile.summary == "hi"
    assert profile.model_dump().get("made_up_field") == [1, 2, 3]


# --------------------------------------------------------------------------- #
# SourcesConfig
# --------------------------------------------------------------------------- #


def test_sources_config_all_defaults():
    cfg = SourcesConfig()
    assert cfg.thresholds.prescore_min == 0.5
    assert cfg.thresholds.match_min == 0.7
    assert cfg.send_on_empty is True
    assert cfg.limits.max_search_pages_per_query == 3
    assert cfg.limits.max_candidates == 300
    assert cfg.seed_repos == []
    assert cfg.search_queries == []
    assert cfg.keyword_prefilter == []


def test_sources_config_partial_override_keeps_defaults():
    # Overriding one nested threshold must not wipe the sibling default.
    cfg = SourcesConfig.model_validate({"thresholds": {"prescore_min": 0.3}})
    assert cfg.thresholds.prescore_min == 0.3
    assert cfg.thresholds.match_min == 0.7  # still default
    assert cfg.limits.max_candidates == 300  # untouched block still default


def test_sources_config_full_dict_roundtrip():
    cfg = SourcesConfig.model_validate(
        {
            "thresholds": {"prescore_min": 0.4, "match_min": 0.8},
            "send_on_empty": False,
            "seed_repos": ["owner/repo"],
            "search_queries": ["topic:hackathon"],
            "keyword_prefilter": ["internship"],
            "limits": {"max_search_pages_per_query": 2, "max_candidates": 50},
        }
    )
    assert cfg.send_on_empty is False
    assert cfg.seed_repos == ["owner/repo"]
    assert cfg.limits.max_candidates == 50
