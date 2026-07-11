from pathlib import Path

import pytest

from gadget.extract import (
    _extract_url,
    _row_to_opportunity,
    extract,
    infer_type,
    parse_json_opportunities,
    parse_markdown_tables,
    structural_parse,
)
from gadget.models import OpportunityType, RawCandidate

FIXTURES = Path(__file__).parent / "fixtures"


def _cand(text, kind="readme", repo="o/r", url="https://github.com/o/r"):
    return RawCandidate(source_repo=repo, url=url, text=text, kind=kind)


# --------------------------------------------------------------------------- #
# infer_type
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Summer internship", OpportunityType.INTERNSHIP),
        ("Grace Hopper fellowship", OpportunityType.FELLOWSHIP),  # fellowship wins over WIT
        ("Women in Tech program", OpportunityType.WOMEN_IN_TECH),
        ("HackMIT hackathon", OpportunityType.HACKATHON),
        ("Merit scholarship", OpportunityType.SCHOLARSHIP),
        ("Call for papers", OpportunityType.CONFERENCE),
        ("Women in Tech internship", OpportunityType.INTERNSHIP),  # internship before WIT
        ("random blob", OpportunityType.OTHER),
    ],
)
def test_infer_type(text, expected):
    assert infer_type(text) is expected


# --------------------------------------------------------------------------- #
# _extract_url
# --------------------------------------------------------------------------- #


def test_extract_url_markdown_link():
    assert _extract_url("[Apply](https://x.co/apply)") == "https://x.co/apply"


def test_extract_url_bare():
    assert _extract_url("see https://x.co/apply now") == "https://x.co/apply"


def test_extract_url_none():
    assert _extract_url("no link here") is None


def test_extract_url_stops_at_html_markup():
    # A URL embedded in an HTML badge must not swallow the trailing markup.
    cell = '<a href="https://x.co/apply"><img src="badge.png"></a>'
    assert _extract_url(cell) == "https://x.co/apply"


# --------------------------------------------------------------------------- #
# parse_markdown_tables
# --------------------------------------------------------------------------- #


def test_parse_table_basic():
    text = (
        "| Role | Deadline |\n"
        "| ---- | -------- |\n"
        "| SWE Intern | 2027-01-01 |\n"
        "| Data Intern | Rolling |\n"
    )
    rows = parse_markdown_tables(text)
    assert rows == [
        {"role": "SWE Intern", "deadline": "2027-01-01"},
        {"role": "Data Intern", "deadline": "Rolling"},
    ]


def test_parse_table_not_at_start_and_ignores_prose():
    text = "Intro line\n\n| Role |\n| --- |\n| X |\n\nsome prose"
    rows = parse_markdown_tables(text)
    assert rows == [{"role": "X"}]


def test_parse_table_handles_short_rows():
    text = "| A | B |\n| - | - |\n| only-a |\n"
    rows = parse_markdown_tables(text)
    assert rows == [{"a": "only-a"}]  # missing second cell simply omitted


def test_parse_multiple_tables():
    text = "| A |\n| - |\n| 1 |\n\ntext\n\n| B |\n| - |\n| 2 |\n"
    rows = parse_markdown_tables(text)
    assert rows == [{"a": "1"}, {"b": "2"}]


def test_parse_no_table_returns_empty():
    assert parse_markdown_tables("just prose, no pipes") == []


# --------------------------------------------------------------------------- #
# _row_to_opportunity
# --------------------------------------------------------------------------- #


def test_row_company_and_role_combine():
    opp = _row_to_opportunity(
        {"company": "Google", "role": "STEP Intern"}, "o/r", "https://github.com/o/r"
    )
    assert opp.title == "Google — STEP Intern"
    assert opp.type is OpportunityType.INTERNSHIP


def test_row_no_title_returns_none():
    assert _row_to_opportunity({"location": "NYC"}, "o/r", "u") is None


def test_row_link_fallback_to_candidate_url():
    opp = _row_to_opportunity({"role": "Intern"}, "o/r", "https://github.com/o/r")
    assert opp.link == "https://github.com/o/r"  # no link in row -> candidate url


def test_row_finds_link_in_any_cell():
    opp = _row_to_opportunity(
        {"role": "Intern", "notes": "apply at https://x.co/a"}, "o/r", "u"
    )
    assert opp.link == "https://x.co/a"


def test_row_strips_markdown_from_title():
    opp = _row_to_opportunity({"role": "**Bold Role**"}, "o/r", "u")
    assert opp.title == "Bold Role"


# --------------------------------------------------------------------------- #
# parse_json_opportunities
# --------------------------------------------------------------------------- #


def test_parse_json_array():
    text = '[{"title": "Fellowship X", "url": "https://x.co", "deadline": "2027-01-01"}]'
    opps = parse_json_opportunities(text, "o/r", "u")
    assert len(opps) == 1
    assert opps[0].title == "Fellowship X"
    assert opps[0].link == "https://x.co"
    assert opps[0].deadline == "2027-01-01"


def test_parse_json_non_json_returns_empty():
    assert parse_json_opportunities("# Not JSON", "o/r", "u") == []


def test_parse_json_object_wrapped():
    opps = parse_json_opportunities('{"title": "Solo"}', "o/r", "u")
    assert [o.title for o in opps] == ["Solo"]


