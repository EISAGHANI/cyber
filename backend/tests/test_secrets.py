"""Keys stored in a cloud secret store can pick up a trailing newline (e.g. when piped
from PowerShell). The backend must strip it, or every OpenAI call fails to authenticate."""

import os

from server import clean_secret_env_vars


def test_clean_secret_env_vars_strips_whitespace(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-123\r\n")
    monkeypatch.setenv("SEMGREP_APP_TOKEN", "  tok \n")
    clean_secret_env_vars()
    assert os.environ["OPENAI_API_KEY"] == "sk-test-123"
    assert os.environ["SEMGREP_APP_TOKEN"] == "tok"


def test_clean_secret_env_vars_ignores_missing(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("SEMGREP_APP_TOKEN", raising=False)
    clean_secret_env_vars()
    assert "OPENAI_API_KEY" not in os.environ
