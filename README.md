# repo-scanner

An email bot that scans GitHub repositories for **jobs, internships, fellowships,
conferences, scholarships, hackathons, and women-in-tech programs**, matches them
against a personal profile using Claude, and emails a **twice-daily digest**. Every
opportunity shows its **title, date opened, deadline, and website link**, plus a
one-click **"Add deadline to Google Calendar"** button.

Tuned for a rising CS sophomore: prioritizes women-in-tech / DEI programs and
software engineering, and Summer **2027**-cycle internships, scholarships,
early-career fellowships, and hackathons.

## How it works

```
discover        GitHub Search API + curated seed repos
  → pre-filter  cheap keyword gate (no API cost)
  → extract     structural parse (markdown tables / JSON), Claude Haiku fallback for prose
  → dedup       against state/seen.json (so nothing is emailed twice)
  → score       Haiku pre-score gate → Claude Opus final match (score + eligibility + reason)
  → render      HTML digest grouped by type, with Add-to-Calendar links
  → send        Gmail SMTP
  → persist     commit the updated state/seen.json back to the repo
```

Scheduling is a GitHub Actions cron (twice daily). Matching uses
`claude-haiku-4-5` for cheap extraction/pre-scoring and `claude-opus-4-8` for the
final nuanced judgment. Estimated cost: a few dollars a month at most.

## Configuration

Two committed, non-secret files:

- **`config/profile.yaml`** — natural-language description of who the digest is for.
  Claude reasons over this, so write it in prose. Edit anytime to change what matches.
- **`config/sources.yaml`** — seed repos, search queries, the keyword pre-filter, and
  the score thresholds (`prescore_min`, `match_min`). Add repos to `seed_repos` and
  queries to `search_queries` to widen coverage.

## Local development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"          # app + dev tools (pytest, ruff)
cp .env.example .env             # then fill in your keys
```

`.env` (local only — in CI these are GitHub Actions secrets):

| Variable | What it is |
|---|---|
| `ANTHROPIC_API_KEY` | Claude API key (console.anthropic.com) |
| `GMAIL_ADDRESS` | Sender Gmail address |
| `GMAIL_APP_PASSWORD` | Google **App Password** (needs 2FA) — not your account password |
| `RECIPIENT_EMAIL` | Where the digest is sent |
| `GITHUB_TOKEN` | A GitHub PAT for the Search API (read-only/public is enough) |

### Running it

```bash
# Full pipeline, but DON'T send or update state — writes state/preview.html and
# prints the text digest. Best first check.
python -m gadget.main --dry-run

# Fully offline (no Claude): structural extraction only, everything unscored.
# Great for testing the plumbing without an API key.
python -m gadget.main --dry-run --no-claude

# Real run: send one email and update state/seen.json.
python -m gadget.main

# Handy flags
python -m gadget.main --limit 20     # cap candidates processed
```

Open `state/preview.html` in a browser to see exactly what the email will look like.

### Tests / lint

```bash
pytest          # full unit-test suite (no network, no API key required)
ruff check .    # lint
```

## Deploying (GitHub Actions)

The bot runs itself twice a day via `.github/workflows/scan.yml`.

1. **Land the code on your default branch** (`main`). The scheduled workflow only
   fires from the default branch.
2. **Add the four secrets** under *Settings → Secrets and variables → Actions*:
   `ANTHROPIC_API_KEY`, `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`, `RECIPIENT_EMAIL`.
   (`GITHUB_TOKEN` is provided automatically.)
3. **Test it manually first:** *Actions → Opportunity scan → Run workflow*, with
   **Dry run = true**. Confirm it completes and secrets resolve, then run it again
   with **Dry run = false** to get a real email.
4. It then runs on the cron schedule automatically.

Schedule: `13:00` and `23:00` UTC ≈ **8am and 6pm US Central** (approximate; GitHub
cron drifts, and the local time shifts with daylight saving). Adjust the `cron:`
lines in the workflow if you want different times.

### Getting a Gmail App Password

App Passwords require 2-Step Verification on the Google account. Enable 2FA, then go
to <https://myaccount.google.com/apppasswords>, create a password for "Mail", and use
that 16-character value as `GMAIL_APP_PASSWORD`.

## State & deduplication

`state/seen.json` records the stable ID of every opportunity that's been processed, so
you're never emailed the same posting twice — even if it's discovered via multiple
searches. The Actions workflow commits the updated file back to the repo after each run
(with `[skip ci]` so it doesn't re-trigger itself). Entries older than 120 days are
pruned automatically.

## Tuning

After a few digests, adjust in `config/sources.yaml`:

- Too much noise → raise `thresholds.match_min` (e.g. `0.75`) or tighten `search_queries`.
- Too few results → lower the thresholds or add `seed_repos` / broaden queries.
- Wrong categories surfacing → refine `config/profile.yaml` (its `eligibility_notes`
  and `weighting` drive Claude's judgment).
