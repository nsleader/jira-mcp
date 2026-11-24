"""Shared fixtures: every test runs against a fake, offline instance."""

from __future__ import annotations

import pytest

from jira_mcp import client, config, identity
from jira_mcp.tools import issues


def clear_caches() -> None:
    for cached in (
        config.get_settings,
        config.get_confluence_settings,
        client.get_jira,
        client.get_confluence,
        identity.resolve,
        issues._all_fields,
        issues._issue_types,
    ):
        cached.cache_clear()


@pytest.fixture(autouse=True)
def _base_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stdio-style environment; tests that need another one override it."""
    monkeypatch.setenv("JIRA_URL", "https://jira.example.com")
    monkeypatch.setenv("JIRA_PERSONAL_TOKEN", "jira-token")
    for name in (
        "CONFLUENCE_URL",
        "CONFLUENCE_PERSONAL_TOKEN",
        "JIRA_MCP_TRANSPORT",
        "JIRA_MCP_API_KEY",
        "JIRA_MCP_READ_ONLY",
    ):
        monkeypatch.delenv(name, raising=False)
    clear_caches()
