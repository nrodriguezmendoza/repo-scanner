"""Thin GitHub REST/Search API wrapper.

Handles auth, pagination, primary + secondary rate limits, and retries. Kept
deliberately small — we only need repo READMEs, open issues, and repository
search. ``sleep`` is injectable so tests never actually block.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx

API_ROOT = "https://api.github.com"
API_VERSION = "2022-11-28"

# Give up (rather than sleep) if a rate-limit reset is further out than this.
MAX_SLEEP_SECONDS = 90.0
# Proactively pause when the remaining primary-rate-limit budget hits this.
LOW_REMAINING_THRESHOLD = 1


class GitHubError(RuntimeError):
    """Raised for non-recoverable GitHub API responses."""


class GitHubClient:
    def __init__(
        self,
        token: str | None = None,
        *,
        base_url: str = API_ROOT,
        max_retries: int = 4,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], float] = time.time,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.max_retries = max_retries
        self._sleep = sleep
        self._now = now
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        # follow_redirects handles renamed repos (GitHub answers 301 for those).
        self._client = client or httpx.Client(
            headers=headers, timeout=30.0, follow_redirects=True
        )
        # If an external client was injected, make sure our headers are present.
        if client is not None:
            self._client.headers.update(headers)

    # -- low level ---------------------------------------------------------- #

    def _sleep_for_rate_limit(self, resp: httpx.Response) -> bool:
        """Sleep to recover from a rate-limit response. Returns True if we slept."""
        retry_after = resp.headers.get("Retry-After")
        if retry_after is not None:
            try:
                delay = float(retry_after)
            except ValueError:
                delay = 1.0
            self._sleep(min(delay, MAX_SLEEP_SECONDS))
            return True
        remaining = resp.headers.get("X-RateLimit-Remaining")
        reset = resp.headers.get("X-RateLimit-Reset")
        if remaining == "0" and reset is not None:
            delay = max(0.0, float(reset) - self._now()) + 1.0
            if delay <= MAX_SLEEP_SECONDS:
                self._sleep(delay)
                return True
        return False

    def _maybe_throttle(self, resp: httpx.Response) -> None:
        """Proactively pause when the remaining budget is nearly exhausted."""
        remaining = resp.headers.get("X-RateLimit-Remaining")
        reset = resp.headers.get("X-RateLimit-Reset")
        if remaining is None or reset is None:
            return
        try:
            if int(remaining) <= LOW_REMAINING_THRESHOLD:
                delay = max(0.0, float(reset) - self._now()) + 1.0
                if delay <= MAX_SLEEP_SECONDS:
                    self._sleep(delay)
        except ValueError:
            return

    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """Make a request with retry/backoff. ``path`` may be relative or absolute."""
        url = path if path.startswith("http") else f"{self.base_url}{path}"
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self._client.request(method, url, **kwargs)
            except httpx.TransportError as exc:  # network blip -> backoff + retry
                last_exc = exc
                self._sleep(min(2.0**attempt, MAX_SLEEP_SECONDS))
                continue

            # Rate limited (primary or secondary) -> recover and retry.
            if resp.status_code in (403, 429):
                if attempt < self.max_retries and self._sleep_for_rate_limit(resp):
                    continue
                raise GitHubError(
                    f"Rate limited on {method} {url}: {resp.status_code} {resp.text[:200]}"
                )

            # Transient server error -> exponential backoff + retry.
            if resp.status_code >= 500:
                if attempt < self.max_retries:
                    self._sleep(min(2.0**attempt, MAX_SLEEP_SECONDS))
                    continue
                raise GitHubError(f"Server error on {method} {url}: {resp.status_code}")

            if resp.status_code >= 400:
                raise GitHubError(
                    f"GitHub error on {method} {url}: {resp.status_code} {resp.text[:200]}"
                )

            self._maybe_throttle(resp)
            return resp

        raise GitHubError(f"Request to {url} failed after retries: {last_exc}")

    # -- high level --------------------------------------------------------- #

    def search_repositories(
        self, query: str, *, per_page: int = 100, max_pages: int = 3
    ) -> list[dict[str, Any]]:
        """Return repository search items across up to ``max_pages`` pages."""
        items: list[dict[str, Any]] = []
        for page in range(1, max_pages + 1):
            resp = self.request(
                "GET",
                "/search/repositories",
                params={"q": query, "per_page": per_page, "page": page},
            )
            batch = resp.json().get("items", [])
            items.extend(batch)
            # Stop when the page wasn't full or there's no "next" link.
            if len(batch) < per_page or 'rel="next"' not in resp.headers.get("Link", ""):
                break
        return items

    def get_readme(self, repo: str) -> str | None:
        """Return the raw README text for owner/name, or None if there is none."""
        resp = self._client.request(
            "GET",
            f"{self.base_url}/repos/{repo}/readme",
            headers={"Accept": "application/vnd.github.raw"},
        )
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            raise GitHubError(f"README fetch failed for {repo}: {resp.status_code}")
        return resp.text

    def list_open_issues(self, repo: str, *, max_issues: int = 30) -> list[dict[str, Any]]:
        """Return open issues (excluding pull requests) for owner/name."""
        resp = self.request(
            "GET",
            f"/repos/{repo}/issues",
            params={"state": "open", "per_page": min(max_issues, 100)},
        )
        data = resp.json()
        if not isinstance(data, list):  # error/redirect body -> no issues
            return []
        issues = [
            it for it in data if isinstance(it, dict) and "pull_request" not in it
        ]
        return issues[:max_issues]

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "GitHubClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
