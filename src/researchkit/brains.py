"""Shared brains: one brainkit brain fed by many research runs (PLAN §4b).

A brain is a first-class, named target, independent of any run. Create one
in advance (``researchkit brain create``), point any number of runs at it
(``--brain <name>``, the web UI's brain picker, the API and MCP), attach
earlier runs later (``researchkit brain add``), and let a new run start from
what the brain already knows (:func:`prior_knowledge`).

A named brain is a brainkit workspace where brainkit keeps them: the bundle
is ``~/brains/<name>/brain``, and the name is in brainkit's registry
(``~/.config/brainkit/workspaces.toml``).

brainkit already does the hard part: ingest is idempotent, a source cited by
several runs gets one note with a ``corroboration`` count, and a single-writer
OS lock guards the tree. Its lock raises instead of waiting, and is
re-entrant within a process, so this module serializes ingests per brain
in-process and retries across processes with a bounded backoff.
"""

from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from researchkit.safe_io import sleep_unless_cancelled

BRAINS_DIR_ENV = "RESEARCHKIT_BRAINS_DIR"
_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_INGEST_WAIT_S = 600.0  # another process ingesting: wait this long at most
_locks: dict[Path, threading.Lock] = {}
_locks_guard = threading.Lock()


class BrainkitMissingError(RuntimeError):
    """brainkit is an optional dependency; shared brains need it installed."""


def _brainkit() -> Any:
    try:
        import brainkit.brain as brainkit_brain
    except ImportError as e:
        raise BrainkitMissingError(
            "shared brains need brainkit in this environment "
            "(uv pip install -e ../brainkit, or pip install brainkit)"
        ) from e
    return brainkit_brain


def brains_root() -> Path:
    """Where new named brains go: ``$RESEARCHKIT_BRAINS_DIR`` or ``~/brains``,
    brainkit's own default."""
    override = os.environ.get(BRAINS_DIR_ENV)
    return Path(override).expanduser() if override else Path.home() / "brains"


def _bare_brains() -> dict[str, Path]:
    """Named brains from before they were workspaces: plain bundles, by name.

    They keep working where they are. To move one: ``mkdir ~/brains/NAME``,
    move the bundle to ``~/brains/NAME/brain``, then ``brainkit setup NAME``
    (it adopts a ``brain/`` untouched).
    """
    root = (
        brains_root()
        if os.environ.get(BRAINS_DIR_ENV)
        else Path.home() / ".researchkit" / "brains"
    )
    if not root.is_dir():
        return {}
    return {p.name: p for p in sorted(root.iterdir()) if (p / "index.md").is_file()}


def _workspaces() -> Any:
    """brainkit's workspace module, or None on a brainkit that predates it.

    A *workspace* (brainkit >= 0.5) is a project folder holding
    ``brainkit.toml`` with the OKF bundle inside it. brainkit owns that
    registry and layout; researchkit only asks where the bundle is.
    """
    try:
        import brainkit.workspace as workspace
    except ImportError:
        return None
    return workspace


def _workspace_bundle(root: Path) -> Path | None:
    """The bundle of the brainkit workspace rooted at ``root``, if it is one."""
    workspace = _workspaces()
    if workspace is None or not (root / "brainkit.toml").is_file():
        return None
    return Path(workspace.load(root).bundle)


def resolve_brain(ref: str) -> Path:
    """A brain by name or by path; always the OKF bundle directory.

    A path may be a bundle (``./brain``) or a brainkit workspace root (a
    folder holding ``brainkit.toml``), which resolves to the bundle inside it.
    A name is looked up in brainkit's workspace registry and among the plain
    bundles researchkit used to make; one that is in both is refused, because
    guessing would send a run into the wrong brain. A new name is where its
    workspace will be made (:func:`create_brain`, or the first ingest).
    """
    ref = ref.strip()
    if not ref:
        raise ValueError("empty brain reference")
    if "/" in ref or ref.startswith((".", "~")):
        path = Path(ref).expanduser().resolve()
        return _workspace_bundle(path) or path
    if not _NAME.match(ref):
        raise ValueError(
            f"invalid brain name {ref!r}: lowercase letters, digits, '.', '_' or '-' "
            "(or pass a path)"
        )
    bare = _bare_brains().get(ref)
    workspace = _workspaces()
    registered = workspace.load_registry().get(ref) if workspace is not None else None
    if registered is not None:
        if bare is not None:
            raise ValueError(
                f"{ref!r} names both a brainkit workspace ({registered}) and a "
                f"researchkit brain ({bare}); pass the one you mean as a path"
            )
        return _workspace_bundle(Path(registered)) or Path(registered)
    return bare or brains_root() / ref / "brain"


def _ensure(bundle: Path) -> None:
    """Make ``bundle`` exist: a new named brain as a brainkit workspace, any
    other path as a plain bundle."""
    root = bundle.parent
    named = bundle.name == "brain" and root.parent == brains_root()
    if named and not (root / "brainkit.toml").is_file():
        try:
            from brainkit import onboard
        except ImportError as e:
            raise BrainkitMissingError("named brains need brainkit 0.6 or newer") from e
        # No timer: a scheduler on this machine is the owner's to install
        # (`brainkit setup NAME` does it).
        onboard.setup(name=root.name, directory=root, timer=False)
    bundle.mkdir(parents=True, exist_ok=True)


