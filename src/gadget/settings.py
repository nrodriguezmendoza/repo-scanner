"""Environment secrets and config-file loading.

Secrets come from environment variables (a local ``.env`` in dev, GitHub Actions
secrets in CI). Config comes from ``config/*.yaml``. Secrets are optional at load
time so that ``--dry-run`` works without any keys; call :meth:`Settings.require`
right before you actually need one.
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from pydantic import BaseModel

from .models import Profile, SourcesConfig

# Repo root = two levels up from this file (src/gadget/settings.py -> repo root).
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_DIR = REPO_ROOT / "config"
DEFAULT_STATE_FILE = REPO_ROOT / "state" / "seen.json"


def _in_ci() -> bool:
    return os.environ.get("GITHUB_ACTIONS") == "true"


def load_dotenv_if_local() -> None:
    """Load ``.env`` into the environment, but only outside CI.

    In GitHub Actions, secrets are injected directly as env vars, so there is no
    ``.env`` file to read (and we don't want dotenv to shadow real secrets).
    """
    if _in_ci():
        return
    try:
        from dotenv import load_dotenv
    except ImportError:  # dev-only dependency missing; nothing to load
        return
    load_dotenv(REPO_ROOT / ".env")


class Settings(BaseModel):
    """Secrets read from the environment. Any of these may be ``None``."""

    anthropic_api_key: str | None = None
    gmail_address: str | None = None
    gmail_app_password: str | None = None
    recipient_email: str | None = None
    github_token: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv_if_local()
        return cls(
            anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY"),
            gmail_address=os.environ.get("GMAIL_ADDRESS"),
            gmail_app_password=os.environ.get("GMAIL_APP_PASSWORD"),
            recipient_email=os.environ.get("RECIPIENT_EMAIL"),
            github_token=os.environ.get("GITHUB_TOKEN"),
        )

    def require(self, *names: str) -> None:
        """Raise a clear error if any named secret is missing/empty."""
        missing = [n for n in names if not getattr(self, n)]
        if missing:
            env_names = ", ".join(n.upper() for n in missing)
            raise RuntimeError(
                f"Missing required environment variable(s): {env_names}. "
                "Set them in .env (local) or as GitHub Actions secrets (CI)."
            )


def load_profile(config_dir: Path | str = DEFAULT_CONFIG_DIR) -> Profile:
    path = Path(config_dir) / "profile.yaml"
    data = yaml.safe_load(path.read_text()) or {}
    return Profile.model_validate(data)


def load_sources(config_dir: Path | str = DEFAULT_CONFIG_DIR) -> SourcesConfig:
    path = Path(config_dir) / "sources.yaml"
    data = yaml.safe_load(path.read_text()) or {}
    return SourcesConfig.model_validate(data)
