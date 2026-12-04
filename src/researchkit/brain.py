"""Per-project brainkit brain: built from materials/, browsed by the web UI.

The compounding brain (``--ingest``) is the user's long-lived memory across
runs; this one is the run's own, written to ``<project>/brain/`` so the pack
ships with a queryable, navigable form of itself.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from researchkit.project import Project

logger = logging.getLogger(__name__)

_RESERVED = {"index.md", "log.md"}
_META_LINE = re.compile(r'^(title|type|url|slug):\s*"?(.*?)"?\s*$')


def build_brain(project: Project) -> Path | None:
    """Ingest the project's result.json + materials/ into ``<project>/brain/``.

    brainkit is a soft dependency: without it (or without results) there is no
    brain, and the run is not failed for it, since the report already exists.
    Idempotent: re-running after ``materials --refresh`` rewrites the notes. A
    boosted parent ingests its ``subprojects/`` recursively, so one call on the
    parent yields the brain over the whole study.
    """
    if not project.has_results:
        return None
    try:
        from brainkit.brain import ingest_research_project
    except ImportError:
        logger.info("brainkit not installed; skipping the per-project brain")
        return None
    try:
        report = ingest_research_project(
            project.path.resolve(), project.brain_dir.resolve()
        )
    except Exception as e:  # a brain is a bonus, never the run's failure
        logger.warning(f"Brain build failed for {project.name}: {e}")
        return None
    logger.info(
        f"Brain built: {len(report.source_notes)} source note(s), "
        f"{len(report.report_notes)} report note(s) in {project.brain_dir}",
        extra={"stage": "brain_done"},
    )
    return project.brain_dir


def brain_notes(brain_dir: Path) -> list[dict[str, Any]]:
    """Every note in the brain (brain-relative path, slug, title, type, url).

    Frontmatter is read with a regex rather than by importing brainkit, so a
    brain stays browsable on a machine without brainkit installed.
    """
    notes_dir = brain_dir / "notes"
    if not notes_dir.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    hidden = forgotten(brain_dir)
    for path in sorted(notes_dir.rglob("*.md")):
        if path.name in _RESERVED or _in_dot_folder(path, brain_dir):
            continue
        meta = _frontmatter(path)
        if (meta.get("slug") or path.stem) in hidden:
            continue
        entries.append(
            {
                "path": path.relative_to(brain_dir).as_posix(),
                "slug": path.stem,
                "title": meta.get("title") or path.stem,
                "type": meta.get("type") or path.parent.name,
                "url": meta.get("url", ""),
            }
        )
    return entries


def _in_dot_folder(path: Path, brain_dir: Path) -> bool:
    """Dot-folders hold what brainkit keeps but does not show (earlier captures
    of a source, machine state): they are not notes, and not browsable."""
    return any(part.startswith(".") for part in path.relative_to(brain_dir).parts[:-1])


def forgotten(brain_dir: Path) -> frozenset[str]:
    """Note ids the owner of a brainkit workspace asked it to forget.

    brainkit hides them from every reader; this browser reads the files
    directly, so it has to honour the same list (each machine's
    ``state/<machine>/forgotten.json`` in the workspace around the brain; the
    latest word on an id wins). Read without importing brainkit, like the
    rest of this module. A brain outside a workspace forgets nothing.
    """
    here = brain_dir.resolve()
    root = next(
        (
            p
            for p in (here.parent, *here.parent.parents)
            if (p / "brainkit.toml").is_file()
        ),
        None,
    )
    if root is None:
        return frozenset()
    latest: dict[str, tuple[str, bool]] = {}
    for path in sorted(root.glob("state/*/forgotten.json")):
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for slug, row in rows.items() if isinstance(rows, dict) else ():
            if not isinstance(row, dict):
                continue
            said = (str(row.get("at") or ""), row.get("forgotten") is not False)
            if slug not in latest or said[0] >= latest[slug][0]:
                latest[slug] = said
    return frozenset(slug for slug, (_at, gone) in latest.items() if gone)


def _frontmatter(path: Path) -> dict[str, str]:
    meta: dict[str, str] = {}
    with path.open(encoding="utf-8") as fh:
        if fh.readline().strip() != "---":
            return meta
        for line in fh:
            if line.strip() == "---":
                break
            m = _META_LINE.match(line.strip())
            if m:
                meta[m.group(1)] = m.group(2)
    return meta


def read_brain_file(brain_dir: Path, relative: str) -> str | None:
    """A markdown file inside the brain by brain-relative path.

    ``None`` when the path escapes the brain, is not markdown, or is missing:
    the web API exposes this, so the brain directory is the trust boundary.
    """
    root = brain_dir.resolve()
    target = (root / relative).resolve()
    if not target.is_relative_to(root) or target.suffix != ".md":
        return None
    if not target.is_file() or _in_dot_folder(target, root):
        return None
    hidden = forgotten(brain_dir)
    if target.name not in _RESERVED:
        slug = _frontmatter(target).get("slug") or target.stem
        if slug in hidden:
            return None  # the owner asked the brain to forget this note
        return target.read_text(encoding="utf-8")
    # An index is a file the brain's writer rebuilds: on another machine it
    # may still list a note that was forgotten since. Its line is left out.
    text = target.read_text(encoding="utf-8")
    if not hidden:
        return text
    kept = [
        line
        for line in text.splitlines(keepends=True)
        if not any(f"/{slug}.md)" in line or f"({slug}.md)" in line for slug in hidden)
    ]
    return "".join(kept)
