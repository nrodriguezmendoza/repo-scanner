import textwrap

import pytest

from gadget import settings as settings_mod
from gadget.models import Profile, SourcesConfig
from gadget.settings import Settings, load_profile, load_sources

SECRET_ENV_VARS = [
    "ANTHROPIC_API_KEY",
    "GMAIL_ADDRESS",
    "GMAIL_APP_PASSWORD",
    "RECIPIENT_EMAIL",
    "GITHUB_TOKEN",
]


@pytest.fixture
def clean_env(monkeypatch):
    """Remove all secret + CI env vars so each test starts from a known state."""
    for var in [*SECRET_ENV_VARS, "GITHUB_ACTIONS"]:
        monkeypatch.delenv(var, raising=False)
    # Neutralize dotenv so a developer's real .env can't leak into the test.
    monkeypatch.setattr(settings_mod, "load_dotenv_if_local", lambda: None)
    return monkeypatch


# --------------------------------------------------------------------------- #
# Settings.from_env / require
# --------------------------------------------------------------------------- #


def test_from_env_all_missing(clean_env):
    s = Settings.from_env()
    assert s.anthropic_api_key is None
    assert s.github_token is None


def test_from_env_reads_all_vars(clean_env):
    clean_env.setenv("ANTHROPIC_API_KEY", "sk-test")
    clean_env.setenv("GMAIL_ADDRESS", "me@gmail.com")
    clean_env.setenv("GMAIL_APP_PASSWORD", "app-pw")
    clean_env.setenv("RECIPIENT_EMAIL", "to@x.org")
    clean_env.setenv("GITHUB_TOKEN", "ghp_x")
    s = Settings.from_env()
    assert s.anthropic_api_key == "sk-test"
    assert s.gmail_address == "me@gmail.com"
    assert s.gmail_app_password == "app-pw"
    assert s.recipient_email == "to@x.org"
    assert s.github_token == "ghp_x"


def test_require_passes_when_present(clean_env):
    clean_env.setenv("ANTHROPIC_API_KEY", "sk-test")
    Settings.from_env().require("anthropic_api_key")  # should not raise


def test_require_raises_and_names_missing(clean_env):
    s = Settings.from_env()
    with pytest.raises(RuntimeError) as exc:
        s.require("anthropic_api_key", "github_token")
    msg = str(exc.value)
    assert "ANTHROPIC_API_KEY" in msg
    assert "GITHUB_TOKEN" in msg


def test_require_treats_empty_string_as_missing(clean_env):
    clean_env.setenv("GITHUB_TOKEN", "")  # set-but-empty must count as missing
    s = Settings.from_env()
    with pytest.raises(RuntimeError):
        s.require("github_token")


def test_require_no_args_is_noop(clean_env):
    Settings.from_env().require()  # no names -> nothing to check


# --------------------------------------------------------------------------- #
# CI detection / dotenv guard
# --------------------------------------------------------------------------- #


def test_load_dotenv_skipped_in_ci(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    called = {"hit": False}

    def _boom(*a, **k):  # pragma: no cover - must never run in CI
        called["hit"] = True

    monkeypatch.setattr("dotenv.load_dotenv", _boom, raising=False)
    settings_mod.load_dotenv_if_local()
    assert called["hit"] is False


def test_in_ci_only_true_for_exact_true(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
    assert settings_mod._in_ci() is False
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert settings_mod._in_ci() is True


# --------------------------------------------------------------------------- #
# Config loading (real files + temp overrides)
# --------------------------------------------------------------------------- #


def test_load_real_config_files():
    profile = load_profile()
    sources = load_sources()
    assert isinstance(profile, Profile)
    assert isinstance(sources, SourcesConfig)
    # The committed config must contain the seed repos.
    assert "sndsh404/summer-2027-internships" in sources.seed_repos
    assert profile.summary  # non-empty


def test_load_profile_from_temp_dir(tmp_path):
    (tmp_path / "profile.yaml").write_text(
        textwrap.dedent(
            """
            summary: Test user
            prioritize:
              - Hackathons
            """
        )
    )
    profile = load_profile(tmp_path)
    assert profile.summary == "Test user"
    assert profile.prioritize == ["Hackathons"]


def test_load_sources_from_temp_dir(tmp_path):
    (tmp_path / "sources.yaml").write_text(
        textwrap.dedent(
            """
            thresholds:
              prescore_min: 0.2
            seed_repos:
              - a/b
            """
        )
    )
    sources = load_sources(tmp_path)
    assert sources.thresholds.prescore_min == 0.2
    assert sources.thresholds.match_min == 0.7  # default preserved
    assert sources.seed_repos == ["a/b"]


def test_load_empty_yaml_file_yields_defaults(tmp_path):
    # An empty YAML file parses to None; loaders must fall back to defaults.
    (tmp_path / "sources.yaml").write_text("")
    (tmp_path / "profile.yaml").write_text("")
    assert load_sources(tmp_path).send_on_empty is True
    assert load_profile(tmp_path).summary == ""


def test_load_profile_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_profile(tmp_path)
