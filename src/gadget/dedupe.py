"""Stable IDs and persistent dedup state (``state/seen.json``).

An opportunity's stable ID collapses the same posting seen via different search
routes to one entry, so it is emailed only once. State is a flat JSON map of
``id -> {first_seen, title}``; entries older than ``MAX_AGE_DAYS`` are pruned on
write so the file stays small. ``today`` is injectable for deterministic tests.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .models import Opportunity

MAX_AGE_DAYS = 120

# Query parameters that never identify the resource — strip them so links that
# differ only by tracking params collapse to one ID.
_TRACKING_PARAM_PREFIXES = ("utm_",)
_TRACKING_PARAM_KEYS = {"ref", "ref_src", "source", "fbclid", "gclid", "mc_cid", "mc_eid"}

_WHITESPACE_RE = re.compile(r"\s+")


def normalize_title(title: str) -> str:
    return _WHITESPACE_RE.sub(" ", title).strip().lower()


def canonicalize_url(url: str) -> str:
    """Lowercase scheme/host, drop fragment + tracking params, strip trailing slash."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    path = parts.path.rstrip("/")
    kept = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith(_TRACKING_PARAM_PREFIXES)
        and k.lower() not in _TRACKING_PARAM_KEYS
    ]
    query = urlencode(sorted(kept))
    return urlunsplit((scheme, netloc, path, query, ""))


def stable_id(opp: Opportunity) -> str:
    """Deterministic ID for an opportunity.

    Prefers the canonical URL; falls back to source_repo|title|deadline when there
    is no link.
    """
    if opp.link:
        key = canonicalize_url(opp.link)
    else:
        key = "|".join(
            [
                (opp.source_repo or "").lower(),
                normalize_title(opp.title),
                (opp.deadline or "").strip().lower(),
            ]
        )
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# Persistent state
# --------------------------------------------------------------------------- #


def load_seen(path: Path | str) -> dict[str, dict]:
    p = Path(path)
    if not p.exists():
        return {}
    text = p.read_text().strip()
    if not text:
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"{p} does not contain a JSON object")
    return data


def save_seen(path: Path | str, seen: dict[str, dict]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(seen, indent=2, sort_keys=True) + "\n")


def filter_new(
    opportunities: list[Opportunity], seen: dict[str, dict]
) -> list[Opportunity]:
    """Return opportunities whose stable ID is not already in ``seen``.

    De-dups within the batch too (two candidates with the same ID collapse).
    """
    out: list[Opportunity] = []
    batch_ids: set[str] = set()
    for opp in opportunities:
        oid = stable_id(opp)
        if oid in seen or oid in batch_ids:
            continue
        batch_ids.add(oid)
        out.append(opp)
    return out


def mark_seen(
    seen: dict[str, dict],
    opportunities: list[Opportunity],
    *,
    today: date | None = None,
) -> dict[str, dict]:
    """Add opportunities to ``seen`` (mutates and returns it)."""
    today = today or date.today()
    stamp = today.isoformat()
    for opp in opportunities:
        oid = stable_id(opp)
        if oid not in seen:
            seen[oid] = {"first_seen": stamp, "title": opp.title}
    return seen


def prune(
    seen: dict[str, dict], *, today: date | None = None, max_age_days: int = MAX_AGE_DAYS
) -> dict[str, dict]:
    """Drop entries whose first_seen is older than ``max_age_days``.

    Entries with a missing/unparseable date are kept (we can't age them, and
    dropping them risks re-emailing).
    """
    today = today or date.today()
    kept: dict[str, dict] = {}
    for oid, entry in seen.items():
        first_seen = entry.get("first_seen") if isinstance(entry, dict) else None
        if not first_seen:
            kept[oid] = entry
            continue
        try:
            seen_date = datetime.fromisoformat(first_seen).date()
        except ValueError:
            kept[oid] = entry
            continue
        if (today - seen_date).days <= max_age_days:
            kept[oid] = entry
    return kept
