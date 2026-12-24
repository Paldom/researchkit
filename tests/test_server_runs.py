"""The server's runs over HTTP: pause, stop, resume, restart, double clicks."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

import researchkit.server.app as app_module
from researchkit.project import Project, ProjectConfig, create_project
from researchkit.safe_io import check_cancelled, safe_point
from researchkit.server.app import create_app
from researchkit.service import SocialResearchService


@pytest.fixture(autouse=True)
def projects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "projects"
    monkeypatch.setattr(app_module, "PROJECTS_DIR", folder)
    return folder


class Service:
    """Two steps with a safe point between them; a test decides how long each
    takes and what happens in it."""

    config_manager = SocialResearchService().config_manager

    def __init__(self, projects: Path) -> None:
        self.projects = projects
        self.steps: list[str] = []
        self.go = threading.Event()
        self.fail: str | None = None

    def create_and_run_project(self, **kw: Any) -> tuple[Project, Any]:
        project = create_project(ProjectConfig(topic=kw["topic"]), self.projects)
        kw["on_project"](project)
        return project, self.run_project(project, progress=kw["progress"])

    def run_project(self, project: Project, *, progress: Any, **kw: Any) -> None:
        if not (project.path / "searched").exists():
            self.steps.append("search")
            progress({"stage": "providers_start", "message": "2", "total": 2})
            error = "Individual quota reached. Resets in 2h0m0s."
            progress(
                {
                    "stage": "provider_done",
                    "message": "grok: failed",
                    "provider": "grok",
                    "ok": False,
                    "error": error,
                    "done": 1,
                    "total": 2,
                }
            )
            while not self.go.wait(0.02):
                check_cancelled()
            (project.path / "searched").touch()
        safe_point()
        self.steps.append("write")
        progress({"stage": "report_body", "message": "Writing"})
        if self.fail:
            raise RuntimeError(self.fail)
        project.save_results({"topic": "t"}, "# R")


def _client(service: Service) -> TestClient:
    return TestClient(create_app(service))  # type: ignore[arg-type]


def _start(client: TestClient, **body: Any) -> str:
    answer = client.post("/api/research", json={"topic": "ai agents", **body})
    assert answer.status_code == 202, answer.text
    return str(answer.json()["run_id"])


def _until(
    client: TestClient, run_id: str, ready: Callable[[dict[str, Any]], bool]
) -> dict[str, Any]:
    for _ in range(250):
        run = client.get(f"/api/research/{run_id}").json()
        if ready(run):
            return dict(run)
        time.sleep(0.02)
    raise AssertionError(f"never got there: {run}")


def _status(client: TestClient, run_id: str, status: str) -> dict[str, Any]:
    return _until(client, run_id, lambda run: run["status"] == status)


def test_pause_holds_after_the_step_and_resume_goes_on(projects: Path) -> None:
    service = Service(projects)
    client = _client(service)
    run_id = _start(client)
    run = _until(client, run_id, lambda r: bool(r["parts"].get("", {}).get("done")))
    part = run["parts"][""]
    assert (part["done"], part["total"], run["step"]) == (1, 2, "search")
    failed = part["failed_sources"]["grok"]
    assert failed["kind"] == "quota" and failed["retry_at"] > time.time() + 7000

    assert client.post(f"/api/research/{run_id}/pause").json()["status"] == "pausing"
    # Pressed twice, or in two tabs: the same answer.
    assert client.post(f"/api/research/{run_id}/pause").status_code == 200
    assert client.post(f"/api/research/{run_id}/resume").status_code == 409
    service.go.set()
    assert _status(client, run_id, "paused")["resumable"]
    assert service.steps == ["search"]

    assert client.post(f"/api/research/{run_id}/resume").json()["status"] == "running"
    done = _status(client, run_id, "done")
    assert service.steps == ["search", "write"] and done["attempt"] == 2
    assert client.post(f"/api/research/{run_id}/pause").status_code == 409


def test_stop_cuts_the_step_and_resume_repeats_only_that(projects: Path) -> None:
    service = Service(projects)
    client = _client(service)
    run_id = _start(client)
    _until(client, run_id, lambda r: bool(service.steps))
    client.post(f"/api/research/{run_id}/pause")
    assert client.post(f"/api/research/{run_id}/stop").status_code == 200
    stopped = _status(client, run_id, "stopped")
    assert stopped["error"] is None and stopped["project"]
    assert client.post(f"/api/research/{run_id}/stop").json()["status"] == "stopped"
    service.go.set()
    client.post(f"/api/research/{run_id}/resume")
    _status(client, run_id, "done")
    assert service.steps == ["search", "search", "write"]
    # The whole history, both attempts, for a tab opened only now.
    with client.stream("GET", f"/api/research/{run_id}/events") as stream:
        body = "".join(stream.iter_text())
    assert body.count('"providers_start"') == 2 and '"resumed"' in body


def test_a_failure_says_what_kind_it_is(projects: Path) -> None:
    service = Service(projects)
    service.go.set()
    service.fail = "Not logged in. Please run /login"
    client = _client(service)
    run_id = _start(client)
    failed = _status(client, run_id, "failed")
    assert failed["error"]["kind"] == "auth" and failed["resumable"]
    service.fail = None
    client.post(f"/api/research/{run_id}/resume")
    assert _status(client, run_id, "done")["error"] is None
    assert service.steps == ["search", "write", "write"]


def test_a_restarted_server_finds_its_runs_and_goes_on(projects: Path) -> None:
    service = Service(projects)
    with _client(service) as client:
        run_id = _start(client)
        _until(client, run_id, lambda r: bool(service.steps))
    # Leaving the block is the server's shutdown.
    service.go.set()
    with _client(service) as client:
        [run] = client.get("/api/research").json()
        assert run["id"] == run_id and run["status"] == "interrupted"
        client.post(f"/api/research/{run_id}/resume")
        _status(client, run_id, "done")
    assert service.steps == ["search", "search", "write"]


def test_a_killed_server_leaves_an_interrupted_run(projects: Path) -> None:
    from researchkit.server.runs import Run, RunManager

    def manager() -> RunManager:
        return RunManager(projects / ".runs", lambda run, emit: None, max_active=3)

    first = manager()
    record = Run(id="r1", topic="t", params={}, project="p")
    first._save(record)
    (projects / ".runs" / "r1.events.jsonl").write_text('{"stage": "a"}\n{"stage": "b')
    # While that server lives, a second one does not touch its runs.
    assert manager().get("r1").status == "running"
    first._lock.close()  # type: ignore[union-attr]
    second = manager()
    assert second.get("r1").status == "interrupted"
    assert [e for _, e in second.follow("r1")] == [{"stage": "a"}]  # type: ignore[misc]


def test_a_double_click_starts_one_run(projects: Path) -> None:
    service = Service(projects)
    client = _client(service)
    first = _start(client, request_id="click-1")
    assert _start(client, request_id="click-1") == first
    assert _start(client, request_id="click-2") != first
    assert len(client.get("/api/research").json()) == 2
    service.go.set()


def test_an_unfinished_project_from_elsewhere_is_continued(projects: Path) -> None:
    service = Service(projects)
    service.go.set()
    client = _client(service)
    project = create_project(ProjectConfig(topic="from a terminal"), projects)
    url = f"/api/projects/{project.name}/resume"
    [listed] = client.get("/api/projects").json()
    assert listed["resumable"] and not listed["is_running"]
    with project.exclusive():  # a terminal is on it right now
        assert client.get("/api/projects").json()[0]["is_running"]
        assert client.post(url, json={}).status_code == 409
    run_id = client.post(url, json={}).json()["run_id"]
    assert _status(client, run_id, "done")["project"] == project.name
    assert client.post(url, json={}).status_code == 409  # finished

    assert client.delete(f"/api/research/{run_id}").status_code == 204
    assert client.get("/api/research").json() == []
    assert client.get("/api/projects").json()  # the project itself stays


def test_another_website_cannot_drive_the_server(projects: Path) -> None:
    service = Service(projects)
    client = _client(service)
    run_id = _start(client)
    url = f"/api/research/{run_id}/stop"
    assert (
        client.post(url, headers={"Origin": "https://evil.example"}).status_code == 403
    )
    assert client.post(url, headers={"Origin": "http://testserver"}).status_code == 200
    local = TestClient(
        create_app(service, allowed_hosts=frozenset({"localhost"}))  # type: ignore[arg-type]
    )
    assert local.get("/api/health").status_code == 403
    assert (
        local.get("/api/health", headers={"Host": "localhost:8000"}).status_code == 200
    )
