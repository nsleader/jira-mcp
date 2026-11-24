"""Factories for the atlassian-python-api Jira and Confluence clients.

Clients are built lazily, for the current connection (see
:mod:`jira_mcp.connection`), and reused per connection: importing this module
never touches the network or requires credentials to be present.
"""

from __future__ import annotations

from atlassian import Confluence, Jira

from .connection import current, per_connection_cache

# One client per caller; an evicted one is simply rebuilt on the next call.
_MAX_CLIENTS = 256


@per_connection_cache(maxsize=_MAX_CLIENTS)
def get_jira() -> Jira:
    """Return the Jira client (Server/Data Center, PAT Bearer auth) of the caller."""
    conn = current()
    return Jira(
        url=conn.jira_url,
        token=conn.jira_token,
        cloud=False,
        verify_ssl=conn.jira_ssl_verify,
        timeout=conn.jira_timeout,
    )


@per_connection_cache(maxsize=_MAX_CLIENTS)
def get_confluence() -> Confluence:
    """Return the Confluence client (Server/Data Center, PAT Bearer auth) of the caller.

    Confluence is its own application, with its own base URL and (usually) its
    own token, so ``CONFLUENCE_URL`` is never guessed from ``JIRA_URL`` —
    that would point at Jira and produce confusing 404s.
    """
    conn = current()
    if not conn.confluence_url:
        raise RuntimeError(
            "Confluence is not configured: set CONFLUENCE_URL (e.g. "
            "https://confluence.example.com) in the MCP server's environment. "
            "Set CONFLUENCE_PERSONAL_TOKEN (stdio) or send X-Confluence-Token "
            "(HTTP) too, unless the Jira token also works there."
        )
    return Confluence(
        url=conn.confluence_url,
        token=conn.confluence_token,
        cloud=False,
        verify_ssl=conn.confluence_ssl_verify,
        timeout=conn.confluence_timeout,
    )
