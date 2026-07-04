"""Render the digest to HTML/plain-text and send it via Gmail SMTP.

Opportunities are grouped by type (high-interest groups first). Each item shows
the four required fields — title, date opened, deadline, link — plus the one-line
match reason. On an empty run a short heartbeat is produced so a silent failure
is distinguishable from a quiet day. ``send_email`` takes an injectable SMTP
factory so tests never open a socket.
"""

from __future__ import annotations

import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .calendar_link import calendar_link
from .models import OpportunityType, ScoredOpportunity
from .settings import Settings

TEMPLATES_DIR = Path(__file__).parent / "templates"
SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 587
NOT_SPECIFIED = "Not specified"

# Display order (high-interest groups first) and human labels.
_GROUP_ORDER: list[OpportunityType] = [
    OpportunityType.INTERNSHIP,
    OpportunityType.WOMEN_IN_TECH,
    OpportunityType.FELLOWSHIP,
    OpportunityType.SCHOLARSHIP,
    OpportunityType.HACKATHON,
    OpportunityType.CONFERENCE,
    OpportunityType.OTHER,
]
_GROUP_LABELS = {
    OpportunityType.INTERNSHIP: "Internships",
    OpportunityType.WOMEN_IN_TECH: "Women in Tech",
    OpportunityType.FELLOWSHIP: "Fellowships",
    OpportunityType.SCHOLARSHIP: "Scholarships",
    OpportunityType.HACKATHON: "Hackathons",
    OpportunityType.CONFERENCE: "Conferences",
    OpportunityType.OTHER: "Other",
}

_env = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(["html", "j2"]),
)


@dataclass
class RenderedEmail:
    subject: str
    html: str
    text: str


def _grouped(scored: list[ScoredOpportunity]) -> list[dict]:
    """Bucket scored opportunities by type, preserving best-first order within each."""
    buckets: dict[OpportunityType, list[dict]] = {t: [] for t in _GROUP_ORDER}
    for s in scored:
        opp = s.opportunity
        buckets[opp.type].append(
            {
                "title": opp.title,
                "link": opp.link,
                "date_opened": opp.date_opened or NOT_SPECIFIED,
                "deadline": opp.deadline or NOT_SPECIFIED,
                "reason": s.reason,
                # Present only when the deadline resolves to a concrete date.
                "calendar_url": calendar_link(opp.title, opp.deadline, opp.link),
            }
        )
    return [
        {"label": _GROUP_LABELS[t], "entries": buckets[t]}
        for t in _GROUP_ORDER
        if buckets[t]
    ]


def render_digest(
    scored: list[ScoredOpportunity],
    *,
    run_label: str,
    sources_checked: int,
    candidates: int,
) -> RenderedEmail:
    count = len(scored)
    empty = count == 0
    heading = "No new opportunities" if empty else f"{count} new opportunit{'y' if count == 1 else 'ies'}"
    meta_line = f"{run_label} · checked {sources_checked} sources, {candidates} candidates"
    groups = _grouped(scored)

    html = _env.get_template("digest.html.j2").render(
        heading=heading, meta_line=meta_line, empty=empty, groups=groups
    )
    text = _render_text(heading, meta_line, empty, groups)
    subject = (
        f"[Opportunities] No new matches — {run_label}"
        if empty
        else f"[Opportunities] {count} new — {run_label}"
    )
    return RenderedEmail(subject=subject, html=html, text=text)


def _render_text(heading: str, meta_line: str, empty: bool, groups: list[dict]) -> str:
    lines = [heading, meta_line, ""]
    if empty:
        lines.append("No new opportunities matched your profile this run.")
        return "\n".join(lines)
    for group in groups:
        lines.append(f"== {group['label']} ({len(group['entries'])}) ==")
        for item in group["entries"]:
            lines.append(f"- {item['title']}")
            lines.append(f"  Opened: {item['date_opened']} · Deadline: {item['deadline']}")
            lines.append(f"  {item['reason']}")
            if item["link"]:
                lines.append(f"  {item['link']}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def send_email(
    settings: Settings,
    rendered: RenderedEmail,
    *,
    smtp_factory=smtplib.SMTP,
    host: str = SMTP_HOST,
    port: int = SMTP_PORT,
) -> None:
    """Send the rendered digest via Gmail SMTP (STARTTLS + app password)."""
    settings.require("gmail_address", "gmail_app_password", "recipient_email")
    msg = EmailMessage()
    msg["Subject"] = rendered.subject
    msg["From"] = settings.gmail_address
    msg["To"] = settings.recipient_email
    msg.set_content(rendered.text)
    msg.add_alternative(rendered.html, subtype="html")

    with smtp_factory(host, port) as server:
        server.starttls()
        server.login(settings.gmail_address, settings.gmail_app_password)
        server.send_message(msg)


def write_preview(rendered: RenderedEmail, path: Path | str) -> None:
    """Write the HTML to disk (for --dry-run) instead of sending."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(rendered.html)
