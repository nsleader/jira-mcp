"""Whose credentials a tool call runs with.

Over stdio the server belongs to one person: their Personal Access Tokens come
from the environment, exactly as before. Over HTTP one server answers many
people, so every request carries the caller's own tokens in headers
(``X-Jira-Token`` and, optionally, ``X-Confluence-Token``) and the call runs
with those — never with a token from the environment. Falling back to an
environment token there would quietly hand one person's Jira rights to
everybody else, so a request without ``X-Jira-Token`` is an error.

The instance URLs always come from the environment, also over HTTP: taking
them from a header would let any caller point the server at an arbitrary host.

The active :class:`Connection` lives in a context variable, set around each
tool call (see ``server._bind_connection``). Everything that caches data fetched
from Jira caches it *per connection* via :func:`per_connection_cache`, so one
user never reads another's cached answers.
"""

from __future__ import annotations

import functools
import hashlib
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, ParamSpec, TypeVar

from .config import get_confluence_settings, get_settings

JIRA_TOKEN_HEADER = "x-jira-token"
CONFLUENCE_TOKEN_HEADER = "x-confluence-token"


class MissingCredentials(RuntimeError):
    """The call has no Jira token to act with."""


@dataclass(frozen=True)
class Connection:
    """Everything needed to build Jira and Confluence clients for one caller."""

    jira_url: str
    jira_token: str = field(repr=False)
    jira_ssl_verify: bool
    jira_timeout: int
    confluence_url: str | None
    confluence_token: str | None = field(repr=False)
    confluence_ssl_verify: bool
    confluence_timeout: int

    @functools.cached_property
    def fingerprint(self) -> str:
        """Stable cache key; a digest, so raw tokens never sit in cache keys."""
        raw = "\0".join(
            [
                self.jira_url,
                self.jira_token,
                self.confluence_url or "",
                self.confluence_token or "",
            ]
        )
        return hashlib.sha256(raw.encode()).hexdigest()


def _build(jira_token: str | None, confluence_token: str | None) -> Connection:
    """Combine per-caller tokens with the instance settings from the environment."""
    if not jira_token:
        raise MissingCredentials(
            "No Jira Personal Access Token: set JIRA_PERSONAL_TOKEN (stdio) or "
            "send the X-Jira-Token header (HTTP)."
        )
    jira = get_settings()
    confluence = get_confluence_settings()
    return Connection(
        jira_url=jira.url,
        jira_token=jira_token,
        jira_ssl_verify=jira.ssl_verify,
        jira_timeout=jira.timeout,
        confluence_url=confluence.url,
        # Same fallback as before: a shared-SSO install uses one token for both.
        confluence_token=confluence_token or jira_token,
        confluence_ssl_verify=(
            confluence.ssl_verify if confluence.ssl_verify is not None else jira.ssl_verify
        ),
        confluence_timeout=(confluence.timeout if confluence.timeout is not None else jira.timeout),
    )


def from_env() -> Connection:
    """The single-user connection of a stdio server."""
    return _build(get_settings().personal_token, get_confluence_settings().personal_token)


def from_headers(headers: Mapping[str, str]) -> Connection:
    """The caller's connection, from the tokens on an HTTP request.

    ``headers`` must be case-insensitive (Starlette's ``Headers`` is).
    """
    return _build(headers.get(JIRA_TOKEN_HEADER), headers.get(CONFLUENCE_TOKEN_HEADER))


_current: ContextVar[Connection | None] = ContextVar("jira_mcp_connection", default=None)


def current() -> Connection:
    """The connection of the running call; the environment's outside of one."""
    return _current.get() or from_env()


@contextmanager
def use(connection: Connection) -> Iterator[Connection]:
    """Run the block with ``connection`` as the current one."""
    token = _current.set(connection)
    try:
        yield connection
    finally:
        _current.reset(token)


P = ParamSpec("P")
R = TypeVar("R")


def per_connection_cache(maxsize: int) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Like ``functools.lru_cache``, but keyed by the current connection too.

    Thread-safe: tool calls run in worker threads. A miss is computed outside
    the lock, so two racing callers may both fetch; the second result wins.
    Exposes ``cache_clear()`` like ``lru_cache`` does.
    """

    def decorator(fn: Callable[P, R]) -> Callable[P, R]:
        entries: OrderedDict[tuple[Any, ...], R] = OrderedDict()
        lock = threading.Lock()

        @functools.wraps(fn)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            key = (current().fingerprint, args, tuple(sorted(kwargs.items())))
            with lock:
                if key in entries:
                    entries.move_to_end(key)
                    return entries[key]
            value = fn(*args, **kwargs)
            with lock:
                entries[key] = value
                entries.move_to_end(key)
                while len(entries) > maxsize:
                    entries.popitem(last=False)
            return value

        def cache_clear() -> None:
            with lock:
                entries.clear()

        wrapper.cache_clear = cache_clear  # type: ignore[attr-defined]
        return wrapper

    return decorator
