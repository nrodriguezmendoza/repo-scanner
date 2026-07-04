"""Build "Add to Google Calendar" links for opportunity deadlines.

This produces a Google Calendar *template* URL — clicking it opens a prefilled
all-day event on the deadline, which the user saves with one click. No OAuth, no
server, no new dependency: deadlines are parsed with a small built-in parser that
handles ISO and a few common human formats. Anything it can't resolve to a
concrete date (``"Rolling"``, ``None``, or a date with no year) yields no link,
so the button simply doesn't appear rather than pointing at a wrong day.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from urllib.parse import quote, urlencode

CALENDAR_BASE = "https://calendar.google.com/calendar/render"

# Values that explicitly mean "no fixed date".
_NON_DATES = {"rolling", "not specified", "tbd", "ongoing", "n/a", "none", "varies", "open"}

# Ordinal suffixes: "March 15th" -> "March 15".
_ORDINAL_RE = re.compile(r"(\d{1,2})(st|nd|rd|th)\b", re.IGNORECASE)

# Formats tried in order. All require a 4-digit year — we never guess the year.
_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%m/%d/%Y",
    "%m-%d-%Y",
    "%B %d, %Y",
    "%B %d %Y",
    "%d %B %Y",
    "%b %d, %Y",
    "%b %d %Y",
    "%d %b %Y",
)


def parse_deadline(text: str | None) -> date | None:
    """Parse a free-form deadline string into a date, or None if not resolvable."""
    if not text:
        return None
    raw = text.strip()
    if not raw or raw.lower() in _NON_DATES:
        return None
    # Take an ISO date embedded at the start (handles "2027-03-01T09:00:00").
    iso = re.match(r"\d{4}-\d{2}-\d{2}", raw)
    if iso:
        try:
            return date.fromisoformat(iso.group(0))
        except ValueError:
            pass
    cleaned = re.sub(r"\s+", " ", _ORDINAL_RE.sub(r"\1", raw)).strip()
    for fmt in _FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def google_calendar_url(
    title: str, day: date, *, details: str = "", location: str = ""
) -> str:
    """Build a Google Calendar all-day-event template URL for ``day``."""
    end = day + timedelta(days=1)  # all-day end date is exclusive
    params = {
        "action": "TEMPLATE",
        "text": title,
        "dates": f"{day.strftime('%Y%m%d')}/{end.strftime('%Y%m%d')}",
    }
    if details:
        params["details"] = details
    if location:
        params["location"] = location
    return f"{CALENDAR_BASE}?{urlencode(params, quote_via=quote)}"


def calendar_link(title: str, deadline: str | None, link: str | None = None) -> str | None:
    """Return an Add-to-Calendar URL for the opportunity, or None if no firm date."""
    day = parse_deadline(deadline)
    if day is None:
        return None
    details = f"Link: {link}" if link else ""
    return google_calendar_url(
        f"Deadline: {title}", day, details=details, location=link or ""
    )
