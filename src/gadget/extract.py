"""Turn a raw candidate into structured Opportunities.

Two tiers, cheap first:
1. Structural parse — markdown pipe tables and JSON arrays (zero tokens). Handles
   the bulk of curated job-board / opportunity-list repos.
2. Haiku fallback — for messy prose (issue bodies), an injected extractor calls
   Claude. ``repo_search`` candidates (just a repo name + description) are never
   sent to the fallback; they rarely describe one concrete opportunity.

Missing fields are left as ``None`` and never guessed.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable

from .models import Opportunity, OpportunityType, RawCandidate

log = logging.getLogger(__name__)

# A callable that extracts opportunities from free text (implemented by ClaudeClient).
HaikuExtractor = Callable[[str, str | None, str | None], list[Opportunity]]

# Long-README fallback: split into small chunks so a Haiku call never runs out of
# output room mid-JSON, and cap the chunk count so one huge file can't fan out
# into unbounded calls.
FALLBACK_CHUNK_CHARS = 2500
MAX_FALLBACK_CHUNKS = 8

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)[^)]*\)")
# Stop at whitespace, table pipes, closing brackets, and HTML/quote delimiters
# so a URL embedded in `<a href="URL"><img ...>` doesn't swallow trailing markup.
_URL_RE = re.compile(r"""https?://[^\s|)\]"'<>]+""")
_SEP_CELL_RE = re.compile(r"^:?-+:?$")

# Header aliases (lowercased) -> logical field.
_TITLE_KEYS = ("role", "position", "title", "program", "opportunity", "name")
_COMPANY_KEYS = ("company", "organization", "organisation", "org", "employer")
_LINK_KEYS = ("link", "url", "apply", "application", "application/link", "listing")
_DEADLINE_KEYS = ("deadline", "due", "closes", "close date", "closing", "expires")
_OPENED_KEYS = ("date opened", "opened", "posted", "date added", "added", "date", "date posted")

# Type inference order matters: more specific signals win. "women in tech
# internship" is still an internship, so INTERNSHIP is checked before WOMEN_IN_TECH.
_TYPE_SIGNALS: list[tuple[OpportunityType, tuple[str, ...]]] = [
    (OpportunityType.HACKATHON, ("hackathon", "hack ")),
    (OpportunityType.SCHOLARSHIP, ("scholarship",)),
    (OpportunityType.FELLOWSHIP, ("fellowship", "fellow")),
    (OpportunityType.CONFERENCE, ("conference", "cfp", "call for papers", "call for speakers")),
    (OpportunityType.INTERNSHIP, ("internship", "intern")),
    (OpportunityType.WOMEN_IN_TECH, ("women in tech", "grace hopper", "rewriting the code")),
]


def infer_type(text: str) -> OpportunityType:
    low = text.lower()
    for otype, signals in _TYPE_SIGNALS:
        if any(sig in low for sig in signals):
            return otype
    return OpportunityType.OTHER


def _extract_url(cell: str) -> str | None:
    m = _MD_LINK_RE.search(cell)
    if m:
        return m.group(2)
    m = _URL_RE.search(cell)
    return m.group(0) if m else None


def _strip_markdown(cell: str) -> str:
    """Turn `[text](url)` into `text` and drop emphasis/backticks for display fields."""
    text = _MD_LINK_RE.sub(r"\1", cell)
    text = text.replace("**", "").replace("`", "").replace("*", "")
    return text.strip()


