import httpx
import pytest

from gadget.github_client import (
    LOW_REMAINING_THRESHOLD,
    MAX_SLEEP_SECONDS,
    GitHubClient,
    GitHubError,
)


def make_client(handler, *, token=None, max_retries=4, now=1000.0):
    """Build a GitHubClient backed by a MockTransport, recording sleep calls."""
    sleeps: list[float] = []
    transport = httpx.MockTransport(handler)
    client = GitHubClient(
        token=token,
        max_retries=max_retries,
        sleep=sleeps.append,
        now=lambda: now,
        client=httpx.Client(transport=transport),
    )
    return client, sleeps


# --------------------------------------------------------------------------- #
# Auth headers
# --------------------------------------------------------------------------- #


def test_auth_header_present_with_token():
    captured = {}

    def handler(request):
        captured["auth"] = request.headers.get("Authorization")
        captured["accept"] = request.headers.get("Accept")
        captured["version"] = request.headers.get("X-GitHub-Api-Version")
        return httpx.Response(200, json={"items": []})

    client, _ = make_client(handler, token="ghp_secret")
    client.request("GET", "/search/repositories", params={"q": "x"})
    assert captured["auth"] == "Bearer ghp_secret"
    assert captured["accept"] == "application/vnd.github+json"
    assert captured["version"] == "2022-11-28"


def test_no_auth_header_without_token():
    captured = {}

    def handler(request):
        captured["auth"] = request.headers.get("Authorization")
        return httpx.Response(200, json={"items": []})

    client, _ = make_client(handler)
    client.request("GET", "/search/repositories", params={"q": "x"})
    assert captured["auth"] is None


# --------------------------------------------------------------------------- #
# Pagination
# --------------------------------------------------------------------------- #


def test_search_paginates_until_no_next_link():
    def handler(request):
        page = int(request.url.params.get("page", "1"))
        if page == 1:
            return httpx.Response(
                200,
                json={"items": [{"full_name": "a/1"}, {"full_name": "a/2"}]},
                headers={"Link": '<...&page=2>; rel="next"'},
            )
        # page 2: full page but no "next" link -> stop after this page
        return httpx.Response(200, json={"items": [{"full_name": "a/3"}, {"full_name": "a/4"}]})

    client, _ = make_client(handler)
    items = client.search_repositories("q", per_page=2, max_pages=5)
    assert [i["full_name"] for i in items] == ["a/1", "a/2", "a/3", "a/4"]


def test_search_stops_on_short_page():
    def handler(request):
        page = int(request.url.params.get("page", "1"))
        if page == 1:
            return httpx.Response(
                200,
                json={"items": [{"full_name": "a/1"}, {"full_name": "a/2"}]},
                headers={"Link": '<...&page=2>; rel="next"'},
            )
        # short page (1 < per_page=2) -> stop even though a next link exists
        return httpx.Response(
            200,
            json={"items": [{"full_name": "a/3"}]},
            headers={"Link": '<...&page=3>; rel="next"'},
        )

    client, _ = make_client(handler)
    items = client.search_repositories("q", per_page=2, max_pages=5)
    assert len(items) == 3


def test_search_respects_max_pages():
    def handler(request):
        # Always a full page with a next link -> only max_pages should bound it.
        return httpx.Response(
            200,
            json={"items": [{"full_name": "a/1"}, {"full_name": "a/2"}]},
            headers={"Link": '<...>; rel="next"'},
        )

    client, _ = make_client(handler)
    items = client.search_repositories("q", per_page=2, max_pages=2)
    assert len(items) == 4  # exactly 2 pages


# --------------------------------------------------------------------------- #
# Rate limiting
# --------------------------------------------------------------------------- #


def test_secondary_rate_limit_retry_after_then_success():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(403, headers={"Retry-After": "5"}, text="secondary limit")
        return httpx.Response(200, json={"items": []})

    client, sleeps = make_client(handler)
    resp = client.request("GET", "/search/repositories", params={"q": "x"})
    assert resp.status_code == 200
    assert sleeps == [5.0]


def test_primary_rate_limit_sleeps_until_reset():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                403,
                headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1030"},
                text="rate limit",
            )
        return httpx.Response(200, json={"items": []})

    client, sleeps = make_client(handler, now=1000.0)
    client.request("GET", "/x")
    # reset(1030) - now(1000) + 1 == 31
    assert sleeps == [31.0]


