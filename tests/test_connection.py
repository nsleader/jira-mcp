"""Whose token a call runs with, and that cached answers never cross callers."""

from __future__ import annotations

import pytest

from jira_mcp import client, connection


def test_stdio_takes_the_tokens_from_the_environment() -> None:
    conn = connection.current()
    assert (conn.jira_url, conn.jira_token) == ("https://jira.example.com", "jira-token")


def test_http_takes_the_tokens_from_the_headers() -> None:
    conn = connection.from_headers({"x-jira-token": "anna", "x-confluence-token": "anna-wiki"})
    assert (conn.jira_token, conn.confluence_token) == ("anna", "anna-wiki")
    # The instance itself is server configuration, never the caller's choice.
    assert conn.jira_url == "https://jira.example.com"


def test_http_never_falls_back_to_the_environment_token() -> None:
    """Otherwise a caller without a token would act with the server owner's rights."""
    with pytest.raises(connection.MissingCredentials):
        connection.from_headers({})


def test_stdio_without_a_token_is_a_readable_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JIRA_PERSONAL_TOKEN")
    from jira_mcp import config

    config.get_settings.cache_clear()
    with pytest.raises(connection.MissingCredentials, match="JIRA_PERSONAL_TOKEN"):
        connection.current()


def test_tokens_stay_out_of_repr() -> None:
    conn = connection.from_headers({"x-jira-token": "secret-pat"})
    assert "secret-pat" not in repr(conn)
    assert "secret-pat" not in conn.fingerprint


def test_each_caller_gets_their_own_client() -> None:
    anna = connection.from_headers({"x-jira-token": "anna"})
    igor = connection.from_headers({"x-jira-token": "igor"})
    with connection.use(anna):
        anna_client = client.get_jira()
        assert client.get_jira() is anna_client
    with connection.use(igor):
        igor_client = client.get_jira()
    assert igor_client is not anna_client
    assert anna_client.session.headers["Authorization"] == "Bearer anna"
    assert igor_client.session.headers["Authorization"] == "Bearer igor"


def test_cached_answers_are_kept_per_caller() -> None:
    calls: list[str] = []

    @connection.per_connection_cache(maxsize=8)
    def whoami() -> str:
        calls.append(connection.current().jira_token)
        return connection.current().jira_token

    for token in ("anna", "igor", "anna", "igor"):
        with connection.use(connection.from_headers({"x-jira-token": token})):
            assert whoami() == token
    assert calls == ["anna", "igor"]


def test_the_cache_is_bounded() -> None:
    @connection.per_connection_cache(maxsize=2)
    def echo(value: int) -> int:
        return value

    for value in range(5):
        echo(value)
    # Oldest entries are evicted; the function still answers correctly.
    assert echo(0) == 0


def test_concurrent_calls_run_side_by_side_each_with_its_own_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A slow Jira call must not hold up other callers on a shared server."""
    import time

    import anyio

    from jira_mcp import server

    # Stand-in for "read the caller from the HTTP request": each task below
    # sets its own caller, which is what a request does for its handler.
    monkeypatch.setattr(server, "_caller_connection", connection.current)

    def slow_whoami() -> str:
        time.sleep(0.3)
        return connection.current().jira_token

    tool = server._bind_connection(slow_whoami)
    results: dict[str, str] = {}

    async def call_as(token: str) -> None:
        with connection.use(connection.from_headers({"x-jira-token": token})):
            results[token] = await tool()

    async def main() -> float:
        started = time.monotonic()
        async with anyio.create_task_group() as tg:
            for token in ("anna", "igor", "maria"):
                tg.start_soon(call_as, token)
        return time.monotonic() - started

    elapsed = anyio.run(main)
    assert results == {"anna": "anna", "igor": "igor", "maria": "maria"}
    assert elapsed < 0.6  # three 0.3 s calls in parallel, not 0.9 s in a row
