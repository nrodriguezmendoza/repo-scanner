from gadget.claude_client import (
    ClaudeClient,
    _ExtractedOpp,
    _Extraction,
)
from gadget.models import OpportunityType


class _Resp:
    def __init__(self, parsed_output):
        self.parsed_output = parsed_output


class _Messages:
    def __init__(self, parsed_output):
        self._parsed_output = parsed_output
        self.calls = []

    def parse(self, **kwargs):
        self.calls.append(kwargs)
        return _Resp(self._parsed_output)


class _FakeAnthropic:
    def __init__(self, parsed_output):
        self.messages = _Messages(parsed_output)


def _client(parsed_output):
    fake = _FakeAnthropic(parsed_output)
    return ClaudeClient(client=fake), fake


def test_extract_maps_fields_and_coerces_type():
    parsed = _Extraction(
        opportunities=[
            _ExtractedOpp(
                title="Rewriting the Code Fellowship",
                type="women in tech",  # coerced
                link=None,  # -> falls back to url
                deadline="2027-03-01",
            ),
            _ExtractedOpp(title="Intern", type="internship", link="https://x.co"),
        ]
    )
    client, fake = _client(parsed)
    opps = client.extract_opportunities("some text", "o/r", "https://github.com/o/r")

    assert len(opps) == 2
    rtc = opps[0]
    assert rtc.type is OpportunityType.WOMEN_IN_TECH
    assert rtc.link == "https://github.com/o/r"  # None link -> candidate url
    assert rtc.deadline == "2027-03-01"
    assert rtc.source_repo == "o/r"
    assert opps[1].link == "https://x.co"  # explicit link kept
    # Called the Haiku model with a Pydantic output_format.
    assert fake.messages.calls[0]["model"] == "claude-haiku-4-5"
    assert fake.messages.calls[0]["output_format"] is _Extraction


def test_extract_empty_text_makes_no_call():
    client, fake = _client(_Extraction(opportunities=[]))
    assert client.extract_opportunities("   ") == []
    assert fake.messages.calls == []  # no API call for empty input


def test_extract_none_parsed_output_returns_empty():
    client, _ = _client(None)
    assert client.extract_opportunities("text") == []


def test_extract_skips_blank_titles():
    parsed = _Extraction(
        opportunities=[
            _ExtractedOpp(title="   ", type="other"),
            _ExtractedOpp(title="Real One", type="other"),
        ]
    )
    client, _ = _client(parsed)
    opps = client.extract_opportunities("text", "o/r")
    assert [o.title for o in opps] == ["Real One"]


def test_extract_truncates_long_input():
    parsed = _Extraction(opportunities=[])
    client, fake = _client(parsed)
    client.extract_opportunities("x" * 10000, "o/r")
    sent = fake.messages.calls[0]["messages"][0]["content"]
    assert len(sent) == 6000  # MAX_EXTRACT_CHARS
