"""Runtime configuration loaded from environment / .env."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Settings for connecting to a Jira Server / Data Center instance.

    Values are read from environment variables (prefix ``JIRA_``), which the MCP
    client passes in the server's connection config (the ``env`` block).
    ``url`` is required. ``personal_token`` is required over stdio only: an HTTP
    server takes each caller's token from the request instead (see
    :mod:`jira_mcp.connection`).
    """

    model_config = SettingsConfigDict(
        env_prefix="JIRA_",
        extra="ignore",
    )

    url: str
    personal_token: str | None = None
    ssl_verify: bool = True
    timeout: int = 75


class ConfluenceSettings(BaseSettings):
    """Settings for connecting to a Confluence Server / Data Center instance.

    Read from environment variables with the ``CONFLUENCE_`` prefix. Everything
    is optional here: Confluence is a separate application from Jira (its own
    host and its own Personal Access Token), but many installs share a hostname
    or a reverse proxy, so unset values fall back to the ``JIRA_`` ones in
    :func:`resolved_confluence_settings`. Nothing is required at import time —
    a server configured for Jira only must still start.
    """

    model_config = SettingsConfigDict(
        env_prefix="CONFLUENCE_",
        extra="ignore",
    )

    url: str | None = None
    personal_token: str | None = None
    ssl_verify: bool | None = None
    timeout: int | None = None


class ServerSettings(BaseSettings):
    """How the server itself runs (prefix ``JIRA_MCP_``); CLI flags override these.

    ``transport`` is ``stdio`` (one user, tokens from the environment) or
    ``http`` (many users, tokens from each request's headers). ``api_key``, if
    set, is the shared secret an HTTP caller must send as
    ``Authorization: Bearer <key>``. ``read_only`` leaves every tool that writes
    to Jira unregistered.
    """

    model_config = SettingsConfigDict(
        env_prefix="JIRA_MCP_",
        extra="ignore",
    )

    transport: Literal["stdio", "http"] = "stdio"
    host: str = "127.0.0.1"
    port: int = 8000
    api_key: str | None = None
    read_only: bool = False


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings, validating required env vars on first access."""
    return Settings()  # type: ignore[call-arg]


@lru_cache(maxsize=1)
def get_confluence_settings() -> ConfluenceSettings:
    """Return cached raw Confluence settings (no Jira fallbacks applied)."""
    return ConfluenceSettings()