def _row_cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def parse_markdown_tables(text: str) -> list[dict[str, str]]:
    """Return a list of row dicts (header -> cell) for every pipe table in ``text``."""
    lines = text.splitlines()
    rows: list[dict[str, str]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        # A header row is any '|' line immediately followed by a separator row.
        if "|" in line and "|" in nxt:
            sep_cells = _row_cells(nxt)
            if sep_cells and all(_SEP_CELL_RE.match(c) for c in sep_cells if c != ""):
                headers = [h.lower() for h in _row_cells(line)]
                j = i + 2
                while j < len(lines) and "|" in lines[j]:
                    cells = _row_cells(lines[j])
                    if cells and any(cells):
                        row = {
                            headers[k]: cells[k]
                            for k in range(min(len(headers), len(cells)))
                        }
                        rows.append(row)
                    j += 1
                i = j
                continue
        i += 1
    return rows


def _first_present(row: dict[str, str], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        if key in row and row[key].strip():
            return row[key].strip()
    return None


def _row_to_opportunity(
    row: dict[str, str], source_repo: str | None, url: str | None
) -> Opportunity | None:
    # Normalize keys so snake_case JSON keys (date_opened) match space-based
    # aliases (date opened). Values are untouched.
    row = {str(k).replace("_", " ").strip().lower(): v for k, v in row.items()}
    role = _first_present(row, _TITLE_KEYS)
    company = _first_present(row, _COMPANY_KEYS)
    if role and company:
        title = f"{_strip_markdown(company)} — {_strip_markdown(role)}"
    elif role:
        title = _strip_markdown(role)
    elif company:
        title = _strip_markdown(company)
    else:
        return None
    if not title:
        return None

    link_cell = _first_present(row, _LINK_KEYS)
    link = _extract_url(link_cell) if link_cell else None
    if not link:
        for value in row.values():  # any cell may carry a link
            link = _extract_url(value)
            if link:
                break

    deadline = _first_present(row, _DEADLINE_KEYS)
    opened = _first_present(row, _OPENED_KEYS)
    row_text = " ".join(row.values())

    # Honor an explicit `type` field (common in JSON sources); otherwise infer.
    explicit_type = row.get("type", "").strip() if isinstance(row.get("type"), str) else ""
    otype = OpportunityType.coerce(explicit_type) if explicit_type else OpportunityType.OTHER
    if otype is OpportunityType.OTHER:
        otype = infer_type(f"{title} {row_text} {source_repo or ''}")

    return Opportunity(
        title=title,
        type=otype,
        link=link or url,
        date_opened=_strip_markdown(opened) if opened else None,
        deadline=_strip_markdown(deadline) if deadline else None,
        source_repo=source_repo,
        raw_text=row_text,
    )


def parse_json_opportunities(
    text: str, source_repo: str | None, url: str | None
) -> list[Opportunity]:
    """Parse a JSON array/object of opportunities. Returns [] if not JSON."""
    stripped = text.strip()
    if not stripped or stripped[0] not in "[{":
        return []
    try:
        data = json.loads(stripped)
    except (json.JSONDecodeError, ValueError):
        return []
    records = data if isinstance(data, list) else [data]
    out: list[Opportunity] = []
    for rec in records:
        if not isinstance(rec, dict):
            continue
        low = {str(k).lower(): ("" if v is None else str(v)) for k, v in rec.items()}
        opp = _row_to_opportunity(low, source_repo, url)
        if opp:
            out.append(opp)
    return out


def structural_parse(candidate: RawCandidate) -> list[Opportunity]:
    opps = parse_json_opportunities(candidate.text, candidate.source_repo, candidate.url)
    if opps:
        return opps
    rows = parse_markdown_tables(candidate.text)
    return [
        opp
        for row in rows
        if (opp := _row_to_opportunity(row, candidate.source_repo, candidate.url))
    ]


def _chunk_text(text: str, size: int) -> list[str]:
    """Split text into <=size chunks on line boundaries (never mid-line)."""
    chunks: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        if current and len(current) + len(line) > size:
            chunks.append(current)
            current = line
        else:
            current += line
    if current:
        chunks.append(current)
    return chunks


def _dedup(opps: list[Opportunity]) -> list[Opportunity]:
    """Drop duplicates (same normalized title + link) from combined chunk results."""
    seen: set[tuple[str, str | None]] = set()
    out: list[Opportunity] = []
    for opp in opps:
        key = (opp.title.strip().lower(), opp.link)
        if key in seen:
            continue
        seen.add(key)
        out.append(opp)
    return out


def extract(
    candidate: RawCandidate, haiku_extractor: HaikuExtractor | None = None
) -> list[Opportunity]:
    """Structural parse first; fall back to the Haiku extractor for messy text.

    Short candidates (issues, small READMEs) go through in one Haiku call. Long
    READMEs that structural parsing couldn't handle are chunked so no single call
    truncates, with a hard cap on chunk count.
    """
    opps = structural_parse(candidate)
    if opps:
        return opps
    if haiku_extractor is None or candidate.kind == "repo_search":
        return []

    text = candidate.text
    if len(text) <= FALLBACK_CHUNK_CHARS:
        return haiku_extractor(text, candidate.source_repo, candidate.url)

    chunks = _chunk_text(text, FALLBACK_CHUNK_CHARS)
    if len(chunks) > MAX_FALLBACK_CHUNKS:
        log.warning(
            "%s: %d chunks exceed cap %d; extracting first %d only (tail skipped)",
            candidate.source_repo,
            len(chunks),
            MAX_FALLBACK_CHUNKS,
            MAX_FALLBACK_CHUNKS,
        )
        chunks = chunks[:MAX_FALLBACK_CHUNKS]

    results: list[Opportunity] = []
    for chunk in chunks:
        results.extend(haiku_extractor(chunk, candidate.source_repo, candidate.url))
    return _dedup(results)
