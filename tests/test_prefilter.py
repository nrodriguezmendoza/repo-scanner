from gadget.models import RawCandidate
from gadget.prefilter import keyword_match, prefilter

KW = ["internship", "fellowship", "women in tech"]


def _cand(text):
    return RawCandidate(source_repo="o/r", url="https://x", text=text, kind="readme")


def test_keyword_match_hit_and_miss():
    assert keyword_match("Summer internship program", KW) is True
    assert keyword_match("A cooking blog", KW) is False


def test_keyword_match_case_insensitive():
    assert keyword_match("INTERNSHIP", ["internship"]) is True
    assert keyword_match("internship", ["INTERNSHIP"]) is True


def test_keyword_match_multiword_phrase():
    assert keyword_match("A Women in Tech fellowship", KW) is True


def test_keyword_match_empty_keywords_is_no_gate():
    assert keyword_match("anything at all", []) is True


def test_keyword_match_ignores_blank_keyword_entries():
    # A stray "" or "  " keyword must not match everything.
    assert keyword_match("cooking blog", ["", "  "]) is False


def test_keyword_match_substring_is_permissive():
    # Documented behavior: substring match, so short keywords can over-match.
    # Claude does the real judgment downstream; the gate only needs to be cheap.
    assert keyword_match("answers", ["swe"]) is True


def test_prefilter_keeps_only_matching():
    cands = [_cand("Summer internship"), _cand("cat photos"), _cand("SWE fellowship")]
    kept = prefilter(cands, KW)
    assert [c.text for c in kept] == ["Summer internship", "SWE fellowship"]


def test_prefilter_empty_keywords_returns_all():
    cands = [_cand("a"), _cand("b")]
    assert prefilter(cands, []) == cands


def test_prefilter_empty_candidates():
    assert prefilter([], KW) == []
