"""
Project management for Social Research.

A project is a folder containing:
- config.json: The research configuration
- result.json: The research results (after run)
- report.md: The formatted report (after run)
- run.log: The run log (after run)
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from researchkit.safe_io import (
    atomic_write_text,
    safe_join_within,
    safe_unlink_within,
    try_lock,
)
from researchkit.utils import slugify

logger = logging.getLogger(__name__)

PROJECTS_DIR = Path("projects")
CONFIG_FILENAME = "config.json"
RESULT_FILENAME = "result.json"
REPORT_FILENAME = "report.md"
LOG_FILENAME = "run.log"
USER_SOURCES_DIRNAME = "user_sources"
# Boost mode: a parent project nests its sub-projects under this directory and
# writes the opus-authored cross-cutting synthesis to SUPER_SUMMARY_FILENAME.
SUBPROJECTS_DIRNAME = "subprojects"
PARTIAL_DIRNAME = "partial"
LOCK_FILENAME = "run.lock"  # held (flock) while a run works on the project
COUNCIL_FILENAME = "council.json"  # boosted runs: written at the fan-out
SUPER_SUMMARY_FILENAME = "super_summary.md"
# Handoff artifacts written next to the report once the research is in:
# a publication-ready article, a single-file Agent Skill (skillskit layout,
# folder name == skill folder so `skills add <project>/skill` works), and a
# per-project brainkit brain built from materials/.
ARTICLE_FILENAME = "article.md"
SKILL_DIRNAME = "skill"
SKILL_FILENAME = "SKILL.md"
BRAIN_DIRNAME = "brain"


@dataclass
class UserUrlSource:
    """A user-supplied URL to be cited in the final article.

    ``filename`` names the extracted text archived under ``user_sources/``
    (a YouTube transcript, an article body). Empty when extraction failed or
    was skipped — the URL is still citable, just not readable.
    """

    url: str
    title: str | None = None
    note: str | None = None
    filename: str | None = None
    content_kind: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"url": self.url}
        if self.title:
            result["title"] = self.title
        if self.note:
            result["note"] = self.note
        if self.filename:
            result["filename"] = self.filename
        if self.content_kind:
            result["content_kind"] = self.content_kind
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UserUrlSource:
        return cls(
            url=data["url"],
            title=data.get("title"),
            note=data.get("note"),
            filename=data.get("filename"),
            content_kind=data.get("content_kind"),
        )


@dataclass
class UserFileSource:
    """A user-supplied document used as context for the final article only."""

    filename: str  # Relative to projects/<name>/user_sources/
    title: str | None = None
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"filename": self.filename}
        if self.title:
            result["title"] = self.title
        if self.note:
            result["note"] = self.note
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UserFileSource:
        # Persist only the basename so a hand-edited / shared config.json can't
        # smuggle a traversal path (e.g. "../../secret"). (Review S1.)
        return cls(
            filename=Path(str(data["filename"])).name,
            title=data.get("title"),
            note=data.get("note"),
        )


@dataclass
class ProjectConfig:
    """Research project configuration."""

    topic: str
    keywords: list[str] = field(
        default_factory=list
    )  # Search keywords to guide research
    days: int = 7
    providers: list[str] = field(
        default_factory=lambda: ["openai", "gemini", "grok", "perplexity"]
    )
    sources: list[str] = field(default_factory=lambda: ["social", "web"])
    include_raw: bool = True
    preset_name: str | None = None  # Model preset to use (None = active preset)
    site_research_enabled: bool = True  # Enable keyword-based site research
    # empty = all active connectors at run time (registry-driven)
    site_research_sites: list[str] = field(default_factory=list)
    # User-curated sources, included in final report/article only (not in research).
    user_url_sources: list[UserUrlSource] = field(default_factory=list)
    user_file_sources: list[UserFileSource] = field(default_factory=list)
    # Boost mode: set on sub-projects so a run knows it is one step of a larger,
    # parallel investigation (used to inject sibling-awareness into research prompts).
    parent_topic: str | None = None
    sibling_topics: list[str] = field(default_factory=list)
    # Provenance, stamped at creation: which surface started this run ("web",
    # "explore", "run", "mcp", or whatever RESEARCHKIT_ORIGIN says) and which
    # process did it. The PID is what ties a project back to a `researchkit
    # runs` entry, a run.log, and an OS process when a run misbehaves.
    origin: str = ""
    origin_pid: int = 0

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        result: dict[str, Any] = {
            "topic": self.topic,
            "keywords": self.keywords,
            "days": self.days,
            "providers": self.providers,
            "sources": self.sources,
            "include_raw": self.include_raw,
            "site_research_enabled": self.site_research_enabled,
            "site_research_sites": self.site_research_sites,
        }
        # Include preset_name if set
        if self.preset_name is not None:
            result["preset_name"] = self.preset_name
        # Boost/sub-project metadata, only when present (backward compatible).
        if self.parent_topic is not None:
            result["parent_topic"] = self.parent_topic
        if self.sibling_topics:
            result["sibling_topics"] = self.sibling_topics
        if self.origin:
            result["origin"] = self.origin
        if self.origin_pid:
            result["origin_pid"] = self.origin_pid
        # Only emit user-source fields when present, so old result.json
        # consumers and old configs are unaffected.
        if self.user_url_sources:
            result["user_url_sources"] = [s.to_dict() for s in self.user_url_sources]
        if self.user_file_sources:
            result["user_file_sources"] = [s.to_dict() for s in self.user_file_sources]
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ProjectConfig:
        """Create from dictionary."""
        return cls(
            topic=data["topic"],
            keywords=data.get("keywords", []),
            days=data.get("days", 7),
            providers=data.get("providers", ["openai", "gemini", "grok", "perplexity"]),
            sources=data.get("sources", ["social", "web"]),
            include_raw=data.get("include_raw", True),
            preset_name=data.get("preset_name"),
            site_research_enabled=data.get("site_research_enabled", True),
            site_research_sites=data.get("site_research_sites", []),
            user_url_sources=[
                UserUrlSource.from_dict(s) for s in data.get("user_url_sources", [])
            ],
            user_file_sources=[
                UserFileSource.from_dict(s) for s in data.get("user_file_sources", [])
            ],
            parent_topic=data.get("parent_topic"),
            sibling_topics=data.get("sibling_topics", []),
            # Absent on every project created before provenance existed; those
            # list as "unknown" rather than being hidden by an origin filter.
            origin=data.get("origin", ""),
            origin_pid=int(data.get("origin_pid", 0) or 0),
        )


_ENV_ORIGIN = "RESEARCHKIT_ORIGIN"
_UNKNOWN_ORIGIN = "unknown"


def current_origin() -> str:
    """Which surface is starting runs in this process.

    Entrypoints set ``RESEARCHKIT_ORIGIN`` once (the CLI uses the subcommand,
    so an ``explore`` run is tagged ``explore``); anything else can override it
    to label a batch — ``RESEARCHKIT_ORIGIN=nightly-cron researchkit ...``.
    """
    return (os.environ.get(_ENV_ORIGIN) or _UNKNOWN_ORIGIN).strip()[:40]


def stamp_origin(config: ProjectConfig) -> None:
    """Record who and what created this project, unless already stamped.

    Already-set values win so a sub-project keeps the origin it inherited from
    its boosted parent instead of being relabelled at creation time.
    """
    if not config.origin:
        config.origin = current_origin()
    if not config.origin_pid:
        config.origin_pid = os.getpid()


class ProjectBusyError(RuntimeError):
    """The project is being run already, here or in another process."""


@dataclass
class Project:
    """A research project with its folder and configuration."""

    path: Path
    config: ProjectConfig
    created_at: datetime

    @property
    def config_path(self) -> Path:
        return self.path / CONFIG_FILENAME

    @property
    def result_path(self) -> Path:
        return self.path / RESULT_FILENAME

    @property
    def report_path(self) -> Path:
        return self.path / REPORT_FILENAME

    @property
    def log_path(self) -> Path:
        return self.path / LOG_FILENAME

    @property
    def user_sources_dir(self) -> Path:
        return self.path / USER_SOURCES_DIRNAME

    @property
    def subprojects_dir(self) -> Path:
        return self.path / SUBPROJECTS_DIRNAME

    @property
    def super_summary_path(self) -> Path:
        return self.path / SUPER_SUMMARY_FILENAME

    @property
    def article_path(self) -> Path:
        return self.path / ARTICLE_FILENAME

    @property
    def skill_path(self) -> Path:
        return self.path / SKILL_DIRNAME / SKILL_FILENAME

    @property
    def brain_dir(self) -> Path:
        return self.path / BRAIN_DIRNAME

    def save_article(self, markdown: str | None) -> None:
        """Write article.md, or remove a stale one when this run made none."""
        if markdown:
            atomic_write_text(self.article_path, markdown)
        else:
            self.article_path.unlink(missing_ok=True)

    def save_skill(self, markdown: str | None) -> None:
        """Write skill/SKILL.md, or remove a stale one when this run made none."""
        if markdown:
            self.skill_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(self.skill_path, markdown)
        else:
            self.skill_path.unlink(missing_ok=True)

    @property
    def partial_dir(self) -> Path:
        """Per-provider results written as they land, before the run finishes."""
        return self.path / PARTIAL_DIRNAME

    def save_partial(self, provider: str, payload: dict[str, Any]) -> None:
        """Persist one provider's result the moment it arrives.

        A run that is killed (or crashes) between here and ``save_results`` used
        to lose every provider answer it had already paid for. Written
        atomically, so a kill mid-write cannot leave a half-parsed file.
        """
        self.partial_dir.mkdir(parents=True, exist_ok=True)
        target = safe_join_within(self.partial_dir, f"{slugify(provider)}.json")
        atomic_write_text(target, json.dumps(payload, indent=2))

    def load_partials(self) -> dict[str, dict[str, Any]]:
        """Return ``{provider: payload}`` for every readable partial result.

        An unreadable or truncated file is skipped, not fatal: the provider it
        belongs to is simply re-run.
        """
        if not self.partial_dir.is_dir():
            return {}
        out: dict[str, dict[str, Any]] = {}
        for path in sorted(self.partial_dir.glob("*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                out[payload["provider"]] = payload
            except (OSError, ValueError, KeyError) as e:
                logger.warning(f"Ignoring unreadable partial {path}: {e}")
        return out

    @property
    def _collected_path(self) -> Path:
        # A folder down: load_partials reads every *.json beside the providers.
        return self.partial_dir / "steps" / "collected.json"

    def save_collected(self, payload: dict[str, Any]) -> None:
        """Checkpoint after collecting: every answer, site result and the
        cross-source analysis, so a resume goes straight to the archive."""
        self._collected_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self._collected_path, json.dumps(payload))

    def load_collected(self) -> dict[str, Any] | None:
        """The checkpoint. A model pin changed since does not void it: the
        search it holds is finished and paid for."""
        try:
            data = json.loads(self._collected_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) and "provider_results" in data else None

    def save_council(self, council: dict[str, Any]) -> None:
        """Keep the council's decision from the moment the run fans out."""
        atomic_write_text(self.path / COUNCIL_FILENAME, json.dumps(council, indent=2))

    def load_council(self) -> dict[str, Any]:
        try:
            data = json.loads((self.path / COUNCIL_FILENAME).read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def clear_partials(self) -> None:
        """Drop the partial directory once the finished results supersede it."""
        shutil.rmtree(self.partial_dir, ignore_errors=True)

    @property
    def is_subproject(self) -> bool:
        """True when this project was spawned as a sub-query of a boosted run."""
        return self.config.parent_topic is not None

    def list_subprojects(self) -> list[Project]:
        """Load the sub-projects nested under this project (boost mode)."""
        if not self.subprojects_dir.exists():
            return []
        subs: list[Project] = []
        for folder in sorted(self.subprojects_dir.iterdir()):
            if folder.is_dir() and (folder / CONFIG_FILENAME).exists():
                try:
                    subs.append(load_project(folder))
                except Exception as e:
                    logger.warning(f"Failed to load sub-project {folder}: {e}")
        return subs

    def save_super_summary(self, markdown: str) -> None:
        """Save the cross-cutting super-summary markdown."""
        self.super_summary_path.write_text(markdown, encoding="utf-8")
        logger.info(f"Saved super-summary to {self.super_summary_path}")

    @property
    def name(self) -> str:
        return self.path.name

    def summary(self) -> dict[str, Any]:
        """Serializable listing entry (shared by the API and MCP servers)."""
        return {
            "name": self.name,
            "topic": self.config.topic,
            "days": self.config.days,
            "providers": list(self.config.providers),
            "created_at": self.created_at.isoformat(),
            "has_report": self.report_path.is_file(),
            # Traceability: where the run came from, which process ran it, the
            # models it resolved, and whether the pack was actually archived.
            "origin": self.config.origin or _UNKNOWN_ORIGIN,
            "origin_pid": self.config.origin_pid,
            "preset": self.config.preset_name or "",
            "has_materials": (self.path / "materials").is_dir(),
            "is_subproject": self.is_subproject,
            "has_article": self.article_path.is_file(),
            "has_skill": self.skill_path.is_file(),
            "has_brain": (self.brain_dir / "index.md").is_file(),
            "resumable": (resumable := self.resumable),
            "missing_parts": len(self.missing_parts),
            "is_running": resumable and self.is_running,
        }

    @contextmanager
    def exclusive(self) -> Iterator[None]:
        """Hold this project for one run. Two at once, from the web page and a
        terminal say, would pay twice and overwrite each other."""
        lock = try_lock(self.path / LOCK_FILENAME)
        if lock is None:
            raise ProjectBusyError(f"{self.name} is already running")
        try:
            yield
        finally:
            lock.close()

    @property
    def is_running(self) -> bool:
        """True while a run holds this project, in any process."""
        if not (self.path / LOCK_FILENAME).is_file():
            return False
        lock = try_lock(self.path / LOCK_FILENAME)
        if lock is None:
            return True
        lock.close()
        return False

    @property
    def missing_parts(self) -> list[Path]:
        """The folders of a boosted run's sub-projects that have no result."""
        if not self.subprojects_dir.is_dir():
            return []
        return [
            folder
            for folder in sorted(self.subprojects_dir.iterdir())
            if (folder / CONFIG_FILENAME).is_file()
            and not (folder / RESULT_FILENAME).is_file()
        ]

    @property
    def resumable(self) -> bool:
        """True when a run left work undone: no result, or parts without one."""
        return not self.has_results or bool(self.missing_parts)

    @property
    def has_results(self) -> bool:
        return self.result_path.exists()

    def add_user_url_source(self, source: UserUrlSource) -> bool:
        """
        Add a URL source. Returns False if a duplicate URL already exists.

        Duplicates are detected case-insensitively on the full URL string.
        """
        existing = {s.url.lower() for s in self.config.user_url_sources}
        if source.url.lower() in existing:
            return False
        self.config.user_url_sources.append(source)
        return True

    def add_user_file_source(
        self,
        src_path: Path,
        title: str | None = None,
        note: str | None = None,
    ) -> UserFileSource:
        """
        Copy a file into the project's user_sources/ directory and register it.

        On filename collision, append a numeric suffix to the stem.
        """
        import shutil

        if not src_path.exists() or not src_path.is_file():
            raise FileNotFoundError(f"User source file not found: {src_path}")

        self.user_sources_dir.mkdir(parents=True, exist_ok=True)

        target_name = src_path.name
        target = self.user_sources_dir / target_name
        n = 1
        while target.exists():
            target_name = f"{src_path.stem}_{n}{src_path.suffix}"
            target = self.user_sources_dir / target_name
            n += 1

        shutil.copy2(src_path, target)
        entry = UserFileSource(filename=target_name, title=title, note=note)
        self.config.user_file_sources.append(entry)
        return entry

    def remove_user_source(self, identifier: str) -> bool:
        """
        Remove a user URL or file source by URL, filename, or 1-based index.

        For file sources, also delete the copied file from user_sources/.
        Returns True if a removal occurred.
        """
        # Try 1-based index across the combined list (urls first, then files).
        # `isascii()` guard: str.isdigit() is True for unicode digits like "²"
        # that int() then rejects with ValueError. (Review project.py:277.)
        if identifier.isascii() and identifier.isdigit():
            idx = int(identifier)
            urls = self.config.user_url_sources
            files = self.config.user_file_sources
            combined = len(urls) + len(files)
            if 1 <= idx <= combined:
                if idx <= len(urls):
                    urls.pop(idx - 1)
                    return True
                file_idx = idx - len(urls) - 1
                removed = files.pop(file_idx)
                self._delete_user_file(removed.filename)
                return True

        # Match URL.
        for i, s in enumerate(self.config.user_url_sources):
            if s.url == identifier:
                self.config.user_url_sources.pop(i)
                return True

        # Match filename.
        for i, f in enumerate(self.config.user_file_sources):
            if f.filename == identifier:
                self.config.user_file_sources.pop(i)
                self._delete_user_file(f.filename)
                return True

        return False

    def _delete_user_file(self, filename: str) -> None:
        """Delete a copied user-source file, refusing any path outside user_sources/.

        ``filename`` originates from config.json, so a tampered/shared project
        could carry a traversal path; safe_unlink_within raises on those rather
        than deleting an out-of-tree file. (Review S1.)
        """
        try:
            safe_unlink_within(self.user_sources_dir, filename)
        except (OSError, ValueError) as e:
            logger.warning(
                f"Refusing/failed to delete user source file {filename!r}: {e}"
            )

    def save_config(self) -> None:
        """Save the configuration to config.json."""
        data = {
            "created_at": self.created_at.isoformat(),
            **self.config.to_dict(),
        }
        atomic_write_text(self.config_path, json.dumps(data, indent=2))
        logger.info(f"Saved config to {self.config_path}")

    @property
    def evidence_path(self) -> Path:
        return self.path / "evidence.md"

    @property
    def providers_path(self) -> Path:
        return self.path / "providers.md"

    @property
    def claims_path(self) -> Path:
        return self.path / "claims.jsonl"

    def save_publication(
        self,
        *,
        evidence_markdown: str | None,
        providers_markdown: str | None,
        claims: list[dict[str, Any]],
    ) -> None:
        """Write the report's appendices and claims table (PLAN 2.8, 2.9).

        Stale ones from an earlier run are removed when this run made none,
        and the materials manifest is sealed against the new claims (2.12).
        """
        for path, text in (
            (self.evidence_path, evidence_markdown),
            (self.providers_path, providers_markdown),
        ):
            if text:
                atomic_write_text(path, text)
            else:
                path.unlink(missing_ok=True)
        if claims:
            atomic_write_text(
                self.claims_path,
                "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in claims),
            )
        else:
            self.claims_path.unlink(missing_ok=True)
        # The claims exist now, so the archive manifest can be sealed (v2:
        # hashes, claims digest, complete). Before result.json, which stays
        # the run-complete marker written last.
        from researchkit.materials import finalize_manifest

        finalize_manifest(self.path)

    def save_results(self, result_json: dict[str, Any], report_markdown: str) -> None:
        """Save the report, then result.json LAST.

        result.json is the research pack's "run complete" marker (brainkit
        gates ingest on it), so it is published only after everything it
        describes is on disk. Both writes are atomic.
        """
        atomic_write_text(self.report_path, report_markdown)
        atomic_write_text(self.result_path, json.dumps(result_json, indent=2))
        logger.info(f"Saved results to {self.result_path}")
        logger.info(f"Saved report to {self.report_path}")

    def load_results(self) -> dict[str, Any] | None:
        """Load results if they exist."""
        if not self.result_path.exists():
            return None
        return json.loads(self.result_path.read_text(encoding="utf-8"))

    def load_report(self) -> str | None:
        """Load report if it exists."""
        if not self.report_path.exists():
            return None
        return self.report_path.read_text(encoding="utf-8")


def generate_project_name(topic: str, timestamp: datetime | None = None) -> str:
    """
    Generate a project folder name like: 20251229_143052_ai_agents

    Args:
        topic: The research topic
        timestamp: Optional timestamp (defaults to now)

    Returns:
        A folder name with timestamp and slugified topic
    """
    ts = timestamp or datetime.now()
    ts_str = ts.strftime("%Y%m%d_%H%M%S")
    topic_slug = slugify(topic, max_length=40).replace("-", "_")
    # A long topic truncated to the same 40-char slug in the same second
    # (batch runs sharing a prompt preamble) gave two different runs one
    # name, and a shared brain keys runs by name: the second ingest pruned
    # the first run's sources. A short hash of the full topic separates them;
    # short topics keep their exact, readable names.
    if len(slugify(topic, max_length=1000)) > 40:
        digest = hashlib.sha1(topic.encode("utf-8")).hexdigest()[:6]
        topic_slug = f"{topic_slug}_{digest}"
    return f"{ts_str}_{topic_slug}"


def _uniquify_dir(base: Path, name: str) -> Path:
    """Return ``base/name``, or ``base/name_2``, ``_3`` … if it already exists.

    Two runs of the same topic in the same second (realistic for agent/batch
    invocation, and more likely for non-ASCII topics that slugify to the same
    fallback) used to reuse one folder and clobber each other's results.
    (Review L19.)
    """
    candidate = base / name
    if not candidate.exists():
        return candidate
    for i in range(2, 1000):
        candidate = base / f"{name}_{i}"
        if not candidate.exists():
            return candidate
    raise RuntimeError(
        f"Could not find a free project folder for {name!r} under {base}"
    )


def create_project(
    config: ProjectConfig,
    projects_dir: Path = PROJECTS_DIR,
    timestamp: datetime | None = None,
) -> Project:
    """
    Create a new project folder with configuration.

    Args:
        config: The research configuration
        projects_dir: Base directory for projects (default: projects/)
        timestamp: Optional timestamp for folder name (defaults to now)

    Returns:
        The created Project
    """
    stamp_origin(config)
    ts = timestamp or datetime.now()
    folder_name = generate_project_name(config.topic, ts)
    projects_dir.mkdir(parents=True, exist_ok=True)
    project_path = _uniquify_dir(projects_dir, folder_name)

    # Create the project folder (unique name, so exist_ok is just belt-and-braces)
    project_path.mkdir(parents=True, exist_ok=True)

    project = Project(
        path=project_path,
        config=config,
        created_at=ts,
    )
    project.save_config()

    logger.info(f"Created project: {project_path}")
    return project


def create_subproject(
    parent: Project,
    config: ProjectConfig,
    index: int,
    timestamp: datetime | None = None,
) -> Project:
    """Create a sub-project nested under a parent project's subprojects/ dir.

    Sub-project folders are named ``sub_NN_<slug>`` (1-based, zero-padded) so they
    sort in decomposition order and stay grouped under the parent.

    Args:
        parent: The parent (boosted) project.
        config: The sub-project's research configuration.
        index: 1-based position among the sibling sub-queries.
        timestamp: Optional creation timestamp (defaults to now).
    """
    # A sub-query belongs to whatever started the parent: an explore run's
    # sub-projects read "explore", not the surface that happened to create them.
    if not config.origin:
        config.origin = parent.config.origin
    stamp_origin(config)
    ts = timestamp or datetime.now()
    slug = slugify(config.topic, max_length=40).replace("-", "_")
    folder_name = f"sub_{index:02d}_{slug}"
    parent.subprojects_dir.mkdir(parents=True, exist_ok=True)
    project_path = _uniquify_dir(parent.subprojects_dir, folder_name)
    project_path.mkdir(parents=True, exist_ok=True)

    project = Project(path=project_path, config=config, created_at=ts)
    project.save_config()
    logger.info(f"Created sub-project: {project_path}")
    return project


def load_project(project_path: Path) -> Project:
    """
    Load an existing project from its folder.

    Args:
        project_path: Path to the project folder

    Returns:
        The loaded Project

    Raises:
        FileNotFoundError: If the project or config doesn't exist
        ValueError: If the config is invalid
    """
    config_path = project_path / CONFIG_FILENAME

    if not project_path.exists():
        raise FileNotFoundError(f"Project folder not found: {project_path}")

    if not config_path.exists():
        raise FileNotFoundError(f"Config not found: {config_path}")

    data = json.loads(config_path.read_text(encoding="utf-8"))

    created_at_str = data.pop("created_at", None)
    if created_at_str:
        created_at = datetime.fromisoformat(created_at_str)
    else:
        # Fallback: parse from folder name
        folder_name = project_path.name
        try:
            ts_part = folder_name[:15]  # YYYYMMDD_HHMMSS
            created_at = datetime.strptime(ts_part, "%Y%m%d_%H%M%S")
        except ValueError:
            created_at = datetime.now()

    config = ProjectConfig.from_dict(data)

    return Project(
        path=project_path,
        config=config,
        created_at=created_at,
    )


def list_projects(projects_dir: Path = PROJECTS_DIR) -> list[Project]:
    """
    List all projects in the projects directory.

    Args:
        projects_dir: Base directory for projects

    Returns:
        List of projects, sorted by creation time (newest first)
    """
    if not projects_dir.exists():
        return []

    projects = []
    for folder in projects_dir.iterdir():
        if folder.is_dir() and (folder / CONFIG_FILENAME).exists():
            try:
                project = load_project(folder)
                projects.append(project)
            except Exception as e:
                logger.warning(f"Failed to load project {folder}: {e}")

    # Sort by created_at, newest first
    projects.sort(key=lambda p: p.created_at, reverse=True)
    return projects


def find_project(
    name_or_path: str, projects_dir: Path = PROJECTS_DIR
) -> Project | None:
    """
    Find a project by name or path.

    Args:
        name_or_path: Project folder name or full path
        projects_dir: Base directory for projects

    Returns:
        The project if found, None otherwise
    """
    # Try as full path first
    path = Path(name_or_path)
    if path.exists() and (path / CONFIG_FILENAME).exists():
        return load_project(path)

    # Try as name in projects_dir
    project_path = projects_dir / name_or_path
    if project_path.exists() and (project_path / CONFIG_FILENAME).exists():
        return load_project(project_path)

    return None