def create_brain(ref: str) -> Path:
    """Create an empty brain ready for ingest and queries (idempotent)."""
    path = resolve_brain(ref)
    _ensure(path)
    _brainkit().build_index(path)
    return path


@dataclass(frozen=True)
class BrainInfo:
    """One brain in the registry, as listed by the CLI, API and UI."""

    name: str
    path: Path
    notes: int
    runs: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": str(self.path),
            "notes": self.notes,
            "runs": self.runs,
        }


def _runs_ingested(brain: Path) -> int:
    """Distinct research runs in brainkit's journal (``* **Ingest**: `<run>` — …``)."""
    log = brain / "log.md"
    if not log.is_file():
        return 0
    return len(set(re.findall(r"\*\*Ingest\*\*: `([^`]+)`", log.read_text("utf-8"))))


def describe(path: Path, name: str | None = None) -> BrainInfo:
    notes = (
        sum(1 for _ in (path / "notes").rglob("*.md"))
        if (path / "notes").is_dir()
        else 0
    )
    return BrainInfo(
        name=name or path.name, path=path, notes=notes, runs=_runs_ingested(path)
    )


def list_brains() -> list[BrainInfo]:
    """Every brain a run can be pointed at by name.

    The brainkit workspaces registered on this machine (their bundles), plus
    the plain bundles researchkit used to make.
    """
    found = {name: describe(path) for name, path in _bare_brains().items()}
    workspace = _workspaces()
    for name, ws_root in (workspace.load_registry() if workspace else {}).items():
        try:
            bundle = _workspace_bundle(Path(ws_root))
        except ValueError:  # an unreadable profile: not something to feed
            continue
        if bundle is not None and name not in found:
            found[name] = describe(bundle, name)
    return [found[name] for name in sorted(found)]


def selectable() -> list[BrainInfo]:
    """The brains a picker may offer: those a NAME alone resolves to. A name
    that exists both as a workspace and as a researchkit brain is refused by
    :func:`resolve_brain`, so offering it would offer an error."""
    offered: list[BrainInfo] = []
    for info in list_brains():
        try:
            resolve_brain(info.name)
        except ValueError:
            continue
        offered.append(info)
    return offered


def _lock_for(brain: Path) -> threading.Lock:
    key = brain.resolve()
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def _count(value: Any) -> int:
    """brainkit reports counts as ints or as lists, depending on the field."""
    if isinstance(value, int):
        return value
    try:
        return len(value)
    except TypeError:
        return 0


def ingest_into(brain: Path, project_dir: Path) -> dict[str, Any]:
    """Ingest one finished project into ``brain``, safely under concurrency.

    Serialized per brain inside this process; across processes, brainkit's
    ``WriterBusyError`` is retried with backoff for up to ten minutes.
    Re-ingesting the same run is a no-op (brainkit guarantee).

    When the brain is a brainkit workspace's and this machine is not its
    writer, brainkit does not write the bundle here: it copies the pack into
    the workspace inbox for the writer to ingest, and the result says
    ``"queued": True`` (with ``"queued_at"``, the copy's path).
    """
    bk = _brainkit()
    deadline = time.monotonic() + _INGEST_WAIT_S
    delay = 1.0
    with _lock_for(brain):
        _ensure(brain)
        while True:
            try:
                report = bk.ingest_research_project(project_dir.resolve(), brain)
                break
            except bk.WriterBusyError:
                if time.monotonic() + delay > deadline:
                    raise
                sleep_unless_cancelled(delay)
                delay = min(delay * 2, 30.0)
    outcome: dict[str, Any] = {
        "project": project_dir.name,
        "brain": str(brain),
        "sources": _count(getattr(report, "source_notes", 0)),
        "skipped": _count(getattr(report, "skipped_sources", 0)),
        "pruned": _count(getattr(report, "pruned_sources", 0)),
    }
    if getattr(report, "queued", False):
        outcome["queued"] = True
        outcome["queued_at"] = str(report.topic_note)
    return outcome


def outcome_line(outcome: dict[str, Any]) -> str:
    """One line a person reads after an ingest: filed here, or handed over."""
    if outcome.get("queued"):
        return (
            f"Queued for the brain's writer: {outcome.get('queued_at')} "
            "(this machine mirrors that brain; `brainkit sync` sends it)"
        )
    return (
        f"Ingested into brain {outcome.get('brain')}: "
        f"{outcome.get('sources', 0)} source notes"
    )


@dataclass(frozen=True)
class PriorHit:
    """Something the brain already knows that bears on a new run's topic."""

    url: str
    title: str
    snippet: str
    published: str = ""


def prior_knowledge(brain: Path, topic: str, *, limit: int = 8) -> list[PriorHit]:
    """Source notes the brain already holds for ``topic`` (PLAN B.4).

    Only cited source notes come back (they carry a URL, so the new report
    can cite them); topic/report notes are summaries, and digest 11 says to
    seed from raw sources, never from distilled memory. An empty or missing
    brain returns nothing.
    """
    if not (brain / "index.md").is_file():
        return []
    try:
        hits, _coverage = _brainkit().context(
            brain, topic, limit=limit * 2, kind="source"
        )
    except (BrainkitMissingError, OSError, ValueError):
        return []
    out: list[PriorHit] = []
    for hit in hits:
        if hit.url and len(out) < limit:
            out.append(PriorHit(hit.url, hit.title, hit.snippet, hit.published))
    return out
