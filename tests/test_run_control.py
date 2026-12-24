"""Stop, pause and resume of a run: what is kept, what is not paid for twice."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import researchkit.service as service_mod
from researchkit.aggregator import InsightAggregator, InsightBundle
from researchkit.project import Project, ProjectBusyError, ProjectConfig, create_project
from researchkit.providers.base import ProviderResult, Source, SourceType
from researchkit.safe_io import (
    RunCancelled,
    RunPaused,
    StoppableExecutor,
    cancel_scope,
    carry_context,
    check_cancelled,
    pause_scope,
    set_cancel_scope,
    sleep_unless_cancelled,
)
from researchkit.service import SocialResearchService


@pytest.fixture
def scope() -> Any:
    name = f"test-{time.monotonic()}"
    set_cancel_scope(name)
    yield name
    set_cancel_scope(None)


def _bundle(topic: str = "t") -> InsightBundle:
    source = Source(url="https://a.example/x", title="A", source_type=SourceType.WEB)
    return InsightBundle(
        topic=topic,
        keywords=[],
        days=7,
        providers_queried=["grok"],
        meta_summary="## Finding\nIt works.",
        provider_results=[
            ProviderResult(
                provider="grok", model="m", raw_text="It works.", sources=[source]
            )
        ],
    )


class Pipeline:
    """The pipeline with its paid steps faked and counted."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[str] = []
        self.during: dict[str, Callable[[], None]] = {}

        def step(name: str, result: Callable[..., Any]) -> Callable[..., Any]:
            def run(*args: Any, **kwargs: Any) -> Any:
                self.calls.append(name)
                if hook := self.during.get(name):
                    hook()
                return result(*args, **kwargs)

            return run

        monkeypatch.setattr(
            InsightAggregator,
            "collect_and_summarize_sync",
            step("collect", lambda self, **kw: _bundle(kw["topic"])),
        )
        monkeypatch.setattr(service_mod, "_archive", step("archive", lambda *a: {}))
        monkeypatch.setattr(
            service_mod,
            "publish",
            step(
                "write",
                lambda **kw: SimpleNamespace(
                    report_markdown="# R",
                    article_markdown="# A",
                    lead="lead",
                    evidence_markdown="",
                    providers_markdown="",
                    claims=[],
                    sources=[],
                    summary=dict,
                ),
            ),
        )
        monkeypatch.setattr(service_mod, "claude_cli_login_problem", lambda: None)
        monkeypatch.setattr(
            SocialResearchService, "_build_own_brain", staticmethod(lambda *a: None)
        )


@pytest.fixture
def pipeline(monkeypatch: pytest.MonkeyPatch) -> Pipeline:
    return Pipeline(monkeypatch)


def _project(tmp_path: Path) -> Project:
    config = ProjectConfig(topic="t", providers=["grok"], site_research_enabled=False)
    return create_project(config, tmp_path)


@pytest.mark.parametrize("stop_in", ["collect", "archive", "write"])
def test_a_stopped_run_writes_no_result_and_resumes_without_paying_twice(
    tmp_path: Path, pipeline: Pipeline, scope: str, stop_in: str
) -> None:
    def stop() -> None:
        cancel_scope(scope)
        if stop_in != "collect":  # a call in progress notices at once
            check_cancelled()

    pipeline.during[stop_in] = stop
    project = _project(tmp_path)
    service = SocialResearchService(projects_dir=tmp_path)
    with pytest.raises(RunCancelled):
        service.run_project(project)
    # Fail-open handlers used to swallow the stop: the run went on, wrote a
    # hollow report and deleted what a resume needs.
    assert not project.has_results and not project.report_path.exists()
    assert project.resumable and project.load_collected()
    assert pipeline.calls[-1] == stop_in  # nothing started after it

    pipeline.during.clear()
    pipeline.calls.clear()
    set_cancel_scope("the next attempt")
    service.run_project(project)
    assert pipeline.calls == ["archive", "write"]  # the search is not repeated
    assert project.has_results and not project.resumable
    assert not project.partial_dir.exists()


