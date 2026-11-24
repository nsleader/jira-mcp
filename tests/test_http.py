"""The shared HTTP server, end to end over the MCP protocol (Jira itself faked)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from starlette.testclient import TestClient

from jira_mcp import connection, server
from jira_mcp.config import ServerSettings
from jira_mcp.tools import projects

_HEADERS = {"Accept": "application/json, text/event-stream"}


class _FakeJira:
    """Answers ``get_project`` with the token the call was made with."""

    def get_project(self, key: str, expand: str | None = None) -> dict[str, Any]:
        return {"key": key, "token": connection.current().jira_token}


@pytest.fixture(autouse=True)
def _fake_jira(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(projects, "get_jira", _FakeJira)


@contextmanager
def _client(**settings: Any) -> Iterator[TestClient]:
    # Bound to all interfaces, as in a container: the localhost-only Host check
    # FastMCP adds for 127.0.0.1 would turn away the test client's "testserver".
    app = server.http_app(ServerSettings(transport="http", host="0.0.0.0", **settings))
    with TestClient(app) as http:
        yield http


@pytest.fixture
def http() -> Iterator[TestClient]:
    with _client() as client:
        yield client


def _rpc(http: TestClient, method: str, params: dict[str, Any], **headers: str) -> Any:
    response = http.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers={**_HEADERS, **headers},
    )
    response.raise_for_status()
    return response.json()


def _call(http: TestClient, tool: str, args: dict[str, Any], **headers: str) -> dict[str, Any]:
    return _rpc(http, "tools/call", {"name": tool, "arguments": args}, **headers)["result"]


def _tool_names(http: TestClient) -> set[str]:
    return {t["name"] for t in _rpc(http, "tools/list", {})["result"]["tools"]}


def test_each_request_acts_with_its_own_token(http: TestClient) -> None:
    for token in ("anna", "igor"):
        result = _call(http, "get_project", {"project_key": "PLAT"}, **{"X-Jira-Token": token})
        assert result["isError"] is False
        assert json.loads(result["content"][0]["text"])["token"] == token


def test_a_request_without_a_token_does_not_borrow_the_environment_one(
    http: TestClient,
) -> None:
    result = _call(http, "get_project", {"project_key": "PLAT"})
    assert result["isError"] is True
    assert "X-Jira-Token" in result["content"][0]["text"]


def test_tools_keep_their_schema_and_description(http: TestClient) -> None:
    tools = {t["name"]: t for t in _rpc(http, "tools/list", {})["result"]["tools"]}
    get_project = tools["get_project"]
    assert "project_key" in get_project["inputSchema"]["properties"]
    assert get_project["description"]


def test_read_only_leaves_out_every_write_tool() -> None:
    with _client() as http:
        writable = _tool_names(http)
    with _client(read_only=True) as http:
        read_only = _tool_names(http)
    assert server.WRITE_TOOLS <= writable
    assert read_only == writable - server.WRITE_TOOLS


def test_api_key_is_required_when_configured() -> None:
    payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    wrong = {**_HEADERS, "Authorization": "Bearer nope"}
    right = {**_HEADERS, "Authorization": "Bearer s3cret"}
    with _client(api_key="s3cret") as http:
        assert http.post("/mcp", json=payload, headers=_HEADERS).status_code == 401
        assert http.post("/mcp", json=payload, headers=wrong).status_code == 401
        assert http.post("/mcp", json=payload, headers=right).status_code == 200
        assert http.get("/healthz").text == "ok"