def test_parse_json_skips_non_dict_and_titleless():
    text = '["a string", {"notitle": 1}, {"title": "Keep"}]'
    opps = parse_json_opportunities(text, "o/r", "u")
    assert [o.title for o in opps] == ["Keep"]


# --------------------------------------------------------------------------- #
# structural_parse against fixtures
# --------------------------------------------------------------------------- #


def test_structural_parse_readme_fixture():
    text = (FIXTURES / "sample_readme_table.md").read_text()
    opps = structural_parse(_cand(text))
    titles = [o.title for o in opps]
    assert "Google — STEP Intern" in titles
    google = next(o for o in opps if o.title == "Google — STEP Intern")
    assert google.link == "https://careers.google.com/step"
    assert google.deadline == "2027-01-15"
    assert google.type is OpportunityType.INTERNSHIP
    # bare-URL application column is captured too
    ms = next(o for o in opps if "Microsoft" in o.title)
    assert ms.link == "https://careers.microsoft.com/explore"
    assert ms.deadline == "Rolling"


def test_structural_parse_json_fixture():
    text = (FIXTURES / "sample_opps.json").read_text()
    opps = structural_parse(_cand(text))
    titles = [o.title for o in opps]
    assert titles == ["Rewriting the Code Fellowship", "CodeDay Hackathon"]  # titleless skipped
    rtc = opps[0]
    assert rtc.type is OpportunityType.WOMEN_IN_TECH
    assert rtc.deadline == "2027-03-01"
    assert opps[1].date_opened == "2026-11-01"
    assert opps[1].deadline is None  # missing -> None, not guessed


# --------------------------------------------------------------------------- #
# extract() orchestration
# --------------------------------------------------------------------------- #


def test_extract_uses_structural_and_skips_haiku():
    calls = []

    def fake_haiku(text, repo, url):
        calls.append(text)
        return []

    text = "| Role |\n| - |\n| Intern |\n"
    opps = extract(_cand(text), haiku_extractor=fake_haiku)
    assert [o.title for o in opps] == ["Intern"]
    assert calls == []  # structural hit -> no Haiku call


def test_extract_falls_back_to_haiku_for_issue():
    sentinel = []

    def fake_haiku(text, repo, url):
        sentinel.append((text, repo, url))
        return []

    cand = _cand("free-form issue text, no table", kind="issue")
    extract(cand, haiku_extractor=fake_haiku)
    assert sentinel and sentinel[0][1] == "o/r"


def test_extract_never_calls_haiku_for_repo_search():
    calls = []

    cand = _cand("some/repo\nA list of internships", kind="repo_search")
    extract(cand, haiku_extractor=lambda *a: calls.append(a) or [])
    assert calls == []


def test_extract_no_extractor_returns_empty_when_no_structural():
    assert extract(_cand("prose only", kind="issue")) == []


# --------------------------------------------------------------------------- #
# long-README chunking
# --------------------------------------------------------------------------- #


def test_chunk_text_splits_on_line_boundaries():
    from gadget.extract import _chunk_text

    text = "".join(f"line {i}\n" for i in range(100))  # ~900 chars
    chunks = _chunk_text(text, 100)
    assert len(chunks) > 1
    assert all(len(c) <= 100 + len("line 99\n") for c in chunks)  # never far over
    assert "".join(chunks) == text  # lossless
    assert all(c.endswith("\n") for c in chunks)  # split only at newlines


def test_dedup_collapses_same_title_and_link():
    from gadget.extract import _dedup
    from gadget.models import Opportunity

    a = Opportunity(title="Fellowship", link="https://x.co")
    b = Opportunity(title="fellowship  ", link="https://x.co")  # same after normalize
    c = Opportunity(title="Fellowship", link="https://y.co")  # different link
    out = _dedup([a, b, c])
    assert len(out) == 2


def test_extract_chunks_long_readme_and_combines():
    calls = []

    def fake_haiku(text, repo, url):
        calls.append(text)
        # one unique opportunity per chunk
        from gadget.models import Opportunity

        return [Opportunity(title=f"opp-{len(calls)}", link=f"https://x.co/{len(calls)}")]

    long_text = "".join(f"opportunity line {i}\n" for i in range(1000))  # well over 2500
    opps = extract(_cand(long_text, kind="readme"), haiku_extractor=fake_haiku)
    assert len(calls) > 1  # it chunked
    assert len(opps) == len(calls)  # combined all chunk results


def test_extract_caps_chunk_count():
    from gadget import extract as extract_mod

    calls = []

    def fake_haiku(text, repo, url):
        calls.append(text)
        return []

    # Build text guaranteed to exceed the chunk cap.
    huge = "x" * (extract_mod.FALLBACK_CHUNK_CHARS * (extract_mod.MAX_FALLBACK_CHUNKS + 5))
    huge = "\n".join(huge[i : i + 50] for i in range(0, len(huge), 50))
    extract(_cand(huge, kind="readme"), haiku_extractor=fake_haiku)
    assert len(calls) == extract_mod.MAX_FALLBACK_CHUNKS  # capped


def test_extract_short_readme_single_call():
    calls = []
    extract(
        _cand("short readme, no table", kind="readme"),
        haiku_extractor=lambda t, r, u: calls.append(t) or [],
    )
    assert len(calls) == 1  # under the chunk threshold -> one call
