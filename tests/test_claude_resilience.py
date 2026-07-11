"""Every Claude call must degrade gracefully — an API error or truncated/invalid
response should be logged and skipped, never crash the (unattended) run."""

import anthropic
import httpx
import pytest
from pydantic import ValidationError

from gadget.claude_client import ClaudeClient, _Extraction
from gadget.models import Opportunity

OPP = Opportunity(title="X", type="internship")  # type: ignore[arg-type]


def _api_error():
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx.Response(500, request=request)
    return anthropic.APIStatusError("boom", response=response, body=None)


class _RaisingMessages:
    def __init__(self, exc):
        self._exc = exc

    def parse(self, **kwargs):
        raise self._exc


class _RaisingAnthropic:
    def __init__(self, exc):
        self.messages = _RaisingMessages(exc)


def _client(exc):
    return ClaudeClient(client=_RaisingAnthropic(exc))


# A ValidationError like the real truncated-JSON failure.
def _validation_error():
    try:
        _Extraction.model_validate({"opportunities": "not a list"})
    except ValidationError as e:
        return e
    raise AssertionError("expected ValidationError")


@pytest.mark.parametrize("exc_factory", [_api_error, _validation_error])
def test_extract_swallows_errors(exc_factory):
    assert _client(exc_factory()).extract_opportunities("some text", "o/r") == []


@pytest.mark.parametrize("exc_factory", [_api_error, _validation_error])
def test_prescore_swallows_errors_returns_zero(exc_factory):
    assert _client(exc_factory()).prescore("profile", OPP) == 0.0


@pytest.mark.parametrize("exc_factory", [_api_error, _validation_error])
def test_match_swallows_errors_returns_ineligible(exc_factory):
    score, reason, eligible = _client(exc_factory()).match("profile", OPP)
    assert score == 0.0
    assert eligible is False
