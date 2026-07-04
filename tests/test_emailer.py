import pytest

from gadget.emailer import (
    RenderedEmail,
    render_digest,
    send_email,
    write_preview,
)
from gadget.models import Opportunity, ScoredOpportunity
from gadget.settings import Settings


def _scored(title, otype, *, link="https://x.co", opened="2027-01-01", deadline="2027-02-01",
            reason="fits", score=0.9):
    opp = Opportunity(
        title=title, type=otype, link=link, date_opened=opened, deadline=deadline  # type: ignore[arg-type]
    )
    return ScoredOpportunity(opportunity=opp, score=score, eligible=True, reason=reason)


# --------------------------------------------------------------------------- #
# render_digest
# --------------------------------------------------------------------------- #


def test_render_includes_all_required_fields():
    scored = [_scored("Google STEP", "internship", link="https://g.co/step",
                       opened="2027-01-05", deadline="2027-03-01", reason="early-career SWE")]
    r = render_digest(scored, run_label="2027-07-04 AM", sources_checked=5, candidates=40)
    # title, date opened, deadline, and link all appear
    assert "Google STEP" in r.html
    assert 'href="https://g.co/step"' in r.html
    assert "2027-01-05" in r.html  # date opened
    assert "2027-03-01" in r.html  # deadline
    assert "early-career SWE" in r.html  # match reason
    assert r.subject == "[Opportunities] 1 new — 2027-07-04 AM"
    assert "checked 5 sources, 40 candidates" in r.html


def test_render_groups_in_priority_order():
    scored = [
        _scored("WIT Program", "women_in_tech", score=0.8),
        _scored("Some Intern", "internship", score=0.95),
    ]
    r = render_digest(scored, run_label="x", sources_checked=1, candidates=2)
    # Internships group renders before Women in Tech group.
    assert r.html.index("Internships") < r.html.index("Women in Tech")


def test_render_pluralization():
    two = [_scored("A", "internship"), _scored("B", "fellowship")]
    assert "2 new" in render_digest(two, run_label="x", sources_checked=1, candidates=2).subject
    one = [_scored("A", "internship")]
    r = render_digest(one, run_label="x", sources_checked=1, candidates=1)
    assert "1 new" in r.subject
    assert "1 new opportunity" in r.html  # singular in heading


def test_render_missing_dates_show_not_specified():
    scored = [_scored("No Dates", "hackathon", opened=None, deadline=None)]
    r = render_digest(scored, run_label="x", sources_checked=1, candidates=1)
    assert "Not specified" in r.html
    assert "Not specified" in r.text


def test_render_escapes_html_in_content():
    scored = [_scored("<script>alert(1)</script>", "internship", reason="a & b <tag>")]
    r = render_digest(scored, run_label="x", sources_checked=1, candidates=1)
    assert "<script>alert(1)</script>" not in r.html  # escaped
    assert "&lt;script&gt;" in r.html
    assert "&amp;" in r.html  # reason ampersand escaped


def test_render_empty_digest_is_heartbeat():
    r = render_digest([], run_label="2027-07-04 PM", sources_checked=6, candidates=12)
    assert r.subject == "[Opportunities] No new matches — 2027-07-04 PM"
    assert "No new opportunities" in r.html
    assert "checked 6 sources, 12 candidates" in r.html
    assert "No new opportunities" in r.text


def test_render_item_without_link_or_date_omits_all_anchors():
    # No opportunity link and no firm deadline -> no anchors at all.
    scored = [_scored("Linkless", "other", link=None, deadline=None)]
    r = render_digest(scored, run_label="x", sources_checked=1, candidates=1)
    assert "Linkless" in r.html
    assert "href=" not in r.html


def test_render_shows_calendar_button_for_firm_deadline():
    scored = [_scored("Has Deadline", "internship", deadline="2027-03-01")]
    r = render_digest(scored, run_label="x", sources_checked=1, candidates=1)
    assert "calendar.google.com/calendar/render" in r.html
    assert "20270301%2F20270302" in r.html or "20270301/20270302" in r.html


def test_render_omits_calendar_button_for_rolling_deadline():
    scored = [_scored("Rolling One", "internship", deadline="Rolling")]
    r = render_digest(scored, run_label="x", sources_checked=1, candidates=1)
    assert "calendar.google.com" not in r.html


# --------------------------------------------------------------------------- #
# send_email
# --------------------------------------------------------------------------- #


class FakeSMTP:
    def __init__(self, host, port):
        self.host, self.port = host, port
        self.started = False
        self.login_args = None
        self.sent = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self):
        self.started = True

    def login(self, user, password):
        self.login_args = (user, password)

    def send_message(self, msg):
        self.sent = msg


def _settings():
    return Settings(
        gmail_address="me@gmail.com",
        gmail_app_password="app-pw",
        recipient_email="to@x.org",
    )


def test_send_email_flow():
    created = []

    def factory(host, port):
        inst = FakeSMTP(host, port)
        created.append(inst)
        return inst

    rendered = RenderedEmail(subject="Subj", html="<b>hi</b>", text="hi")
    send_email(_settings(), rendered, smtp_factory=factory)

    smtp = created[0]
    assert (smtp.host, smtp.port) == ("smtp.gmail.com", 587)
    assert smtp.started is True
    assert smtp.login_args == ("me@gmail.com", "app-pw")
    msg = smtp.sent
    assert msg["Subject"] == "Subj"
    assert msg["From"] == "me@gmail.com"
    assert msg["To"] == "to@x.org"
    # both plain-text and html alternatives present
    types = {p.get_content_type() for p in msg.walk()}
    assert "text/plain" in types
    assert "text/html" in types


def test_send_email_requires_credentials():
    rendered = RenderedEmail(subject="s", html="h", text="t")
    incomplete = Settings(gmail_address="me@gmail.com")  # missing password + recipient
    with pytest.raises(RuntimeError):
        send_email(incomplete, rendered, smtp_factory=FakeSMTP)


# --------------------------------------------------------------------------- #
# write_preview
# --------------------------------------------------------------------------- #


def test_write_preview_creates_file(tmp_path):
    rendered = RenderedEmail(subject="s", html="<h1>preview</h1>", text="t")
    out = tmp_path / "nested" / "preview.html"
    write_preview(rendered, out)
    assert out.read_text() == "<h1>preview</h1>"
