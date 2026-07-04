from gadget.discover import (
    candidates_from_search,
    candidates_from_seed,
    discover,
)
from gadget.github_client import GitHubError
from gadget.models import Limits, SourcesConfig


class FakeClient:
    """Duck-typed stand-in for GitHubClient."""

    def __init__(self, *, readmes=None, issues=None, search=None, raise_on=()):
        self.readmes = readmes or {}
        self.issues = issues or {}
        self.search = search or {}
        self.raise_on = set(raise_on)

    def get_readme(self, repo):
        if "readme" in self.raise_on:
            raise GitHubError("boom")
        return self.readmes.get(repo)

    def list_open_issues(self, repo, max_issues=30):
        if "issues" in self.raise_on:
            raise GitHubError("boom")
        return self.issues.get(repo, [])

    def search_repositories(self, query, max_pages=3):
        if "search" in self.raise_on:
            raise GitHubError("boom")
        return self.search.get(query, [])


# --------------------------------------------------------------------------- #
# Seed repos
# --------------------------------------------------------------------------- #


def test_seed_builds_readme_and_issue_candidates():
    client = FakeClient(
        readmes={"o/r": "# README body"},
        issues={
            "o/r": [
                {"title": "Fellowship open", "body": "apply here", "html_url": "https://x/i/1"}
            ]
        },
    )
    cands = candidates_from_seed(client, "o/r")
    kinds = [c.kind for c in cands]
    assert kinds == ["readme", "issue"]
    assert cands[0].text == "# README body"
    assert cands[0].url == "https://github.com/o/r"
    assert "Fellowship open" in cands[1].text
    assert cands[1].url == "https://x/i/1"


def test_seed_missing_readme_is_skipped():
    client = FakeClient(readmes={}, issues={"o/r": []})
    cands = candidates_from_seed(client, "o/r")
    assert cands == []


def test_seed_readme_error_still_returns_issues():
    client = FakeClient(
        issues={"o/r": [{"title": "T", "body": "B", "html_url": "u"}]},
        raise_on=("readme",),
    )
    cands = candidates_from_seed(client, "o/r")
    assert [c.kind for c in cands] == ["issue"]


def test_seed_issue_error_still_returns_readme():
    client = FakeClient(readmes={"o/r": "body"}, raise_on=("issues",))
    cands = candidates_from_seed(client, "o/r")
    assert [c.kind for c in cands] == ["readme"]


def test_seed_issue_with_missing_body_and_title():
    client = FakeClient(
        readmes={},
        issues={"o/r": [{"html_url": "https://x/i/9"}]},  # no title/body
    )
    cands = candidates_from_seed(client, "o/r")
    assert cands[0].text == ""  # title+body both empty, stripped
    assert cands[0].url == "https://x/i/9"


def test_seed_issue_without_html_url_falls_back_to_repo():
    client = FakeClient(readmes={}, issues={"o/r": [{"title": "T", "body": "B"}]})
    cands = candidates_from_seed(client, "o/r")
    assert cands[0].url == "https://github.com/o/r"


# --------------------------------------------------------------------------- #
# Search
# --------------------------------------------------------------------------- #


def test_search_builds_one_candidate_per_repo():
    client = FakeClient(
        search={
            "q": [
                {
                    "full_name": "a/b",
                    "description": "SWE internships",
                    "topics": ["internship", "swe"],
                    "html_url": "https://github.com/a/b",
                }
            ]
        }
    )
    cands = candidates_from_search(client, "q", max_pages=1)
    assert len(cands) == 1
    assert cands[0].kind == "repo_search"
    assert "SWE internships" in cands[0].text
    assert "internship" in cands[0].text  # topics included


def test_search_skips_items_without_full_name():
    client = FakeClient(search={"q": [{"description": "no name"}, {"full_name": "a/b"}]})
    cands = candidates_from_search(client, "q", max_pages=1)
    assert [c.source_repo for c in cands] == ["a/b"]


def test_search_handles_missing_description_and_topics():
    client = FakeClient(search={"q": [{"full_name": "a/b"}]})
    cands = candidates_from_search(client, "q", max_pages=1)
    assert cands[0].text == "a/b"  # name only, blanks stripped


def test_search_error_returns_empty():
    client = FakeClient(raise_on=("search",))
    assert candidates_from_search(client, "q", max_pages=1) == []


# --------------------------------------------------------------------------- #
# discover() aggregation
# --------------------------------------------------------------------------- #


def test_discover_dedups_by_url():
    # Same repo surfaced by a seed and a search must collapse to one candidate.
    client = FakeClient(
        readmes={"a/b": "readme"},
        search={
            "q": [{"full_name": "a/b", "html_url": "https://github.com/a/b"}]
        },
    )
    cfg = SourcesConfig(seed_repos=["a/b"], search_queries=["q"])
    cands = discover(client, cfg)
    urls = [c.url for c in cands]
    assert urls.count("https://github.com/a/b") == 1


def test_discover_respects_max_candidates_cap():
    client = FakeClient(
        search={
            "q": [
                {"full_name": f"a/{i}", "html_url": f"https://github.com/a/{i}"}
                for i in range(10)
            ]
        }
    )
    cfg = SourcesConfig(search_queries=["q"], limits=Limits(max_candidates=3))
    cands = discover(client, cfg)
    assert len(cands) == 3


def test_discover_empty_config_returns_empty():
    client = FakeClient()
    assert discover(client, SourcesConfig()) == []
