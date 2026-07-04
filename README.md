# repo-scanner

An email bot that scans GitHub repositories for **jobs, fellowships, conferences,
scholarships, hackathons, and tech opportunities**, matches them against a personal
profile using Claude, and emails a **twice-daily digest**. Each opportunity shows its
title, date opened, deadline, and website link.

Built for a rising CS sophomore: prioritizes women-in-tech / DEI programs and software
engineering, plus sophomore-eligible internships (Summer 2027 cycle), scholarships,
early-career fellowships, and hackathons.

> 🚧 **Status: under construction.** Being built in milestones (M1–M10). This is the
> M1 scaffold — full setup instructions land in M10.

## How it works (pipeline)

```
discover (GitHub Search API + seed repos)
  → keyword pre-filter (free)
  → extract fields (structural parse, then Claude Haiku fallback)
  → dedup against state/seen.json
  → score (Haiku pre-score → Claude Opus final match)
  → render HTML digest (grouped by type)
  → send via Gmail SMTP
  → commit updated seen.json
```

Scheduling is GitHub Actions cron (twice daily). Matching uses `claude-haiku-4-5`
for cheap extraction/pre-scoring and `claude-opus-4-8` for the final nuanced match.

## Configuration

- **`config/profile.yaml`** — who the digest is for (natural-language; Claude reasons over it).
- **`config/sources.yaml`** — seed repos, search queries, keyword pre-filter, and thresholds.

## Local development (preview)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"        # or: pip install -r requirements-dev.txt
cp .env.example .env           # then fill in your keys
```

Secrets (local `.env`; in CI these are GitHub Actions secrets):
`ANTHROPIC_API_KEY`, `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`, `RECIPIENT_EMAIL`,
`GITHUB_TOKEN`. The Gmail value is a Google **App Password** (needs 2FA), not your
account password.

_(Run commands and the Actions setup are documented in later milestones.)_
