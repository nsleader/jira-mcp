"""FastMCP server entry point for the Jira MCP server.

Two ways to run:

- ``stdio`` (default): one person's server, started by their MCP client, with
  their tokens in the environment.
- ``http``: one shared server for many people (streamable HTTP, stateless).
  Each request carries its caller's tokens in ``X-Jira-Token`` /
  ``X-Confluence-Token``; see :mod:`jira_mcp.connection`.
"""

from __future__ import annotations

import argparse
import functools
import hmac
from collections.abc import Callable
from typing import Any

import anyio.to_thread
from mcp.server.fastmcp import FastMCP
from mcp.server.lowlevel.server import request_ctx
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from . import connection
from .config import ServerSettings
from .tools import register_all

# Tools that change data in Jira. ``--read-only`` leaves them out entirely, so
# a model on a read-only server cannot even be offered them.
WRITE_TOOLS = frozenset(
    {
        "add_comment",
        "create_issue",
        "transition_issue",
        "assign_issue",
        "add_worklog",
        "delete_worklog",
    }
)

HEALTH_PATH = "/healthz"


def _caller_connection() -> connection.Connection:
    """The caller's connection: from the HTTP request's headers, else the environment.

    Over HTTP the request is always there, so a missing token header is an
    error rather than a silent fall back to an environment token.
    """
    try:
        request = request_ctx.get().request
    except LookupError:
        request = None
    if isinstance(request, Request):
        return connection.from_headers(request.headers)
    return connection.from_env()


def _bind_connection(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap a (blocking) tool so it runs in a worker thread with the caller's connection.

    FastMCP calls a sync tool right on the event loop, which on a shared HTTP
    server would stall every other caller for the length of one Jira request.
    ``functools.wraps`` keeps the original signature and docstring, which is
    what FastMCP builds the tool's schema and description from.
    """

    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        conn = _caller_connection()

        def call() -> Any:
            with connection.use(conn):
                return fn(*args, **kwargs)

        return await anyio.to_thread.run_sync(call)

    return wrapper


class JiraMCP(FastMCP):
    """FastMCP whose tools run per caller, and that can drop the write tools."""

    def __init__(self, *args: Any, read_only: bool = False, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.read_only = read_only

    def tool(self, *args: Any, **kwargs: Any) -> Callable[[Callable[..., Any]], Any]:
        register = super().tool(*args, **kwargs)
        name = kwargs.get("name") or (args[0] if args and isinstance(args[0], str) else None)

        def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            if self.read_only and (name or fn.__name__) in WRITE_TOOLS:
                return fn
            register(_bind_connection(fn))
            return fn

        return decorator


class _RequireApiKey:
    """ASGI middleware: HTTP requests must carry ``Authorization: Bearer <api_key>``.

    The health check stays open so an orchestrator can probe the container.
    """

    def __init__(self, app: ASGIApp, api_key: str) -> None:
        self.app = app
        self.expected = f"Bearer {api_key}".encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope.get("path") != HEALTH_PATH:
            sent = dict(scope.get("headers") or []).get(b"authorization", b"")
            if not hmac.compare_digest(sent, self.expected):
                response = JSONResponse({"error": "invalid or missing API key"}, status_code=401)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_server(settings: ServerSettings | None = None) -> JiraMCP:
    """Build the server with every tool registered."""
    settings = settings or ServerSettings()
    mcp = JiraMCP(
        "jira-mcp",
        read_only=settings.read_only,
        host=settings.host,
        port=settings.port,
        # Every request stands alone: no session affinity, any replica can serve it.
        stateless_http=True,
        json_response=True,
    )
    register_all(mcp)

    @mcp.custom_route(HEALTH_PATH, methods=["GET"])
    async def health(_: Request) -> PlainTextResponse:
        return PlainTextResponse("ok")

    return mcp


def http_app(settings: ServerSettings | None = None) -> ASGIApp:
    """The ASGI app of the shared HTTP server (``/mcp`` and ``/healthz``)."""
    settings = settings or ServerSettings()
    app: ASGIApp = create_server(settings).streamable_http_app()
    if settings.api_key:
        app = _RequireApiKey(app, settings.api_key)
    return app


def _parse_args(argv: list[str] | None) -> ServerSettings:
    """Environment (``JIRA_MCP_*``) first, then command-line flags on top."""
    defaults = ServerSettings()
    parser = argparse.ArgumentParser(prog="jira-mcp", description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--transport", choices=["stdio", "http"], default=defaults.transport)
    parser.add_argument("--host", default=defaults.host)
    parser.add_argument("--port", type=int, default=defaults.port)
    parser.add_argument(
        "--read-only",
        action=argparse.BooleanOptionalAction,
        default=defaults.read_only,
        help="leave out the tools that write to Jira",
    )
    args = parser.parse_args(argv)
    return defaults.model_copy(
        update={
            "transport": args.transport,
            "host": args.host,
            "port": args.port,
            "read_only": args.read_only,
        }
    )


def main(argv: list[str] | None = None) -> None:
    """Run the server over stdio (default) or HTTP."""
    settings = _parse_args(argv)
    if settings.transport == "stdio":
        create_server(settings).run()
        return

    import uvicorn

    uvicorn.run(http_app(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
