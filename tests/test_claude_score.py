import pytest

from gadget.claude_client import (
    ClaudeClient,
    _Match,
    _PreScore,
)
from gadget.models import Opportunity


class _Resp:
    def __init__(self, parsed_output):
        self.parsed_output = parsed_output


class _Messages:
    def __init__(self, prescore_out, match_out):
        self._prescore_out = prescore_out
        self._match_out = match_out
        self.calls = []

    def parse(self, **kwargs):
        self.calls.append(kwargs)
        fmt = kwargs.get("output_format")
        if fmt is _PreScore:
            return _Resp(self._prescore_out)
        if fmt is _Match:
            return _Resp(self._match_out)
        raise AssertionError(f"unexpected output_format {fmt}")


class _FakeAnthropic:
    def __init__(self, prescore_out=None, match_out=None):
        self.messages = _Messages(prescore_out, match_out)


def _client(**kw):
    fake = _FakeAnthropic(**kw)
    return ClaudeClient(client=fake), fake


OPP = Opportunity(title="SWE Intern", type="internship")  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# prescore
# --------------------------------------------------------------------------- #


def test_prescore_returns_relevance_and_uses_haiku():
    client, fake = _client(prescore_out=_PreScore(relevance=0.8, reason="fits"))
    assert client.prescore("profile", OPP) == 0.8
    assert fake.messages.calls[0]["model"] == "claude-haiku-4-5"
    # profile is carried in a cacheable system block
    sys = fake.messages.calls[0]["system"]
    assert sys[0]["cache_control"] == {"type": "ephemeral"}
    assert "profile" in sys[0]["text"]


@pytest.mark.parametrize("raw,expected", [(1.5, 1.0), (-0.2, 0.0), (0.42, 0.42)])
def test_prescore_clamps(raw, expected):
    client, _ = _client(prescore_out=_PreScore(relevance=raw))
    assert client.prescore("p", OPP) == expected


def test_prescore_none_parsed_returns_zero():
    client, _ = _client(prescore_out=None)
    assert client.prescore("p", OPP) == 0.0


# --------------------------------------------------------------------------- #
# match
# --------------------------------------------------------------------------- #


def test_match_returns_tuple_and_uses_opus_without_thinking():
    client, fake = _client(
        match_out=_Match(score=0.9, eligible=True, reason="strong fit")
    )
    score, reason, eligible = client.match("profile", OPP)
    assert (score, reason, eligible) == (0.9, "strong fit", True)
    call = fake.messages.calls[0]
    assert call["model"] == "claude-opus-4-8"
    # adaptive thinking was dropped for speed/cost — it must not be sent
    assert "thinking" not in call


def test_match_clamps_score():
    client, _ = _client(match_out=_Match(score=1.4, eligible=True, reason="x"))
    score, _, _ = client.match("p", OPP)
    assert score == 1.0


def test_match_none_parsed_returns_ineligible():
    client, _ = _client(match_out=None)
    score, reason, eligible = client.match("p", OPP)
    assert score == 0.0
    assert eligible is False
