"""FastAPI backend serving the researchkit REST/SSE API and the built web UI.

Research runs execute in threads of this process and are kept on disk
(:mod:`researchkit.server.runs`): they can be paused, stopped and resumed, and
survive a page reload or a restart. Progress streams over Server-Sent Events,
and the built React frontend (web/dist) is served from the same origin.
Single-process only — front it with a real ASGI deployment (and auth) if you
expose it beyond localhost.

Requires the ``server`` extra: ``pip install "researchkit[server]"``.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import secrets
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from researchkit import __version__
from researchkit.materials import DEFAULT_LIMIT
from researchkit.project import PROJECTS_DIR, Project, list_projects
from researchkit.safe_io import guard_no_nested_run
from researchkit.server.runs import Run, RunConflict, RunManager, TooManyRuns
from researchkit.service import SocialResearchService

logger = logging.getLogger(__name__)


def _known_providers() -> tuple[str, ...]:
    """Registered provider names (builtins + active plugins)."""
    from researchkit.plugins import get_registry

    return tuple(get_registry().provider_names)


def _known_connectors() -> tuple[str, ...]:
    from researchkit.plugins import get_registry

    return tuple(get_registry().connector_names)


def _default_sites() -> list[str]:
    from researchkit.plugins import default_site_research_sites

    return default_site_research_sites()


# A run waits for a machine-wide slot before it spends, so this only keeps a
# runaway client from queueing without end.
_MAX_ACTIVE_RUNS = 20
_SSE_HEARTBEAT_SECONDS = 15.0
_DEV_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")  # vite dev


_BRAIN_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


class UserFileIn(BaseModel):
    """A text document supplied by the user (content sent inline)."""

    name: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=200_000)


class BrainIn(BaseModel):
    """Create a named shared brain."""

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")


class BrainIngestIn(BaseModel):
    """Attach finished projects to a shared brain."""

    projects: list[str] = Field(min_length=1, max_length=100)


class ResearchIn(BaseModel):
    """Request body for POST /api/research."""

    topic: str = Field(min_length=3, max_length=500)
    days: int = Field(default=7, ge=1, le=365)
    providers: list[str] | None = None
    preset: str | None = None
    sources: list[str] = Field(default_factory=lambda: ["social", "web"])
    keywords: list[str] = Field(default_factory=list, max_length=25)
    include_raw: bool = True
    # None = the preset decides (harness presets turn it off).
    site_research: bool | None = None
    # A named shared brain to feed and start from (PLAN §4b). Names only over
    # HTTP: a path would let a client make the server write anywhere.
    brain: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    site_research_sites: list[str] | None = None
    # Boost: LLM council refines the topic and may fan out into parallel
    # sub-projects (manual keywords and custom sources are ignored there).
    boost: bool = False
    # Materials default ON, matching the CLI: the archived pack is what
    # brainkit ingests and skillskit skillifies, and it is the part that
    # survives link rot. A report with dead citations is not a research pack.
    materials: bool = True
    # 0 = every cited source, matching the CLI default: a UI run must produce
    # the same complete pack as a terminal one, not a 25-source subset of it.
    materials_limit: int = Field(default=DEFAULT_LIMIT, ge=0, le=500)
    user_urls: list[str] = Field(default_factory=list, max_length=25)
    user_files: list[UserFileIn] = Field(default_factory=list, max_length=10)
    user_texts: list[str] = Field(default_factory=list, max_length=5)
    # One id per press of the button: sent twice, it starts one run.
    request_id: str | None = Field(default=None, max_length=64)

    @field_validator("user_texts")
    @classmethod
    def _cap_text_lengths(cls, texts: list[str]) -> list[str]:
        for text in texts:
            if len(text) > 100_000:
                raise ValueError("each text source is capped at 100k characters")
        return [t for t in texts if t.strip()]


class TopicIn(BaseModel):
    """Request body for improve-topic / keywords helpers."""

    topic: str = Field(min_length=3, max_length=500)
    count: int = Field(default=10, ge=1, le=25)


class PresetIn(BaseModel):
    """Request body for switching the active preset."""

    preset: str = Field(min_length=1, max_length=100)


class ResumeProjectIn(BaseModel):
    """Request body for POST /api/projects/{name}/resume."""

    brain: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")


_SOURCE_EXTENSIONS = {".md", ".markdown", ".txt", ".rst"}


def _safe_source_filename(name: str) -> str:
    """Sanitized filename for an uploaded text document."""
    from researchkit.utils import slugify

    raw = Path(name.replace("\\", "/")).name
    suffix = Path(raw).suffix.lower()
    if suffix not in _SOURCE_EXTENSIONS:
        suffix = ".txt"
    stem = slugify(Path(raw).stem, max_length=60) or "document"
    return f"{stem}{suffix}"


def _attach_document_sources(run_svc: Any, project: Any, params: ResearchIn) -> None:
    """Register uploaded files and pasted texts as project user sources.

    Contents arrive inline (text formats only); each is written to a temp
    file so the service's normal copy-and-register path applies. Individual
    failures are logged, never fatal to the run.
    """
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        staged: list[tuple[Path, str | None]] = []
        for f in params.user_files:
            staged.append((Path(td) / _safe_source_filename(f.name), f.name))
            staged[-1][0].write_text(f.content, encoding="utf-8")
        for i, text in enumerate(params.user_texts, start=1):
            path = Path(td) / f"note-{i}.md"
            path.write_text(text, encoding="utf-8")
            staged.append((path, None))
        for path, title in staged:
            try:
                run_svc.add_user_source(project, str(path), title=title)
            except Exception:
                logger.warning("Skipping user document %r", path.name)


def _web_dist() -> Path | None:
    """Locate the built frontend, if any (env override, then ./web/dist)."""
    override = os.getenv("RESEARCHKIT_WEB_DIST")
    candidate = Path(override) if override else Path.cwd() / "web" / "dist"
    return candidate if (candidate / "index.html").is_file() else None


def create_app(
    service: SocialResearchService | None = None,
    *,
    runs_dir: Path | None = None,
    allowed_hosts: frozenset[str] = frozenset(),
    keep_awake: bool = False,
) -> FastAPI:
    """Build the FastAPI app (service and run folder injectable for tests).

    ``allowed_hosts``: the names this server answers to (empty = any).
    ``keep_awake``: hold off idle sleep while a run is active (macOS).
    """
    # Provider API keys from ./.env, like the CLI. Lives here (not main())
    # so custom ASGI deployments of create_app() get keys too.
    load_dotenv()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        runs.close()

    app = FastAPI(
        title="researchkit",
        version=__version__,
        docs_url="/api/docs",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        # Same-origin in production; localhost origins cover `vite dev`.
        allow_origins=list(_DEV_ORIGINS),
        allow_methods=["*"],
        allow_headers=["*"],
    )

    svc = service or SocialResearchService()
    # Optional bearer-token auth (RESEARCHKIT_AUTH_TOKEN). The API can start
    # paid provider work and read stored reports, so anything beyond loopback
    # must set this (enforced in main()).
    auth_token = os.getenv("RESEARCHKIT_AUTH_TOKEN")
    if auth_token:

        @app.middleware("http")
        async def _require_token(request: Request, call_next: Any) -> Any:
            if (
                request.url.path.startswith("/api/")
                and request.url.path != "/api/health"
            ):
                supplied = request.headers.get("Authorization", "")
                if not secrets.compare_digest(supplied, f"Bearer {auth_token}"):
                    return JSONResponse({"detail": "Unauthorized"}, status_code=401)
            return await call_next(request)

    @app.middleware("http")
    async def _same_site_only(request: Request, call_next: Any) -> Any:
        # Any web page can send a POST without a body to localhost: without
        # this, a visited page could resume a run and spend quota.
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        if allowed_hosts and urlsplit(f"//{host}").hostname not in allowed_hosts:
            return JSONResponse({"detail": "Unknown host"}, status_code=403)
        if (
            origin
            and request.method not in ("GET", "HEAD", "OPTIONS")
            and origin not in _DEV_ORIGINS
            and urlsplit(origin).netloc != host
        ):
            return JSONResponse({"detail": "Cross-site request"}, status_code=403)
        return await call_next(request)

    def _execute(run: Run, emit: Callable[[dict[str, Any]], None]) -> None:
        """Do one run's research, from the start or from where it stopped."""
        # Fresh service per run unless one was injected (tests): isolates
        # concurrent runs from any shared-state assumptions in the engine.
        run_svc = svc if service is not None else SocialResearchService()
        brain = _brain_path(run.brain)
        if run.project is not None:
            project = _find_project(run.project)
            boosted = bool(project.list_subprojects())
            keep = {
                key: run.params[key]
                for key in ("materials", "materials_limit")
                if key in run.params
            }
            if boosted and project.resumable:
                run_svc.resume_boosted(project, progress=emit, **keep)
            elif project.resumable:
                run_svc.run_project(
                    project, progress=emit, brain=brain, patient=True, **keep
                )
                return
            # Finished, but its brain may not have it yet (adding is a no-op
            # when it does).
            _save_to_brain(brain, project.name, emit)
            return

        params = ResearchIn(**run.params)
        # None = the preset decides (harness presets declare a zero-key set);
        # substituting every known provider bypassed that.
        request: dict[str, Any] = {
            "topic": params.topic,
            "days": params.days,
            "providers": list(params.providers) if params.providers else None,
            "sources": params.sources,
            "include_raw": params.include_raw,
            "preset_name": params.preset,
            "site_research_enabled": params.site_research,
            "site_research_sites": params.site_research_sites,
        }
        options: dict[str, Any] = {
            "progress": emit,
            "materials": params.materials,
            "materials_limit": params.materials_limit,
            "patient": True,
        }

        def on_project(project: Project) -> None:
            runs.attach(run, project.name)

        if params.boost:
            result = run_svc.create_and_run_boosted(
                **request, **options, force_boost=True, on_project=on_project
            )
            on_project(result.project)
            _save_to_brain(brain, result.project.name, emit)
        elif params.user_urls or params.user_files or params.user_texts:
            project = run_svc.create_project(keywords=params.keywords, **request)
            for url in params.user_urls:
                try:
                    run_svc.add_user_source(project, url)
                except Exception:
                    logger.warning("Skipping invalid user URL %r", url)
            _attach_document_sources(run_svc, project, params)
            on_project(project)
            run_svc.run_project(project, brain=brain, **options)
        else:
            project, _artifacts = run_svc.create_and_run_project(
                keywords=params.keywords,
                brain=brain,
                on_project=on_project,
                **request,
                **options,
            )
            on_project(project)

    def _save_to_brain(
        brain: Path | None, project: str, emit: Callable[[dict[str, Any]], None]
    ) -> None:
        """One ingest of a finished run (brainkit recurses into its parts)."""
        if brain is None:
            return
        from researchkit.brains import ingest_into

        emit({"stage": "brain_saving", "message": f"Saving into {brain.parent.name}"})
        try:
            ingest_into(brain, PROJECTS_DIR / project)
        except Exception as e:
            # The research is finished and on disk: a brain that could not
            # take it is not a failed run.
            logger.exception("Could not save %s into the brain", project)
            emit(
                {
                    "stage": "brain_failed",
                    "message": "The research is finished, but saving it into the "
                    f"brain failed: {' '.join(str(e).split())[:200]}",
                }
            )

    runs = RunManager(
        runs_dir or PROJECTS_DIR / ".runs",
        _execute,
        max_active=_MAX_ACTIVE_RUNS,
        keep_awake=keep_awake,
    )

    def _run_or_404(run_id: str) -> Run:
        try:
            return runs.get(run_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Unknown run id") from None

    def _command(act: Callable[[], Run]) -> dict[str, Any]:
        """Run one command and answer with the run as it is now."""
        try:
            return runs.view(act())
        except KeyError:
            raise HTTPException(status_code=404, detail="Unknown run id") from None
        except RunConflict as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        except TooManyRuns as e:
            raise HTTPException(status_code=429, detail=str(e)) from e

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    def _preset_providers(manager: Any) -> dict[str, list[str]]:
        """Each preset's declared provider set; empty when it declares none."""
        out: dict[str, list[str]] = {}
        for name in manager.get_preset_names():
            try:
                out[name] = list(manager.resolve_effective_models(name).providers)
            except (AttributeError, ValueError, KeyError):
                out[name] = []
        return out

    @app.get("/api/config")
    def config() -> dict[str, Any]:
        from researchkit.plugins import get_registry

        manager = svc.config_manager
        registry = get_registry()
        providers = list(_known_providers())
        return {
            "active_preset": manager.get_active_preset(),
            "presets": manager.get_preset_names(),
            "providers": providers,
            # UI default mirrors the legacy Gradio app: everything selected.
            "default_providers": providers,
            "connectors": list(_known_connectors()),
            # Opt-in connectors are offered but unticked (PLAN 5.1).
            "default_sites": _default_sites(),
            "plugins": registry.plugin_versions(),
            # Each preset's declared run defaults (models.yaml); the UI's
            # "harness only" mode reads the harness preset's set from here.
            "preset_providers": _preset_providers(manager),
        }

    @app.post("/api/research", status_code=202)
    def start_research(params: ResearchIn) -> dict[str, str]:
        unknown = set(params.providers or []) - set(_known_providers())
        if unknown:
            raise HTTPException(
                status_code=422, detail=f"Unknown providers: {sorted(unknown)}"
            )
        unknown_sites = set(params.site_research_sites or []) - set(_known_connectors())
        if unknown_sites:
            raise HTTPException(
                status_code=422, detail=f"Unknown sites: {sorted(unknown_sites)}"
            )
        if invalid_sources := set(params.sources) - {"social", "web"}:
            raise HTTPException(
                status_code=422, detail=f"Unknown sources: {sorted(invalid_sources)}"
            )
        if params.providers is not None:
            params.providers = list(dict.fromkeys(params.providers))
        _brain_path(params.brain)  # an unusable brain is said now, not in 90 minutes
        saved = params.model_dump(exclude={"request_id"})
        view = _command(
            lambda: runs.start(
                params.topic, saved, brain=params.brain, request_id=params.request_id
            )
        )
        return {"run_id": view["id"]}

    @app.get("/api/research")
    def list_runs() -> list[dict[str, Any]]:
        """Every run this server knows: the active ones, then the newest."""
        return runs.all()

    @app.get("/api/research/{run_id}")
    def run_status(run_id: str) -> dict[str, Any]:
        return runs.view(_run_or_404(run_id))

    @app.post("/api/research/{run_id}/pause")
    def pause_run(run_id: str) -> dict[str, Any]:
        """Hold after the step in progress; nothing paid for is lost."""
        return _command(lambda: runs.pause(run_id))

    @app.post("/api/research/{run_id}/stop")
    def stop_run(run_id: str) -> dict[str, Any]:
        """Stop now: calls in progress are cut, finished ones are kept."""
        return _command(lambda: runs.stop(run_id))

    @app.post("/api/research/{run_id}/resume")
    def resume_run(run_id: str) -> dict[str, Any]:
        """Go on from the last finished step."""
        run = _run_or_404(run_id)
        unfinished = run.brain_error is not None or (
            run.project is not None and _find_project(run.project).resumable
        )
        return _command(lambda: runs.resume(run_id, finished_too=unfinished))

    @app.delete("/api/research/{run_id}", status_code=204)
    def forget_run(run_id: str) -> None:
        """Take a finished run off the list (its project stays)."""
        try:
            runs.forget(run_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Unknown run id") from None
        except RunConflict as e:
            raise HTTPException(status_code=409, detail=str(e)) from e

    @app.post("/api/projects/{name}/resume", status_code=202)
    def resume_project(name: str, params: ResumeProjectIn) -> dict[str, str]:
        """Finish a project no run on the list belongs to: one started in a
        terminal, or before the server kept its runs."""
        project = _find_project(name)
        if not project.resumable:
            raise HTTPException(status_code=409, detail="This research is finished.")
        if project.is_running:
            raise HTTPException(
                status_code=409, detail="This research is already running."
            )
        _brain_path(params.brain)
        view = _command(
            lambda: runs.start(
                project.config.topic, {}, brain=params.brain, project=project.name
            )
        )
        return {"run_id": view["id"]}

    @app.get("/api/research/{run_id}/events")
    def run_events(
        run_id: str, request: Request, after: int = Query(default=0, ge=0)
    ) -> StreamingResponse:
        """The run's events, numbered: a reconnecting browser sends the last
        number it saw (``Last-Event-ID``) and misses nothing."""
        _run_or_404(run_id)
        with contextlib.suppress(ValueError):
            after = max(after, int(request.headers.get("last-event-id") or 0))

        def stream() -> Iterator[str]:
            for item in runs.follow(run_id, after, _SSE_HEARTBEAT_SECONDS):
                if item is None:
                    yield ": keep-alive\n\n"
                    continue
                number, event = item
                payload = json.dumps(event, default=str)
                yield f"id: {number}\nevent: progress\ndata: {payload}\n\n"
            try:
                view = runs.view(runs.get(run_id))
            except KeyError:  # taken off the list meanwhile
                view = {"id": run_id, "status": "stopped"}
            yield f"event: end\ndata: {json.dumps(view, default=str)}\n\n"

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def _find_project(name: str) -> Project:
        for project in list_projects(PROJECTS_DIR):
            if project.name == name:
                return project
        raise HTTPException(status_code=404, detail="Unknown project")

    def _project_text(name: str, filename: str, media_type: str) -> PlainTextResponse:
        path = _find_project(name).path / filename
        if not path.is_file():
            raise HTTPException(status_code=404, detail=f"No {filename} yet")
        return PlainTextResponse(
            path.read_text(encoding="utf-8"), media_type=media_type
        )

    @app.get("/api/projects")
    def projects() -> list[dict[str, Any]]:
        return [p.summary() for p in list_projects(PROJECTS_DIR)]

    @app.get("/api/projects/{name}/report")
    def project_report(name: str) -> PlainTextResponse:
        return _project_text(name, "report.md", "text/markdown")

    @app.get("/api/projects/{name}/log")
    def project_log(name: str) -> PlainTextResponse:
        return _project_text(name, "run.log", "text/plain")

    @app.get("/api/projects/{name}/result")
    def project_result(name: str) -> JSONResponse:
        path = _find_project(name).path / "result.json"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="No result yet")
        return JSONResponse(json.loads(path.read_text(encoding="utf-8")))

    @app.get("/api/projects/{name}/article")
    def project_article(name: str) -> PlainTextResponse:
        return _project_text(name, "article.md", "text/markdown")

    @app.get("/api/projects/{name}/skill")
    def project_skill(name: str) -> PlainTextResponse:
        return _project_text(name, "skill/SKILL.md", "text/markdown")

    def _brain_path(name: str | None) -> Path | None:
        if not name:
            return None
        if not _BRAIN_NAME.match(name):
            # Names only over HTTP, on every route: a path would let a client
            # read or write wherever the server user can.
            raise HTTPException(status_code=422, detail="invalid brain name")
        from researchkit.brains import resolve_brain

        try:
            return resolve_brain(name)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e

    @app.get("/api/brains")
    def list_shared_brains() -> list[dict[str, Any]]:
        """Named shared brains with run and note counts (PLAN B.6)."""
        from researchkit.brains import selectable

        return [info.to_dict() for info in selectable()]

    @app.post("/api/brains")
    def create_shared_brain(params: BrainIn) -> dict[str, Any]:
        """Create an empty named brain in advance."""
        from researchkit.brains import BrainkitMissingError, create_brain, describe

        try:
            path = create_brain(params.name)
        except BrainkitMissingError as e:
            raise HTTPException(status_code=503, detail=str(e)) from e
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        return describe(path, params.name).to_dict()

    @app.get("/api/brains/{name}")
    def shared_brain(name: str) -> JSONResponse:
        """A shared brain's map, same shape as a project's brain."""
        from researchkit.brain import brain_notes, read_brain_file

        brain_dir = _brain_path(name)
        assert brain_dir is not None
        index = read_brain_file(brain_dir, "index.md")
        if index is None:
            raise HTTPException(status_code=404, detail="No such brain")
        return JSONResponse({"index": index, "notes": brain_notes(brain_dir)})

    @app.get("/api/brains/{name}/note")
    def shared_brain_note(name: str, path: str) -> PlainTextResponse:
        """One file of a shared brain by brain-relative path."""
        from researchkit.brain import read_brain_file

        brain_dir = _brain_path(name)
        assert brain_dir is not None
        text = read_brain_file(brain_dir, path)
        if text is None:
            raise HTTPException(status_code=404, detail="No such note")
        return PlainTextResponse(text, media_type="text/markdown")

    @app.post("/api/brains/{name}/ingest")
    def ingest_into_shared_brain(
        name: str, params: BrainIngestIn
    ) -> list[dict[str, Any]]:
        """Attach earlier runs to a shared brain (re-adding is a no-op)."""
        from researchkit.brains import BrainkitMissingError, ingest_into

        brain_dir = _brain_path(name)
        assert brain_dir is not None
        reports = []
        for project_name in params.projects:
            project = _find_project(project_name)
            if not project.has_results:
                raise HTTPException(
                    status_code=409, detail=f"{project_name} has no results"
                )
            try:
                reports.append(ingest_into(brain_dir, project.path))
            except BrainkitMissingError as e:
                raise HTTPException(status_code=503, detail=str(e)) from e
        return reports

    @app.get("/api/projects/{name}/brain")
    def project_brain(name: str) -> JSONResponse:
        """The brain's map: its index page plus every note for navigation."""
        from researchkit.brain import brain_notes, read_brain_file

        brain_dir = _find_project(name).brain_dir
        index = read_brain_file(brain_dir, "index.md")
        if index is None:
            raise HTTPException(status_code=404, detail="No brain yet")
        return JSONResponse({"index": index, "notes": brain_notes(brain_dir)})

    @app.get("/api/projects/{name}/brain/note")
    def project_brain_note(name: str, path: str) -> PlainTextResponse:
        """One brain file by brain-relative path (index pages included)."""
        from researchkit.brain import read_brain_file

        text = read_brain_file(_find_project(name).brain_dir, path)
        if text is None:
            raise HTTPException(status_code=404, detail="No such note")
        return PlainTextResponse(text, media_type="text/markdown")

    @app.get("/api/projects/{name}/prompt")
    def project_prompt(name: str) -> PlainTextResponse:
        from researchkit.article_prompt import build_article_prompt

        project = _find_project(name)
        if not project.report_path.is_file():
            raise HTTPException(status_code=404, detail="Run the project first")
        return PlainTextResponse(build_article_prompt(project))

    @app.get("/api/projects/{name}/links")
    def project_links(name: str, mode: str = "loose") -> JSONResponse:
        from researchkit.link_analytics import analyze_project_links, load_link_result

        if mode not in ("strict", "loose"):
            raise HTTPException(status_code=422, detail="mode must be strict|loose")
        result = load_link_result(_find_project(name).path)
        if result is None:
            raise HTTPException(status_code=404, detail="No result yet")
        return JSONResponse(analyze_project_links(result, mode=mode))  # type: ignore[arg-type]

    @app.post("/api/improve-topic")
    def improve_topic(params: TopicIn) -> dict[str, str]:
        from researchkit.prompt_improver import PromptImprover

        return {"topic": PromptImprover().improve_topic(params.topic)}

    @app.post("/api/keywords")
    def generate_keywords(params: TopicIn) -> dict[str, list[str]]:
        from researchkit.prompt_improver import PromptImprover

        return {
            "keywords": PromptImprover().generate_keywords(
                params.topic, count=params.count
            )
        }

    @app.post("/api/config/preset")
    def set_preset(params: PresetIn) -> dict[str, Any]:
        manager = svc.config_manager
        if params.preset not in manager.get_preset_names():
            raise HTTPException(status_code=422, detail="Unknown preset")
        manager.set_active_preset(params.preset)
        return {
            "active_preset": manager.get_active_preset(),
            "presets": manager.get_preset_names(),
        }

    dist = _web_dist()
    if dist is not None:
        app.mount("/", StaticFiles(directory=dist, html=True), name="web")
    else:  # pragma: no cover - trivial fallback branch
        logger.info("No web/dist build found; serving API only")

        @app.get("/")
        def index() -> dict[str, str]:
            return {
                "service": "researchkit",
                "docs": "/api/docs",
                "hint": "build the web UI with: cd web && npm run build",
            }

    return app


def main() -> None:
    """Entry point for the ``researchkit-server`` console script."""
    import uvicorn

    nested = guard_no_nested_run()
    if nested is not None:
        raise SystemExit(nested)
    # Every project this server creates is tagged as web-started.
    os.environ.setdefault("RESEARCHKIT_ORIGIN", "web")
    host = os.getenv("RESEARCHKIT_HOST", "127.0.0.1")
    port = int(os.getenv("RESEARCHKIT_PORT", "8000"))
    loopback = host in {"127.0.0.1", "::1", "localhost"}
    if not loopback and not os.getenv("RESEARCHKIT_AUTH_TOKEN"):
        raise SystemExit(
            "Refusing to bind researchkit-server to a non-loopback host "
            "without auth: the API starts paid provider runs and serves "
            "stored reports. Set RESEARCHKIT_AUTH_TOKEN (clients send "
            "'Authorization: Bearer <token>') or keep RESEARCHKIT_HOST on "
            "127.0.0.1 behind a reverse proxy that handles auth."
        )
    # Behind a token the names a proxy uses are its business; a local server
    # answers to its own names only (a rebound DNS name is not one of them).
    names = frozenset({"localhost", "127.0.0.1", "::1", host})
    hosts = frozenset() if os.getenv("RESEARCHKIT_AUTH_TOKEN") else names
    uvicorn.run(
        create_app(allowed_hosts=hosts, keep_awake=True),
        host=host,
        port=port,
        # An open progress stream must not hold up Ctrl-C.
        timeout_graceful_shutdown=3,
    )
    # The runs are saved as interrupted and their CLIs are gone. What is left
    # are threads waiting for web answers nobody will read.
    logging.shutdown()
    os._exit(0)


if __name__ == "__main__":  # pragma: no cover
    main()