def test_a_pause_lets_the_step_finish_and_keeps_it(
    tmp_path: Path, pipeline: Pipeline, scope: str
) -> None:
    finished = []

    def pause() -> None:
        pause_scope(scope)
        check_cancelled()  # a pause does not cut the call it finds
        finished.append(True)

    pipeline.during["collect"] = pause
    project = _project(tmp_path)
    service = SocialResearchService(projects_dir=tmp_path)
    with pytest.raises(RunPaused):
        service.run_project(project)
    assert finished and pipeline.calls == ["collect"] and project.load_collected()


def test_one_project_is_never_run_twice_at_once(
    tmp_path: Path, pipeline: Pipeline
) -> None:
    project = _project(tmp_path)
    service = SocialResearchService(projects_dir=tmp_path)
    assert not project.is_running

    def second() -> None:
        assert project.is_running and project.summary()["is_running"]
        with pytest.raises(ProjectBusyError):
            service.run_project(project)

    pipeline.during["collect"] = second
    service.run_project(project)
    assert not project.is_running


def _boosted(tmp_path: Path, service: SocialResearchService) -> Project:
    from researchkit.project import create_subproject

    parent = create_project(ProjectConfig(topic="big", providers=["grok"]), tmp_path)
    parent.save_council({"improved_topic": "big", "keywords": ["k"]})
    for i, topic in enumerate(["one", "two"], start=1):
        create_subproject(
            parent, ProjectConfig(topic=topic, parent_topic="big"), index=i
        )
    return parent


class _Writer:
    last_error = None

    def generate_super_summary(self, topic: str, days: int, payloads: Any) -> str:
        return f"# {topic}\n\n{', '.join(p['subtopic'] for p in payloads)}"


def test_a_failed_part_is_named_and_resuming_runs_only_that_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pipeline: Pipeline
) -> None:
    monkeypatch.setattr(
        service_mod.SuperSummaryGenerator,
        "from_effective_models",
        classmethod(lambda cls, em: _Writer()),
    )
    service = SocialResearchService(projects_dir=tmp_path)
    parent = _boosted(tmp_path, service)
    real, ran = service.run_project, []

    def run(project: Project, **kw: Any) -> Any:
        ran.append(project.config.topic)
        assert kw["patient"]  # waits for a slot instead of leaving its part out
        if project.config.topic == "two" and len(ran) <= 2:
            raise RuntimeError("no slot")
        return real(project, **kw)

    monkeypatch.setattr(service, "run_project", run)
    events: list[dict[str, Any]] = []
    out = service.resume_boosted(parent, progress=events.append)
    assert [f["topic"] for f in out.failed] == ["two"] and parent.resumable
    report = parent.report_path.read_text()
    assert report.startswith("> **Incomplete.**") and "> - two" in report
    saved = json.loads(parent.result_path.read_text())
    assert saved["failed_subprojects"][0]["error"] == "no slot"
    assert [e["error"] for e in events if e["stage"] == "subproject_failed"] == [
        "no slot"
    ]

    ran[:] = ["one", "two"]
    service.resume_boosted(parent)
    assert ran == ["one", "two", "two"] and not parent.resumable
    report = parent.report_path.read_text()
    assert "Incomplete" not in report and "one, two" in report


def test_a_boosted_run_with_no_finished_part_is_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = SocialResearchService(projects_dir=tmp_path)
    parent = _boosted(tmp_path, service)

    def fail(project: Project, **kw: Any) -> Any:
        raise RuntimeError("Individual quota reached")

    monkeypatch.setattr(service, "run_project", fail)
    with pytest.raises(RuntimeError, match="No part of the research finished: Indiv"):
        service.resume_boosted(parent)
    assert not parent.has_results and parent.resumable  # it used to end "done"


