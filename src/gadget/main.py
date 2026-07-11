"""Orchestrator + CLI: run the full discover → digest pipeline.

Flags:
  --dry-run     Run everything but don't send email or update state; write a
                preview HTML and print the text digest.
  --once        Run once and (unless --dry-run) send + persist state. Default.
  --limit N     Cap the number of candidates processed (useful for testing).
  --no-claude   Skip all Claude calls: structural extraction only, no scoring
                (every new opportunity is included, unscored). Never persists
                state. Lets you exercise the pipeline offline without an API key.

The testable core is ``run_pipeline`` (all dependencies injected); ``main`` just
wires real dependencies and parses args.
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from .claude_client import ClaudeClient
from .dedupe import filter_new, load_seen, mark_seen, prune, save_seen
from .discover import discover
from .emailer import RenderedEmail, render_digest, send_email, write_preview
from .extract import extract
from .github_client import GitHubClient
from .models import Profile, ScoredOpportunity, SourcesConfig
from .prefilter import prefilter
from .scorer import score_opportunities
from .settings import DEFAULT_STATE_FILE, REPO_ROOT, Settings, load_profile, load_sources

log = logging.getLogger("gadget")
PREVIEW_PATH = REPO_ROOT / "state" / "preview.html"


@dataclass
class RunResult:
    candidates: int
    matched: int
    sent: bool
    state_written: bool
    preview_path: str | None = None


def run_label(now: datetime) -> str:
    return f"{now.date().isoformat()} {'AM' if now.hour < 12 else 'PM'}"


def run_pipeline(
    *,
    settings: Settings,
    profile: Profile,
    sources: SourcesConfig,
    gh: GitHubClient,
    claude: ClaudeClient | None,
    now: datetime,
    state_file: Path | str = DEFAULT_STATE_FILE,
    dry_run: bool = False,
    preview_path: Path | str = PREVIEW_PATH,
    send: Callable[[Settings, RenderedEmail], None] = send_email,
) -> RunResult:
    # 1-2. discover + cheap keyword gate
    candidates = discover(gh, sources)
    candidates = prefilter(candidates, sources.keyword_prefilter)

    # 3. extract (structural always; Haiku fallback only when Claude is available)
    haiku = claude.extract_opportunities if claude is not None else None
    opportunities = []
    for cand in candidates:
        try:
            opportunities.extend(extract(cand, haiku_extractor=haiku))
        except Exception:  # noqa: BLE001 - one bad candidate must not kill the run
            log.exception("extraction crashed for %s (skipping)", cand.source_repo)

    # 4. dedup against persisted state
    seen = load_seen(state_file)
    new_opps = filter_new(opportunities, seen)

    # 5. score (or, with --no-claude, pass everything through unscored)
    if claude is None:
        scored = [
            ScoredOpportunity(
                opportunity=o, score=1.0, eligible=True, reason="(unscored — --no-claude)"
            )
            for o in new_opps
        ]
        processed = new_opps
    else:
        outcome = score_opportunities(
            new_opps,
            profile,
            claude,
            sources.thresholds,
            max_matches=sources.limits.max_scored_per_run,
        )
        scored = outcome.matched
        processed = outcome.processed  # only judged opps get marked seen

    # 6. render
    sources_checked = len(sources.seed_repos) + len(sources.search_queries)
    rendered = render_digest(
        scored,
        run_label=run_label(now),
        sources_checked=sources_checked,
        candidates=len(candidates),
    )

    # 7-8. deliver + persist
    if dry_run:
        write_preview(rendered, preview_path)
        print(rendered.text)
        log.info("dry-run: wrote preview to %s (no email, no state write)", preview_path)
        return RunResult(
            candidates=len(candidates),
            matched=len(scored),
            sent=False,
            state_written=False,
            preview_path=str(preview_path),
        )

    sent = False
    if scored or sources.send_on_empty:
        send(settings, rendered)
        sent = True

    # Persist only on a real, Claude-backed run: mark every *processed* opportunity
    # as seen (so it is neither re-emailed nor re-scored). Deferred opportunities
    # (beyond the per-run cap) are intentionally left unseen for the next run.
    state_written = False
    if claude is not None:
        mark_seen(seen, processed, today=now.date())
        seen = prune(seen, today=now.date())
        save_seen(state_file, seen)
        state_written = True

    return RunResult(
        candidates=len(candidates), matched=len(scored), sent=sent, state_written=state_written
    )


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="gadget", description="Scan GitHub and email an opportunity digest.")
    p.add_argument("--dry-run", action="store_true", help="Don't send or persist; write a preview.")
    p.add_argument("--once", action="store_true", help="Run once (default behavior).")
    p.add_argument("--limit", type=int, default=None, help="Cap candidates processed.")
    p.add_argument("--no-claude", action="store_true", help="Skip Claude (structural extraction only).")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = _parse_args(argv)

    settings = Settings.from_env()
    profile = load_profile()
    sources = load_sources()
    if args.limit is not None:
        sources.limits.max_candidates = args.limit

    gh = GitHubClient(token=settings.github_token)
    if args.no_claude:
        claude = None
    else:
        settings.require("anthropic_api_key")
        claude = ClaudeClient(api_key=settings.anthropic_api_key)

    try:
        result = run_pipeline(
            settings=settings,
            profile=profile,
            sources=sources,
            gh=gh,
            claude=claude,
            now=datetime.now(),
            dry_run=args.dry_run,
        )
    finally:
        gh.close()

    log.info(
        "done: %d candidates, %d matched, sent=%s, state_written=%s",
        result.candidates,
        result.matched,
        result.sent,
        result.state_written,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
