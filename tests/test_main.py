from datetime import datetime

from gadget.main import _parse_args, run_label, run_pipeline
from gadget.models import Profile, SourcesConfig
from gadget.settings import Settings

README = """# Summer 2027 Internships

| Company | Role | Application | Deadline |
| --- | --- | --- | --- |
| Google | STEP Intern | [Apply](https://g.co/step) | 2027-03-01 |
| Microsoft | Explore Intern | https://ms.co/explore | Rolling |
"""

NOW = datetime(2027, 7, 10, 9, 0, 0)  # 9am -> AM


class FakeGH:
    def __init__(self, readme=README, issues=None, search=None):
        self._readme = readme
        self._issues = issues or []
        self._search = search or []
        self.closed = False

    def get_readme(self, repo):
        return self._readme

    def list_open_issues(self, repo, max_issues=30):
        return self._issues

    def search_repositories(self, query, max_pages=3):
        return self._search

    def close(self):
        self.closed = True


class FakeClaude:
    def __init__(self, prescore=0.9, match=(0.9, "good fit", True)):
        self._prescore = prescore
        self._match = match

    def extract_opportunities(self, text, source_repo=None, url=None):
        return []  # structural parse handles the fixture

    def prescore(self, profile_text, opp):
        return self._prescore

    def match(self, profile_text, opp):
        return self._match


def _sources():
    return SourcesConfig(seed_repos=["o/r"], keyword_prefilter=["internship"])


def _run(**over):
    kwargs = dict(
        settings=Settings(),
        profile=Profile(summary="test"),
        sources=_sources(),
        gh=FakeGH(),
        claude=FakeClaude(),
        now=NOW,
    )
    kwargs.update(over)
    sent = []
    kwargs.setdefault("send", lambda s, r: sent.append(r))
    result = run_pipeline(**kwargs)
    return result, sent


# --------------------------------------------------------------------------- #
# run_label
# --------------------------------------------------------------------------- #


def test_run_label_am_pm():
    assert run_label(datetime(2027, 7, 10, 9, 0)) == "2027-07-10 AM"
    assert run_label(datetime(2027, 7, 10, 18, 0)) == "2027-07-10 PM"


# --------------------------------------------------------------------------- #
# dry-run
# --------------------------------------------------------------------------- #


def test_dry_run_no_send_no_state(tmp_path):
    state = tmp_path / "seen.json"
    preview = tmp_path / "preview.html"
    result, sent = _run(dry_run=True, state_file=state, preview_path=preview)
    assert sent == []  # nothing sent
    assert not state.exists()  # state untouched
    assert preview.exists()  # preview written
    assert result.matched == 2
    assert result.sent is False
    assert result.state_written is False


# --------------------------------------------------------------------------- #
# live run + dedup
# --------------------------------------------------------------------------- #


def test_live_run_sends_and_writes_state(tmp_path):
    state = tmp_path / "seen.json"
    result, sent = _run(state_file=state)
    assert len(sent) == 1
    assert result.matched == 2
    assert result.sent is True
    assert result.state_written is True
    assert state.exists()


def test_second_run_dedups(tmp_path):
    state = tmp_path / "seen.json"
    first, _ = _run(state_file=state)
    assert first.matched == 2
    # Same candidates again -> all already seen -> nothing new to match.
    second, sent2 = _run(state_file=state)
    assert second.matched == 0
    # send_on_empty defaults True, so an empty heartbeat still goes out.
    assert len(sent2) == 1
    assert second.sent is True


def test_empty_and_send_on_empty_false_skips_send(tmp_path):
    state = tmp_path / "seen.json"
    _run(state_file=state)  # first run marks everything seen
    sources = _sources()
    sources.send_on_empty = False
    result, sent = _run(state_file=state, sources=sources)
    assert result.matched == 0
    assert sent == []  # no heartbeat when send_on_empty is False
    assert result.sent is False


# --------------------------------------------------------------------------- #
# scoring gate integration
# --------------------------------------------------------------------------- #


def test_low_scores_produce_empty_digest(tmp_path):
    state = tmp_path / "seen.json"
    claude = FakeClaude(match=(0.2, "weak", True))  # below match_min
    result, sent = _run(state_file=state, claude=claude)
    assert result.matched == 0


def test_ineligible_filtered(tmp_path):
    state = tmp_path / "seen.json"
    claude = FakeClaude(match=(0.95, "seniors only", False))
    result, _ = _run(state_file=state, claude=claude)
    assert result.matched == 0


# --------------------------------------------------------------------------- #
# --no-claude
# --------------------------------------------------------------------------- #


def test_no_claude_includes_all_unscored_and_skips_state(tmp_path):
    state = tmp_path / "seen.json"
    result, sent = _run(claude=None, state_file=state)
    assert result.matched == 2  # both extracted, unscored
    assert result.state_written is False
    assert not state.exists()  # no-claude never persists
    assert len(sent) == 1  # still delivered (not a dry run)


# --------------------------------------------------------------------------- #
# arg parsing
# --------------------------------------------------------------------------- #


def test_parse_args_defaults():
    ns = _parse_args([])
    assert ns.dry_run is False
    assert ns.no_claude is False
    assert ns.limit is None


def test_parse_args_flags():
    ns = _parse_args(["--dry-run", "--limit", "5", "--no-claude"])
    assert ns.dry_run is True
    assert ns.limit == 5
    assert ns.no_claude is True