def test_stopping_does_not_wait_for_a_web_request(scope: str) -> None:
    release, pool = threading.Event(), StoppableExecutor()
    pool.submit(release.wait, 30)
    cancel_scope(scope)
    started = time.monotonic()
    pool.shutdown(wait=True)
    assert time.monotonic() - started < 5
    release.set()


def test_a_stop_interrupts_a_wait_between_retries(scope: str) -> None:
    threading.Timer(0.2, cancel_scope, [scope]).start()
    started = time.monotonic()
    with pytest.raises(RunCancelled):
        sleep_unless_cancelled(30)
    assert time.monotonic() - started < 5


def test_a_part_waits_for_a_slot_and_can_be_stopped_while_it_waits(
    scope: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from researchkit import run_limit

    monkeypatch.setenv("RESEARCHKIT_MAX_CONCURRENT_RUNS", "1")
    monkeypatch.setenv("RESEARCHKIT_RUN_SLOT_WAIT_S", "0")
    monkeypatch.setattr(run_limit, "_POLL_S", 0.05)
    outcome: list[str] = []

    def wait() -> None:
        try:
            with run_limit.run_slot(topic="b", patient=True):
                outcome.append("ran")
        except RunCancelled:
            outcome.append("stopped")

    with run_limit.run_slot(topic="a"):
        with (
            pytest.raises(run_limit.TooManyConcurrentRuns),
            run_limit.run_slot(topic="c"),
        ):
            pass
        waiting = threading.Thread(target=carry_context(wait))
        waiting.start()
        time.sleep(0.3)
        assert outcome == []  # past the limit that made parts give up
        cancel_scope(scope)
        waiting.join(5)
    assert outcome == ["stopped"]


def test_the_ledger_goes_on_from_the_calls_it_had_made(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import researchkit.publish as pub

    calls: list[str] = []

    def write(self: Any, user: str) -> str:
        calls.append(user)
        if user == "3" and len(calls) == 3:
            raise RunCancelled
        return f"answer {user}"

    def build(topic: str, evidence: Any, ask: Any, **kw: Any) -> Any:
        return [ask("system", str(i)) for i in range(1, 5)], []

    monkeypatch.setattr(pub._Writer, "write", write)
    monkeypatch.setattr(pub, "build_ledger", build)
    cache = tmp_path / "ledger"
    with pytest.raises(RunCancelled):
        pub._ledger("t", None, [], "m", 1.0, cache)  # type: ignore[arg-type]
    entities, _, error = pub._ledger("t", None, [], "m", 1.0, cache)  # type: ignore[arg-type]
    assert error is None and entities == [f"answer {i}" for i in range(1, 5)]
    assert calls == ["1", "2", "3", "3", "4"]


def test_a_resumed_run_does_not_read_a_repository_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import researchkit.repos as repos

    monkeypatch.setattr(repos.shutil, "which", lambda b: "/usr/bin/git")

    def clone(url: str, dest: Path, **kw: Any) -> None:
        dest.mkdir()
        (dest / "README.md").write_text("A tool. " * 20)

    monkeypatch.setattr(repos, "_clone", clone)
    urls = [f"https://github.com/o/{n}" for n in "abc"]
    result = {"provider_results": [{"sources": [{"url": u} for u in urls]}]}
    read: list[str] = []

    def study(tree: Path, slug: str, left: float) -> dict[str, Any]:
        read.append(slug)
        if slug == "o/b" and read.count("o/b") == 1:
            raise RunCancelled
        return {"what": slug, "how": "", "lessons": []}

    with pytest.raises(RunCancelled):
        repos.extract_repos_for_run(tmp_path, result, study=study, workers=1)
    out = repos.extract_repos_for_run(
        tmp_path, result, study=study, workers=1, reuse=True
    )
    assert [r.slug for r in out] == ["o/a", "o/b", "o/c"] and all(r.ok for r in out)
    assert read.count("o/a") == 1 and read.count("o/b") == 2
    # Not a resume: a new run reads everything again.
    repos.extract_repos_for_run(tmp_path, result, study=study, workers=1)
    assert read.count("o/a") == 2
