"""Per-project brain: built from a run's pack, browsable without brainkit."""

from __future__ import annotations

import json
import sys
import types
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from researchkit.brain import brain_notes, build_brain, read_brain_file
from researchkit.project import Project, ProjectConfig


def _project(tmp_path: Path, *, with_results: bool = True) -> Project:
    folder = tmp_path / "20260705_test_topic"
    folder.mkdir(parents=True)
    if with_results:
        payload = {
            "topic": "test topic",
            "meta_summary": "## Summary\n\nA finding.",
            "provider_results": [],
        }
        (folder / "result.json").write_text(json.dumps(payload), encoding="utf-8")
        materials = folder / "materials"
        materials.mkdir()
        (materials / "001-a.md").write_text(
            '---\ntitle: "A page"\nurl: "https://a.test/page"\n---\n\n'
            "Page body about the finding.\n",
            encoding="utf-8",
        )
    return Project(
        path=folder,
        config=ProjectConfig(topic="test topic"),
        created_at=datetime(2026, 7, 5),
    )


def _fake_brainkit(monkeypatch: pytest.MonkeyPatch, *, fail: bool = False) -> None:
    """A stand-in brainkit that writes the layout the browser expects."""

    def ingest(project_dir: Path, brain_dir: Path, **_: Any) -> Any:
        if fail:
            raise RuntimeError("boom")
        topics = brain_dir / "notes" / "topics"
        sources = brain_dir / "notes" / "sources"
        topics.mkdir(parents=True)
        sources.mkdir(parents=True)
        (brain_dir / "index.md").write_text(
            "# Brain index\n\n* [test topic](notes/topics/t1.md)\n", encoding="utf-8"
        )
        (topics / "index.md").write_text("# topics\n", encoding="utf-8")
        (topics / "t1.md").write_text(
            '---\ntitle: "test topic"\ntype: "topic"\n---\n\nsee [[s1]]\n',
            encoding="utf-8",
        )
        (sources / "s1.md").write_text(
            '---\ntitle: "A page"\ntype: "source"\nurl: "https://a.test/page"\n---\n\nBody\n',
            encoding="utf-8",
        )
        return types.SimpleNamespace(source_notes=[sources / "s1.md"], report_notes=[])

    pkg = types.ModuleType("brainkit")
    mod = types.ModuleType("brainkit.brain")
    mod.ingest_research_project = ingest  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "brainkit", pkg)
    monkeypatch.setitem(sys.modules, "brainkit.brain", mod)


def test_build_brain_writes_a_browsable_brain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_brainkit(monkeypatch)
    project = _project(tmp_path)

    assert build_brain(project) == project.brain_dir
    assert project.summary()["has_brain"] is True

    notes = brain_notes(project.brain_dir)
    # index.md files are listings, not notes; frontmatter gives title/type/url.
    assert [n["path"] for n in notes] == ["notes/sources/s1.md", "notes/topics/t1.md"]
    assert notes[0] == {
        "path": "notes/sources/s1.md",
        "slug": "s1",
        "title": "A page",
        "type": "source",
        "url": "https://a.test/page",
    }
    assert read_brain_file(project.brain_dir, "index.md") is not None
    assert read_brain_file(project.brain_dir, "notes/topics/index.md") == "# topics\n"


def test_build_brain_is_a_bonus_never_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No results: nothing to ingest.
    assert build_brain(_project(tmp_path, with_results=False)) is None
    # brainkit missing: skipped quietly.
    monkeypatch.setitem(sys.modules, "brainkit", None)
    monkeypatch.setitem(sys.modules, "brainkit.brain", None)
    project = _project(tmp_path / "b")
    assert build_brain(project) is None
    # brainkit raising: logged, not raised.
    _fake_brainkit(monkeypatch, fail=True)
    assert build_brain(project) is None
    assert project.summary()["has_brain"] is False


