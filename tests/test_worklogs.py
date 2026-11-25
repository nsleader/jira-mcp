"""The multi-project hours report (Tempo faked, offline)."""

from __future__ import annotations

from typing import Any

import pytest

from jira_mcp import identity, server
from jira_mcp.tools import worklogs


def _worklog(worker: str, issue: str, day: str, hours: float, **extra: Any) -> dict[str, Any]:
    return {
        "worker": worker,
        "started": f"{day} 10:00:00.000",
        "timeSpentSeconds": int(hours * 3600),
        "issue": {"key": issue, "projectKey": issue.split("-")[0], "summary": issue},
        **extra,
    }


class _FakeJira:
    def __init__(self, logs: list[dict[str, Any]]) -> None:
        self.logs = logs
        self.searches: list[dict[str, Any]] = []

    def tempo_4_timesheets_find_worklogs(self, **params: Any) -> list[dict[str, Any]]:
        self.searches.append(params)
        return self.logs

    def user(self, **params: str) -> dict[str, Any]:
        names = {"JIRAUSER1": ("anna", "Анна Петрова")}
        key = params.get("key") or params.get("username")
        if key not in names:
            raise RuntimeError("404")
        login, display = names[key]
        return {"key": key, "name": login, "displayName": display}


@pytest.fixture
def jira(monkeypatch: pytest.MonkeyPatch) -> _FakeJira:
    fake = _FakeJira(
        [
            _worklog("JIRAUSER1", "PLAT-1", "2026-11-18", 6),
            _worklog("JIRAUSER1", "BILL-7", "2026-11-19", 2),
            _worklog(
                "JIRAUSER2",
                "PLAT-2",
                "2026-11-18",
                8,
                author={"displayName": "Игорь Смирнов"},
            ),
        ]
    )
    monkeypatch.setattr(worklogs, "get_jira", lambda: fake)
    monkeypatch.setattr(identity, "get_jira", lambda: fake)
    return fake


def _tool(name: str) -> Any:
    """The tool's own (unwrapped, synchronous) function."""
    return server.create_server()._tool_manager.get_tool(name).fn.__wrapped__


def test_all_projects_go_in_one_tempo_search(jira: _FakeJira) -> None:
    report = _tool("get_projects_worklog")(
        [" plat", "BILL", "PLAT", "INFRA"], "2026-11-18", "2026-11-24"
    )

    assert len(jira.searches) == 1
    assert jira.searches[0]["projectKey"] == ["PLAT", "BILL", "INFRA"]
    assert "worker" not in jira.searches[0]  # nobody has to be named up front
    assert report["projects"] == ["PLAT", "BILL", "INFRA"]
    assert report["total_hours"] == 16
    assert report["worker_count"] == 2


def test_every_requested_project_is_reported_even_at_zero(jira: _FakeJira) -> None:
    report = _tool("get_projects_worklog")(["PLAT", "BILL", "INFRA"], "2026-11-18", "2026-11-24")
    assert {k: v["hours"] for k, v in report["by_project"].items()} == {
        "PLAT": 14,
        "BILL": 2,
        "INFRA": 0,
    }


def test_workers_get_readable_names(jira: _FakeJira) -> None:
    report = _tool("get_projects_worklog")(
        ["PLAT", "BILL"], "2026-11-18", "2026-11-24", breakdown="project"
    )
    users = report["by_user"]
    # Tempo's own name where it gave one, Jira's for a bare JIRAUSER key.
    assert users["JIRAUSER2"]["display"] == "Игорь Смирнов"
    assert users["JIRAUSER1"]["display"] == "Анна Петрова"
    assert {k: v["hours"] for k, v in users["JIRAUSER1"]["by_project"].items()} == {
        "PLAT": 6,
        "BILL": 2,
    }


def test_an_empty_project_list_is_refused(jira: _FakeJira) -> None:
    with pytest.raises(ValueError, match="at least one"):
        _tool("get_projects_worklog")([" "], "2026-11-18", "2026-11-24")


def test_single_project_tools_still_filter_by_one_project(jira: _FakeJira) -> None:
    _tool("get_users_worklog")(["JIRAUSER1"], "2026-11-18", "2026-11-24", project="PLAT")
    assert jira.searches[-1]["projectKey"] == ["PLAT"]


def test_person_and_team_hours_narrow_to_several_projects(
    jira: _FakeJira, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tool("get_users_worklog")(["JIRAUSER1"], "2026-11-18", "2026-11-24", projects=["plat", "BILL"])
    assert jira.searches[-1]["projectKey"] == ["PLAT", "BILL"]

    _tool("get_user_worklog")(
        "JIRAUSER1", "2026-11-18", "2026-11-24", project="INFRA", projects=["PLAT"]
    )
    assert jira.searches[-1]["projectKey"] == ["INFRA", "PLAT"]

    monkeypatch.setattr(worklogs, "_fetch_team_members", lambda team_id: {})
    report = _tool("get_team_worklog")(79, "2026-11-18", "2026-11-24", projects=["PLAT"])
    assert jira.searches[-1]["projectKey"] == ["PLAT"]
    assert jira.searches[-1]["teamId"] == [79]
    assert report["projects"] == ["PLAT"]


def test_without_projects_nothing_is_narrowed(jira: _FakeJira) -> None:
    _tool("get_users_worklog")(["JIRAUSER1"], "2026-11-18", "2026-11-24")
    assert "projectKey" not in jira.searches[-1]


def test_plans_keep_only_allocations_in_the_projects() -> None:
    from jira_mcp.tools.tempo import _in_projects

    allocations = [
        {"id": 1, "planItem": {"type": "PROJECT", "key": "PLAT"}},
        {"id": 2, "planItem": {"type": "ISSUE", "key": "BILL-7", "projectKey": "BILL"}},
        {"id": 3, "planItem": {"type": "ISSUE", "key": "WEB-1"}},
    ]
    assert [a["id"] for a in _in_projects(allocations, ["plat", "BILL"])] == [1, 2]
    assert _in_projects(allocations, None) == allocations
