"""Turn the configured sources into raw candidates for the pipeline.

Seed repos are read in full (README + open issues). Search queries return
repositories, each contributing a lightweight candidate built from its name,
description, and topics — we do NOT fetch a README for every search hit (that
would blow the rate-limit budget); extraction can decide what's worth a closer
look. Everything is capped by ``sources.limits`` to stay well under API limits.
"""

from __future__ import annotations

import logging

from .github_client import GitHubClient, GitHubError
from .models import RawCandidate, SourcesConfig

log = logging.getLogger(__name__)


def _repo_url(repo: str) -> str:
    return f"https://github.com/{repo}"


def candidates_from_seed(client: GitHubClient, repo: str) -> list[RawCandidate]:
    """README + open issues for a single seed repo."""
    out: list[RawCandidate] = []
    try:
        readme = client.get_readme(repo)
    except GitHubError as exc:
        log.warning("skipping README for %s: %s", repo, exc)
        readme = None
    if readme:
        out.append(
            RawCandidate(source_repo=repo, url=_repo_url(repo), text=readme, kind="readme")
        )
    try:
        issues = client.list_open_issues(repo)
    except GitHubError as exc:
        log.warning("skipping issues for %s: %s", repo, exc)
        issues = []
    for issue in issues:
        title = issue.get("title") or ""
        body = issue.get("body") or ""
        out.append(
            RawCandidate(
                source_repo=repo,
                url=issue.get("html_url") or _repo_url(repo),
                text=f"{title}\n\n{body}".strip(),
                kind="issue",
            )
        )
    return out


def candidates_from_search(
    client: GitHubClient, query: str, *, max_pages: int
) -> list[RawCandidate]:
    """One candidate per repository returned by a search query."""
    out: list[RawCandidate] = []
    try:
        items = client.search_repositories(query, max_pages=max_pages)
    except GitHubError as exc:
        log.warning("search failed for %r: %s", query, exc)
        return out
    for repo in items:
        full_name = repo.get("full_name")
        if not full_name:
            continue
        description = repo.get("description") or ""
        topics = " ".join(repo.get("topics") or [])
        text = f"{full_name}\n{description}\n{topics}".strip()
        out.append(
            RawCandidate(
                source_repo=full_name,
                url=repo.get("html_url") or _repo_url(full_name),
                text=text,
                kind="repo_search",
            )
        )
    return out


def discover(client: GitHubClient, sources: SourcesConfig) -> list[RawCandidate]:
    """Collect candidates from all seed repos and search queries, de-duplicated by URL."""
    candidates: list[RawCandidate] = []
    for repo in sources.seed_repos:
        candidates.extend(candidates_from_seed(client, repo))
    for query in sources.search_queries:
        candidates.extend(
            candidates_from_search(
                client, query, max_pages=sources.limits.max_search_pages_per_query
            )
        )

    # De-dup by URL (a repo can surface via multiple queries) and cap the total.
    seen: set[str] = set()
    deduped: list[RawCandidate] = []
    for cand in candidates:
        if cand.url in seen:
            continue
        seen.add(cand.url)
        deduped.append(cand)
        if len(deduped) >= sources.limits.max_candidates:
            break
    log.info("discovered %d candidates (from %d raw)", len(deduped), len(candidates))
    return deduped
