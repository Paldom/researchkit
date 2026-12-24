"""The web server's research runs: start, pause, stop, resume, remember.

Every run has a record and an event log on disk (``projects/.runs/``), so a
page reload, a second tab or a restarted server finds it again. The work runs
in threads of this process, not in one process per run, for one reason: the
runs share a logged-in browser for the ChatGPT, Claude and Gemini research,
and that browser takes one owner. A server that stops therefore interrupts its
runs; each continues from its last finished step.

States::

    running -> pausing -> paused          (finishes the step it is in)
    running | pausing -> stopping -> stopped   (cuts the calls in progress)
    running -> done | failed
    any of the active ones -> interrupted (the server went away)
    paused | stopped | failed | interrupted -> running   (resume)
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from researchkit.failures import classify_failure, reset_seconds
from researchkit.safe_io import (
    RunCancelled,
    RunPaused,
    atomic_write_text,
    cancel_scope,
    live_calls,
    pause_scope,
    release_scope,
    set_cancel_scope,
    try_lock,
)

logger = logging.getLogger(__name__)

ACTIVE = frozenset({"running", "pausing", "stopping"})
RESUMABLE = frozenset({"paused", "stopped", "failed", "interrupted"})
_KEEP = 100  # finished runs remembered; their projects stay whatever happens
_CLOSE_WAIT_S = 5.0

# What each progress stage means to a person: the step the run is in.
_STEP_OF = {
    "start": "search",
    "collecting": "search",
    "providers_start": "search",
    "meta_summarizing": "search",
    "site_research_start": "search",
    "collected_reused": "read",
    "materials_start": "read",
    "repos_start": "read",
    "report_body": "write",
    "report_lead": "write",
    "article_finish": "write",
}


_PART_STAGES = frozenset(_STEP_OF) | {
    "run_slots_full",
    "subproject_failed",
    "provider_done",
    "done",
}


class RunConflict(RuntimeError):
    """The run's state does not allow what was asked."""


class TooManyRuns(RuntimeError):
    """The server already has as many active runs as it takes."""


def describe_error(message: str) -> dict[str, Any]:
    """An error the page can act on: what kind, in whose words, until when."""
    text = " ".join(message.split())[:500] or "unknown error"
    out: dict[str, Any] = {"kind": classify_failure(text) or "error", "message": text}
    if (left := reset_seconds(text)) is not None:
        out["retry_at"] = time.time() + left
    return out


@dataclass
class Run:
    """One run as the page sees it (and as it is saved)."""

    id: str
    topic: str
    params: dict[str, Any]
    status: str = "running"
    project: str | None = None
    brain: str | None = None
    request_id: str | None = None
    error: dict[str, Any] | None = None
    brain_error: str | None = None
    attempt: int = 1
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    # Working time of earlier attempts, and when this one began.
    worked_s: float = 0.0
    started_at: float | None = field(default_factory=time.time)
    step: str = "search"  # plan | search | read | write | combine | save
    # The parts of a boosted run ("" = the run itself), by topic.
    parts: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def scope(self) -> str:
        """The cancel scope of this attempt: a stopped attempt's leftover
        threads must never take the next one for theirs."""
        return f"{self.id}:{self.attempt}"

    def follow(self, event: dict[str, Any]) -> None:
        """Bring ``step`` and ``parts`` up to date with a progress event."""
        stage = str(event.get("stage") or "")
        if stage == "council_start":
            self.step = "plan"
            return
        if stage == "super_summary_start":
            self.step = "combine"
            return
        if stage == "brain_failed":
            self.brain_error = str(event.get("message") or "")
            return
        if stage == "boost_collecting":
            self.step = "search"
            for row in event.get("parts") or []:
                self.parts[str(row["topic"])] = {
                    "state": "done" if row.get("done") else "waiting"
                }
            return
        if stage not in _PART_STAGES:
            return
        part = self.parts.setdefault(str(event.get("subproject") or ""), {})
        if stage == "run_slots_full":
            part["state"] = "waiting"
        elif stage == "subproject_failed":
            part["state"] = "failed"
            part["error"] = describe_error(str(event.get("error") or ""))
        elif stage == "providers_start":
            part.update(state="running", done=0, total=event.get("total"))
        elif stage == "provider_done":
            part.update(done=event.get("done"), total=event.get("total"))
            if event.get("ok") is False:
                failed = part.setdefault("failed_sources", {})
                failed[str(event.get("provider"))] = describe_error(
                    str(event.get("error") or "")
                )
        elif stage == "done":
            part["state"] = "done"
        if step := _STEP_OF.get(stage):
            part["step"] = step
            part["state"] = "running"
            if not event.get("subproject"):
                self.step = step