def test_rate_limit_reset_too_far_raises_without_sleeping():
    def handler(request):
        return httpx.Response(
            403,
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "999999"},
            text="rate limit",
        )

    client, sleeps = make_client(handler, now=1000.0)
    with pytest.raises(GitHubError):
        client.request("GET", "/x")
    assert sleeps == []  # never slept because reset is beyond MAX_SLEEP_SECONDS


def test_retry_after_capped_at_max_sleep():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(403, headers={"Retry-After": "100000"})
        return httpx.Response(200, json={"items": []})

    client, sleeps = make_client(handler)
    client.request("GET", "/x")
    assert sleeps == [MAX_SLEEP_SECONDS]


# --------------------------------------------------------------------------- #
# Server errors + retries
# --------------------------------------------------------------------------- #


def test_5xx_backoff_then_success():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(502, text="bad gateway")
        return httpx.Response(200, json={"items": []})

    client, sleeps = make_client(handler)
    resp = client.request("GET", "/x")
    assert resp.status_code == 200
    assert sleeps == [1.0, 2.0]  # 2**0, 2**1


def test_5xx_exhausts_retries_and_raises():
    def handler(request):
        return httpx.Response(500, text="boom")

    client, _ = make_client(handler, max_retries=2)
    with pytest.raises(GitHubError):
        client.request("GET", "/x")


def test_transport_error_retries_then_raises():
    def handler(request):
        raise httpx.ConnectError("network down")

    client, sleeps = make_client(handler, max_retries=2)
    with pytest.raises(GitHubError):
        client.request("GET", "/x")
    assert len(sleeps) == 3  # one backoff per attempt (0,1,2)


def test_other_4xx_raises_immediately():
    def handler(request):
        return httpx.Response(422, text="unprocessable")

    client, sleeps = make_client(handler)
    with pytest.raises(GitHubError):
        client.request("GET", "/x")
    assert sleeps == []


# --------------------------------------------------------------------------- #
# Proactive throttle
# --------------------------------------------------------------------------- #


def test_maybe_throttle_pauses_when_budget_low():
    def handler(request):
        return httpx.Response(
            200,
            json={"items": []},
            headers={
                "X-RateLimit-Remaining": str(LOW_REMAINING_THRESHOLD),
                "X-RateLimit-Reset": "1010",
            },
        )

    client, sleeps = make_client(handler, now=1000.0)
    client.request("GET", "/x")
    assert sleeps == [11.0]  # 1010 - 1000 + 1


def test_no_throttle_when_budget_healthy():
    def handler(request):
        return httpx.Response(
            200,
            json={"items": []},
            headers={"X-RateLimit-Remaining": "500", "X-RateLimit-Reset": "1010"},
        )

    client, sleeps = make_client(handler, now=1000.0)
    client.request("GET", "/x")
    assert sleeps == []


# --------------------------------------------------------------------------- #
# README + issues
# --------------------------------------------------------------------------- #


def test_get_readme_returns_raw_text():
    def handler(request):
        assert request.headers.get("Accept") == "application/vnd.github.raw"
        return httpx.Response(200, text="# Opportunities\n- one")

    client, _ = make_client(handler)
    assert client.get_readme("owner/repo") == "# Opportunities\n- one"


def test_get_readme_404_returns_none():
    def handler(request):
        return httpx.Response(404, text="not found")

    client, _ = make_client(handler)
    assert client.get_readme("owner/repo") is None


def test_get_readme_error_raises():
    def handler(request):
        return httpx.Response(451, text="unavailable")

    client, _ = make_client(handler)
    with pytest.raises(GitHubError):
        client.get_readme("owner/repo")


def test_list_open_issues_non_list_body_returns_empty():
    # A moved/renamed repo or error can yield a JSON object, not a list.
    def handler(request):
        return httpx.Response(200, json={"message": "Moved", "url": "..."})

    client, _ = make_client(handler)
    assert client.list_open_issues("owner/repo") == []


def test_list_open_issues_filters_prs_and_caps():
    def handler(request):
        return httpx.Response(
            200,
            json=[
                {"title": "Issue A", "html_url": "u/a"},
                {"title": "PR B", "html_url": "u/b", "pull_request": {"url": "x"}},
                {"title": "Issue C", "html_url": "u/c"},
            ],
        )

    client, _ = make_client(handler)
    issues = client.list_open_issues("owner/repo", max_issues=1)
    # PR filtered out, then capped to 1
    assert [i["title"] for i in issues] == ["Issue A"]