def test_a_note_the_workspace_forgot_is_not_browsable(tmp_path: Path) -> None:
    """brainkit hides a forgotten note from every reader; so does this browser."""
    import json

    from researchkit.brain import forgotten

    ws = tmp_path / "ws"
    notes = ws / "brain" / "notes" / "records"
    notes.mkdir(parents=True)
    (ws / "brainkit.toml").write_text('[workspace]\nname = "acme"\n')
    (notes / "kept.md").write_text('---\ntitle: "Kept"\n---\n\nKept.\n')
    (notes / "file.md").write_text('---\ntitle: "Gone"\nslug: "gone"\n---\n\nGone.\n')
    (notes / "index.md").write_text("# records\n")
    brain = ws / "brain"
    assert {n["slug"] for n in brain_notes(brain)} == {"kept", "file"}

    def say(machine: str, rows: object) -> None:
        path = ws / "state" / machine / "forgotten.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows))

    say("laptop", {"gone": {"at": "2026-12-01T10:00:00+00:00", "forgotten": True}})
    say("broken", [1])
    say("odd", {"kept": 1})
    (ws / "state" / "junk").mkdir()
    (ws / "state" / "junk" / "forgotten.json").write_text("{nope")
    assert forgotten(brain) == {"gone"}
    assert [n["slug"] for n in brain_notes(brain)] == ["kept"]
    assert read_brain_file(brain, "notes/records/file.md") is None
    assert read_brain_file(brain, "notes/records/kept.md") is not None
    assert read_brain_file(brain, "notes/records/index.md") == "# records\n"
    (notes / "index.md").write_text(
        "# records\n- [Gone](file.md)\n- [Gone](gone.md)\n- [Kept](kept.md)\n"
    )
    assert read_brain_file(brain, "notes/records/index.md") == (
        "# records\n- [Gone](file.md)\n- [Kept](kept.md)\n"
    )
    (notes / "index.md").write_text("# records\n")
    # The latest word wins: the writer brought it back afterwards.
    say("mini", {"gone": {"at": "2026-12-02T10:00:00+00:00", "forgotten": False}})
    assert forgotten(brain) == frozenset()
    assert read_brain_file(brain, "notes/records/file.md") is not None
    assert forgotten(tmp_path / "bare" / "brain") == frozenset()
    # What brainkit keeps but does not show (earlier captures) is not browsable.
    kept = notes / ".captures" / "gone"
    kept.mkdir(parents=True)
    (kept / "abc123.md").write_text('---\ntitle: "Earlier"\n---\n\nEarlier text.\n')
    assert "abc123" not in {n["slug"] for n in brain_notes(brain)}
    assert read_brain_file(brain, "notes/records/.captures/gone/abc123.md") is None


def test_read_brain_file_stays_inside_the_brain(tmp_path: Path) -> None:
    brain = tmp_path / "brain"
    (brain / "notes").mkdir(parents=True)
    (tmp_path / "secret.md").write_text("nope", encoding="utf-8")
    (brain / "notes" / "n.txt").write_text("x", encoding="utf-8")
    (brain / "notes" / "plain.md").write_text("no frontmatter\n", encoding="utf-8")

    assert read_brain_file(brain, "../secret.md") is None
    assert read_brain_file(brain, "notes/n.txt") is None
    assert read_brain_file(brain, "missing.md") is None
    assert brain_notes(tmp_path / "nobrain") == []
    # A note without frontmatter still lists, by filename and directory.
    assert brain_notes(brain) == [
        {
            "path": "notes/plain.md",
            "slug": "plain",
            "title": "plain",
            "type": "notes",
            "url": "",
        }
    ]


def test_real_brainkit_ingests_the_pack(tmp_path: Path) -> None:
    """Integration: the real brainkit, when installed, yields topic + source notes."""
    pytest.importorskip("brainkit.brain")
    project = _project(tmp_path)
    assert build_brain(project) == project.brain_dir
    types_seen = {n["type"] for n in brain_notes(project.brain_dir)}
    assert {"topic", "source"} <= types_seen