class RunManager:
    """The runs of one server process.

    ``execute(run, emit)`` does the research in the run's own thread and
    returns when it is done; it raises :class:`RunCancelled` out of the
    pipeline when the run is stopped or paused.
    """

    def __init__(
        self,
        directory: Path,
        execute: Callable[[Run, Callable[[dict[str, Any]], None]], None],
        *,
        max_active: int,
        keep_awake: bool = False,
    ) -> None:
        self._dir = directory
        self._execute = execute
        self._max_active = max_active
        self._keep_awake = keep_awake
        self._awake: subprocess.Popen[bytes] | None = None
        self._changed = threading.Condition(threading.RLock())
        self._runs: dict[str, Run] = {}
        self._events: dict[str, list[dict[str, Any]]] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._closing = False
        directory.mkdir(parents=True, exist_ok=True)
        # Held for the life of the process. Another server on the same folder
        # is alive while it holds this: its runs are then not ours to judge.
        self._lock = try_lock(directory / "server.lock")
        with self._changed:
            self._load()

    # -- reading ------------------------------------------------------------

    def get(self, run_id: str) -> Run:
        with self._changed:
            return self._runs[run_id]

    def view(self, run: Run) -> dict[str, Any]:
        """``run`` for the page: no documents, plus what it is doing now."""
        with self._changed:
            out = asdict(run)
            out["params"] = {
                k: v
                for k, v in run.params.items()
                if k not in ("user_files", "user_texts")
            }
            out["events"] = len(self._log_of(run.id))
        out["active"] = run.status in ACTIVE
        out["resumable"] = run.status in RESUMABLE
        out["elapsed_s"] = run.worked_s + (
            time.time() - run.started_at if run.started_at else 0.0
        )
        out["waiting_for"] = live_calls(run.scope) if run.status in ACTIVE else []
        return out

    def all(self) -> list[dict[str, Any]]:
        """Active runs first, then the newest."""
        with self._changed:
            runs = sorted(
                self._runs.values(),
                key=lambda r: (r.status not in ACTIVE, -r.created_at),
            )
            return [self.view(r) for r in runs]

    def follow(
        self, run_id: str, after: int = 0, heartbeat_s: float = 15.0
    ) -> Iterator[tuple[int, dict[str, Any]] | None]:
        """The run's events after number ``after``, then live ones as they
        come; None is a heartbeat. Ends when the run is no longer active."""
        while True:
            with self._changed:
                run, log = self._runs.get(run_id), self._log_of(run_id)
                if len(log) <= after and (run is None or run.status not in ACTIVE):
                    return
                if len(log) <= after:
                    self._changed.wait(heartbeat_s)
                fresh = log[after:]
                if self._closing and not fresh:
                    return
            if not fresh:
                yield None
            for event in fresh:
                after += 1
                yield after, event

    # -- commands -----------------------------------------------------------

    def start(
        self,
        topic: str,
        params: dict[str, Any],
        *,
        brain: str | None = None,
        project: str | None = None,
        request_id: str | None = None,
    ) -> Run:
        """Start a run. The same ``request_id`` again (a double click, a retry
        after a lost answer) returns the run it already started."""
        with self._changed:
            for known in self._runs.values():
                if request_id and known.request_id == request_id:
                    return known
                if project and known.project == project and known.status in ACTIVE:
                    raise RunConflict("This research is already running.")
            self._admit()
            run = Run(
                id=uuid.uuid4().hex,
                topic=topic,
                params=params,
                brain=brain,
                project=project,
                request_id=request_id,
                step="plan" if params.get("boost") and not project else "search",
            )
            self._runs[run.id] = run
            self._events[run.id] = []
            self._launch(run)
            self._prune()
            return run

    def pause(self, run_id: str) -> Run:
        """Let the step in progress finish, then hold."""
        with self._changed:
            run = self._runs[run_id]
            if run.status == "running":
                pause_scope(run.scope)
                self._set(run, "pausing")
            elif run.status != "pausing":
                raise RunConflict(f"A {run.status} run cannot be paused.")
            return run

    def stop(self, run_id: str) -> Run:
        """Cut the calls in progress; what is finished stays."""
        with self._changed:
            run = self._runs[run_id]
            if run.status == "paused":
                self._set(run, "stopped")
            elif run.status in ("running", "pausing"):
                self._set(run, "stopping")
                cancel_scope(run.scope)
            elif run.status not in ("stopping", "stopped"):
                raise RunConflict(f"A {run.status} run cannot be stopped.")
            return run

    def resume(self, run_id: str, *, finished_too: bool = False) -> Run:
        """Go on from the last finished step. ``finished_too``: also a run
        that ended without some of its parts, or outside its brain."""
        with self._changed:
            run = self._runs[run_id]
            if run.status not in RESUMABLE and not (
                finished_too and run.status == "done"
            ):
                raise RunConflict(
                    "Still finishing up; try again in a moment."
                    if run.status == "stopping"
                    else f"A {run.status} run cannot be resumed."
                )
            self._admit()
            run.attempt += 1
            run.error = run.brain_error = None
            run.started_at = time.time()
            self._emit(run, {"stage": "resumed", "message": "Resumed"})
            self._launch(run)
            return run

    def forget(self, run_id: str) -> None:
        """Take a finished run off the list. Its project is not touched."""
        with self._changed:
            run = self._runs[run_id]
            if run.status in ACTIVE:
                raise RunConflict("Stop the run first.")
            self._drop(run_id)

    def attach(self, run: Run, project: str) -> None:
        """The run's project folder exists: from here on it can be resumed."""
        with self._changed:
            run.project = project
            # The documents are in the project now.
            for key in ("user_files", "user_texts"):
                run.params.pop(key, None)
            self._save(run)

    def close(self) -> None:
        """The server is going away: interrupt what runs, leave no CLI behind."""
        with self._changed:
            self._closing = True
            active = [r for r in self._runs.values() if r.status in ACTIVE]
            for run in active:
                cancel_scope(run.scope)
            self._changed.notify_all()
        deadline = time.monotonic() + _CLOSE_WAIT_S
        for run in active:
            if thread := self._threads.get(run.id):
                thread.join(max(0.0, deadline - time.monotonic()))
        with self._changed:
            for run in active:
                if run.status in ACTIVE:  # still unwinding
                    self._finish(run, "interrupted")

    # -- the work -----------------------------------------------------------

    def _admit(self) -> None:
        active = sum(1 for r in self._runs.values() if r.status in ACTIVE)
        if active >= self._max_active:
            raise TooManyRuns(
                f"{active} runs are active, which is the most this server takes. "
                "Stop or pause one, or wait for one to finish."
            )

    def _launch(self, run: Run) -> None:
        self._set(run, "running")
        self._stay_awake()
        thread = threading.Thread(
            target=self._work, args=(run,), name=f"research-{run.id[:8]}", daemon=True
        )
        self._threads[run.id] = thread
        thread.start()

    def _work(self, run: Run) -> None:
        scope = run.scope
        set_cancel_scope(scope)

        def emit(event: dict[str, Any]) -> None:
            with self._changed:
                if run.scope == scope:  # not from a stopped attempt's leftovers
                    self._emit(run, event)

        try:
            self._execute(run, emit)
            status, error = "done", None
        except RunPaused:
            status, error = "paused", None
        except RunCancelled:
            status, error = "interrupted" if self._closing else "stopped", None
        except Exception as e:
            logger.exception("Research run failed")
            status, error = "failed", describe_error(str(e) or type(e).__name__)
        with self._changed:
            if run.scope != scope:
                return
            if run.status == "stopping" and status == "failed":
                status, error = "stopped", None  # what the cut calls caused
            run.error = error
            if status not in ("stopped", "interrupted"):
                release_scope(scope)
            self._finish(run, status)

    def _finish(self, run: Run, status: str) -> None:
        if run.started_at:
            run.worked_s += time.time() - run.started_at
            run.started_at = None
        self._set(run, status)
        self._threads.pop(run.id, None)
        self._stay_awake()

    def _emit(self, run: Run, event: dict[str, Any]) -> None:
        event = {**event, "at": round(time.time(), 1)}
        before = (run.step, json.dumps(run.parts, default=str))
        run.follow(event)
        self._log_of(run.id).append(event)
        with contextlib.suppress(OSError), self._log_path(run.id).open("a") as f:
            f.write(json.dumps(event, default=str) + "\n")
        if before != (run.step, json.dumps(run.parts, default=str)):
            self._save(run)
        self._changed.notify_all()

    def _set(self, run: Run, status: str) -> None:
        run.status = status
        self._save(run)
        self._changed.notify_all()

    def _stay_awake(self) -> None:
        """A sleeping Mac breaks every call of a 90-minute run: hold idle
        sleep off while one is active (closing the lid still sleeps)."""
        if not self._keep_awake or sys.platform != "darwin":
            return
        active = any(r.status in ACTIVE for r in self._runs.values())
        if active and self._awake is None:
            with contextlib.suppress(OSError):
                self._awake = subprocess.Popen(
                    ["caffeinate", "-i", "-w", str(os.getpid())]
                )
        elif not active and self._awake is not None:
            self._awake.terminate()
            self._awake.wait()
            self._awake = None

    # -- disk ---------------------------------------------------------------

    def _record_path(self, run_id: str) -> Path:
        return self._dir / f"{run_id}.json"

    def _log_path(self, run_id: str) -> Path:
        return self._dir / f"{run_id}.events.jsonl"

    def _save(self, run: Run) -> None:
        run.updated_at = time.time()
        try:
            atomic_write_text(self._record_path(run.id), json.dumps(asdict(run)))
        except OSError as e:  # a full disk must not end a paid run
            logger.warning("Could not save the state of run %s: %s", run.id, e)

    def _log_of(self, run_id: str) -> list[dict[str, Any]]:
        if run_id not in self._events:
            events = []
            with contextlib.suppress(OSError):
                for line in self._log_path(run_id).read_text("utf-8").splitlines():
                    # A line cut off by a crash is not an event.
                    with contextlib.suppress(ValueError):
                        events.append(json.loads(line))
            self._events[run_id] = events
        return self._events[run_id]

    def _load(self) -> None:
        for path in self._dir.glob("*.json"):
            try:
                run = Run(**json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError, TypeError) as e:
                logger.warning("Ignoring the unreadable run record %s: %s", path, e)
                continue
            self._runs[run.id] = run
            if run.status in ACTIVE and self._lock is not None:
                run.started_at = None  # when it died is not known
                self._set(run, "interrupted")

    def _prune(self) -> None:
        old = sorted(
            (r for r in self._runs.values() if r.status not in ACTIVE),
            key=lambda r: r.updated_at,
        )
        for run in old[: max(0, len(old) - _KEEP)]:
            self._drop(run.id)

    def _drop(self, run_id: str) -> None:
        self._runs.pop(run_id, None)
        self._events.pop(run_id, None)
        self._record_path(run_id).unlink(missing_ok=True)
        self._log_path(run_id).unlink(missing_ok=True)
