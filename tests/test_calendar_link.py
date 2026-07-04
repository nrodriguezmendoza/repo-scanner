from datetime import date
from urllib.parse import parse_qs, urlsplit

import pytest

from gadget.calendar_link import (
    calendar_link,
    google_calendar_url,
    parse_deadline,
)

# --------------------------------------------------------------------------- #
# parse_deadline — formats it SHOULD resolve
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "text,expected",
    [
        ("2027-03-01", date(2027, 3, 1)),
        ("2027/03/01", date(2027, 3, 1)),
        ("2027-03-01T09:00:00", date(2027, 3, 1)),  # ISO with time
        ("03/15/2027", date(2027, 3, 15)),  # US m/d/Y
        ("03-15-2027", date(2027, 3, 15)),
        ("March 15, 2027", date(2027, 3, 15)),
        ("March 15 2027", date(2027, 3, 15)),
        ("15 March 2027", date(2027, 3, 15)),
        ("Mar 15, 2027", date(2027, 3, 15)),
        ("March 15th, 2027", date(2027, 3, 15)),  # ordinal suffix
        ("  2027-03-01  ", date(2027, 3, 1)),  # surrounding whitespace
        ("March   15,   2027", date(2027, 3, 15)),  # collapsed whitespace
    ],
)
def test_parse_deadline_resolves(text, expected):
    assert parse_deadline(text) == expected


# --------------------------------------------------------------------------- #
# parse_deadline — inputs it should REJECT (no button rather than wrong date)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "   ",
        "Rolling",
        "rolling",
        "Not specified",
        "TBD",
        "Ongoing",
        "varies",
        "March 15",  # no year -> we never guess
        "next Friday",
        "sometime in spring",
        "2027-13-01",  # invalid month
        "13/40/2027",  # invalid day/month
    ],
)
def test_parse_deadline_rejects(text):
    assert parse_deadline(text) is None


# --------------------------------------------------------------------------- #
# google_calendar_url
# --------------------------------------------------------------------------- #


def test_google_calendar_url_all_day_range_and_encoding():
    url = google_calendar_url(
        "Deadline: SWE & Co", date(2027, 3, 1), details="a b", location="https://x.co/a"
    )
    assert url.startswith("https://calendar.google.com/calendar/render?")
    q = parse_qs(urlsplit(url).query)
    assert q["action"] == ["TEMPLATE"]
    assert q["text"] == ["Deadline: SWE & Co"]  # decoded back correctly
    assert q["dates"] == ["20270301/20270302"]  # end date exclusive (+1 day)
    assert q["details"] == ["a b"]
    assert q["location"] == ["https://x.co/a"]


def test_google_calendar_url_omits_empty_optional_params():
    url = google_calendar_url("t", date(2027, 1, 1))
    q = parse_qs(urlsplit(url).query)
    assert "details" not in q
    assert "location" not in q


# --------------------------------------------------------------------------- #
# calendar_link
# --------------------------------------------------------------------------- #


def test_calendar_link_builds_for_firm_date():
    url = calendar_link("Google STEP", "2027-03-01", "https://g.co/step")
    q = parse_qs(urlsplit(url).query)
    assert q["text"] == ["Deadline: Google STEP"]
    assert q["dates"] == ["20270301/20270302"]
    assert q["location"] == ["https://g.co/step"]
    assert q["details"] == ["Link: https://g.co/step"]


def test_calendar_link_none_for_unparseable_deadline():
    assert calendar_link("X", "Rolling", "https://x.co") is None
    assert calendar_link("X", None, None) is None


def test_calendar_link_without_opportunity_link():
    url = calendar_link("X", "2027-03-01")
    q = parse_qs(urlsplit(url).query)
    assert "location" not in q  # empty location omitted
    assert "details" not in q  # no link -> no details
