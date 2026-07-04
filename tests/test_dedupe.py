from datetime import date

import pytest

from gadget.dedupe import (
    canonicalize_url,
    filter_new,
    load_seen,
    mark_seen,
    normalize_title,
    prune,
    save_seen,
    stable_id,
)
from gadget.models import Opportunity


def _opp(**kw):
    return Opportunity(title=kw.pop("title", "T"), **kw)


# --------------------------------------------------------------------------- #
# normalize_title / canonicalize_url
# --------------------------------------------------------------------------- #


def test_normalize_title_collapses_and_lowercases():
    assert normalize_title("  Summer   2027\tInternship  ") == "summer 2027 internship"


def test_canonicalize_strips_tracking_and_fragment():
    a = canonicalize_url("https://Example.com/app/?utm_source=x&ref=y#frag")
    b = canonicalize_url("https://example.com/app")
    assert a == b


def test_canonicalize_keeps_meaningful_query_sorted():
    got = canonicalize_url("https://x.com/p?b=2&a=1&utm_medium=z")
    assert got == "https://x.com/p?a=1&b=2"


def test_canonicalize_lowercases_scheme_and_host_only():
    got = canonicalize_url("HTTPS://GitHub.com/Owner/Repo/")
    # scheme + host lowercased, path case preserved, trailing slash removed
    assert got == "https://github.com/Owner/Repo"


# --------------------------------------------------------------------------- #
# stable_id
# --------------------------------------------------------------------------- #


def test_stable_id_same_link_different_tracking_collapses():
    a = _opp(link="https://apply.co/x?utm_source=gh")
    b = _opp(link="https://apply.co/x")
    assert stable_id(a) == stable_id(b)


def test_stable_id_differs_for_different_links():
    assert stable_id(_opp(link="https://a.co")) != stable_id(_opp(link="https://b.co"))


def test_stable_id_fallback_when_no_link():
    a = _opp(title="Grace Hopper", source_repo="o/r", deadline="2027-01-01")
    b = _opp(title="  grace   hopper ", source_repo="O/R", deadline="2027-01-01")
    # title case/whitespace + repo case normalized -> same id
    assert stable_id(a) == stable_id(b)


def test_stable_id_fallback_deadline_matters():
    a = _opp(title="X", source_repo="o/r", deadline="2027-01-01")
    b = _opp(title="X", source_repo="o/r", deadline="2027-02-01")
    assert stable_id(a) != stable_id(b)


def test_stable_id_link_beats_fallback():
    # Presence of a link means title/deadline don't affect the id.
    a = _opp(title="X", link="https://a.co", deadline="2027-01-01")
    b = _opp(title="Y", link="https://a.co", deadline="2030-01-01")
    assert stable_id(a) == stable_id(b)


# --------------------------------------------------------------------------- #
# load / save
# --------------------------------------------------------------------------- #


def test_load_seen_missing_file(tmp_path):
    assert load_seen(tmp_path / "nope.json") == {}


def test_load_seen_empty_file(tmp_path):
    p = tmp_path / "s.json"
    p.write_text("   ")
    assert load_seen(p) == {}


def test_load_seen_rejects_non_object(tmp_path):
    p = tmp_path / "s.json"
    p.write_text("[1, 2, 3]")
    with pytest.raises(ValueError):
        load_seen(p)


def test_save_then_load_roundtrip_creates_dirs(tmp_path):
    p = tmp_path / "nested" / "seen.json"
    data = {"abc": {"first_seen": "2027-01-01", "title": "X"}}
    save_seen(p, data)
    assert p.exists()
    assert load_seen(p) == data


# --------------------------------------------------------------------------- #
# filter_new
# --------------------------------------------------------------------------- #


def test_filter_new_drops_seen():
    opp = _opp(link="https://a.co")
    seen = {stable_id(opp): {"first_seen": "2027-01-01", "title": "X"}}
    assert filter_new([opp], seen) == []


def test_filter_new_keeps_unseen():
    opp = _opp(link="https://new.co")
    assert filter_new([opp], {}) == [opp]


def test_filter_new_dedups_within_batch():
    # Two candidates that canonicalize to the same id -> only the first survives.
    a = _opp(link="https://a.co/x?utm_source=1")
    b = _opp(link="https://a.co/x")
    out = filter_new([a, b], {})
    assert out == [a]


# --------------------------------------------------------------------------- #
# mark_seen
# --------------------------------------------------------------------------- #


def test_mark_seen_adds_with_stamp():
    seen = {}
    opp = _opp(title="Fellowship", link="https://a.co")
    mark_seen(seen, [opp], today=date(2027, 3, 1))
    entry = seen[stable_id(opp)]
    assert entry == {"first_seen": "2027-03-01", "title": "Fellowship"}


def test_mark_seen_does_not_overwrite_existing_first_seen():
    opp = _opp(link="https://a.co")
    seen = {stable_id(opp): {"first_seen": "2027-01-01", "title": "old"}}
    mark_seen(seen, [opp], today=date(2027, 6, 1))
    assert seen[stable_id(opp)]["first_seen"] == "2027-01-01"


# --------------------------------------------------------------------------- #
# prune
# --------------------------------------------------------------------------- #


def test_prune_drops_old_keeps_recent():
    seen = {
        "old": {"first_seen": "2027-01-01", "title": "o"},
        "new": {"first_seen": "2027-05-01", "title": "n"},
    }
    kept = prune(seen, today=date(2027, 6, 1), max_age_days=120)
    assert "new" in kept and "old" not in kept


def test_prune_boundary_is_inclusive():
    # Exactly max_age_days old -> kept (<=).
    seen = {"edge": {"first_seen": "2027-01-01", "title": "e"}}
    kept = prune(seen, today=date(2027, 1, 1), max_age_days=120)
    assert "edge" in kept
    # one day past the window -> dropped
    kept2 = prune(seen, today=date(2027, 5, 2), max_age_days=120)  # 121 days later
    assert "edge" not in kept2


def test_prune_keeps_entries_with_bad_or_missing_dates():
    seen = {
        "nodate": {"title": "x"},
        "baddate": {"first_seen": "not-a-date", "title": "y"},
    }
    kept = prune(seen, today=date(2027, 6, 1))
    assert set(kept) == {"nodate", "baddate"}
