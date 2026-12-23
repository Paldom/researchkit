"""Shared brains: many runs, one brain (PLAN §4b)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("brainkit.brain")

from researchkit import brains


def _run(root: Path, name: str, url: str, text: str) -> Path:
    d = root / name
    (d / "materials").mkdir(parents=True)
    (d / "materials" / "001-a.md").write_text(
        f"---\nurl: {url}\ntitle: Page {name}\ncontent_digest: x\n---\n\n{text}\n"
    )
    (d / "materials" / "index.json").write_text(
        json.dumps(
            {
                "entries": [
                    {
                        "url": url,
                        "status": "fetched",
                        "file": "001-a.md",
                        "origin": "http",
                    }
                ],
                "fetched": 1,
                "total_cited": 1,
            }
        )
    )
    (d / "result.json").write_text(
        json.dumps(
            {
                "topic": f"topic {name}",
                "days": 7,
                "meta_summary": f"## Findings\n{text}",
                "provider_results": [
                    {
                        "provider": "grok",
                        "model": "m",
                        "raw_text": text,
                        "sources": [{"url": url}],
                    }
                ],
            }
        )
    )
    return d


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(brains.BRAINS_DIR_ENV, str(tmp_path / "brains"))
    return tmp_path


def test_create_list_and_feed_two_runs(root: Path) -> None:
    brain = brains.create_brain("team")
    # A workspace where brainkit keeps them, in brainkit's registry.
    assert brain == root / "brains" / "team" / "brain"
    assert (brain.parent / "brainkit.toml").is_file()
    assert (brain / "index.md").is_file()
    assert brains.create_brain("team") == brain == brains.resolve_brain("team")
    a = _run(
        root,
        "20261021_000001_a",
        "https://a.example/x",
        "Prompt injection containment holds.",
    )
    b = _run(
        root,
        "20261021_000002_b",
        "https://b.example/y",
        "Kimi headless runs shell commands.",
    )
    brains.ingest_into(brain, a)
    brains.ingest_into(brain, b)
    again = brains.ingest_into(brain, a)  # re-adding is a no-op
    assert again["pruned"] == 0
    [info] = brains.list_brains()
    assert info.name == "team" and info.runs == 2 and info.notes >= 2


def test_prior_knowledge_returns_citable_sources(root: Path) -> None:
    brain = brains.create_brain("team")
    brains.ingest_into(
        brain,
        _run(
            root,
            "20261021_000003_c",
            "https://c.example/z",
            "Kimi headless runs shell commands by default.",
        ),
    )
    hits = brains.prior_knowledge(brain, "kimi headless shell")
    assert hits and hits[0].url == "https://c.example/z"
    assert brains.prior_knowledge(root / "missing", "x") == []


def test_the_first_run_fed_to_a_new_name_makes_its_workspace(root: Path) -> None:
    brain = brains.resolve_brain("fresh")
    assert not brain.parent.exists()  # looking a name up creates nothing
    run = _run(root, "20261224_000001_f", "https://f.example/x", "Fresh brains.")
    assert brains.ingest_into(brain, run)["sources"] == 1
    assert (brain.parent / "brainkit.toml").is_file()
    assert [(i.name, i.path) for i in brains.list_brains()] == [("fresh", brain)]


def test_the_default_place_is_brainkits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from brainkit import onboard

    monkeypatch.delenv(brains.BRAINS_DIR_ENV, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert brains.brains_root() == tmp_path / onboard.HOME_DIRNAME
    # A plain bundle from before the move still answers to its name.
    old = tmp_path / ".researchkit" / "brains" / "old"
    old.mkdir(parents=True)
    (old / "index.md").write_text("# old\n")
    assert brains.resolve_brain("old") == old
    assert [info.path for info in brains.list_brains()] == [old]


def test_names_and_paths(root: Path) -> None:
    assert brains.resolve_brain("team") == brains.brains_root() / "team" / "brain"
    assert brains.resolve_brain("./local-brain").name == "local-brain"
    with pytest.raises(ValueError):
        brains.resolve_brain("Bad Name!")


def test_prior_sources_are_numbered_and_marked(root: Path) -> None:
    from researchkit.evidence import load_evidence

    ev = load_evidence(
        None, {}, prior=[("https://c.example/z", "Old page", "known text")]
    )
    [src] = ev.sources
    assert src.status == "brain" and src.archived and "(earlier research)" in src.title
    assert ev.passages[0].text == "known text"


# --- brainkit workspaces (brainkit >= 0.5) -----------------------------------


@pytest.fixture
def workspace(root: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A brainkit workspace registered as ``proj`` on a machine named ``box``."""
    wsp = pytest.importorskip("brainkit.workspace")
    monkeypatch.setenv("BRAINKIT_CONFIG_DIR", str(root / "brainkit-config"))
    monkeypatch.setenv("BRAINKIT_MACHINE", "box")
    monkeypatch.delenv("BRAINKIT_WORKSPACE", raising=False)
    ws, _ = wsp.init(root / "proj-ws", name="proj")
    return ws


def test_a_workspace_resolves_to_its_bundle_by_name_and_by_path(workspace: Any) -> None:
    assert brains.resolve_brain("proj") == workspace.bundle
    assert brains.resolve_brain(str(workspace.root)) == workspace.bundle
    assert brains.resolve_brain(str(workspace.bundle)) == workspace.bundle
    [info] = brains.list_brains()
    assert info.name == "proj" and info.path == workspace.bundle


def test_a_name_in_both_registries_is_refused(workspace: Any) -> None:
    brains.create_brain("team")
    bare = brains.brains_root() / "proj"
    bare.mkdir()
    (bare / "index.md").write_text("# proj\n")
    with pytest.raises(ValueError, match="names both a brainkit workspace"):
        brains.resolve_brain("proj")
    assert [info.name for info in brains.list_brains()] == ["proj", "team"]
    # A picker offers only what a name alone can reach.
    assert [info.name for info in brains.selectable()] == ["team"]


def test_a_run_fed_to_a_workspace_is_kept_as_bronze(root: Path, workspace: Any) -> None:
    run = _run(
        root, "20261130_000001_ws", "https://w.example/a", "Workspaces hold packs."
    )
    outcome = brains.ingest_into(brains.resolve_brain("proj"), run)
    assert outcome["sources"] == 1 and "queued" not in outcome
    assert (workspace.root / "raw" / "research" / run.name / "result.json").is_file()
    assert brains.outcome_line(outcome).startswith("Ingested into brain")
    hits = brains.prior_knowledge(workspace.bundle, "workspaces hold packs")
    assert hits and hits[0].url == "https://w.example/a"


def test_on_a_mirror_the_run_is_queued_for_the_writer(
    root: Path,
    workspace: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BRAINKIT_MACHINE", "laptop")  # not the workspace's writer
    run = _run(
        root, "20261130_000002_ws", "https://w.example/b", "Mirrors queue packs."
    )
    outcome = brains.ingest_into(brains.resolve_brain("proj"), run)
    assert outcome["queued"] is True and outcome["sources"] == 0
    queued = Path(outcome["queued_at"])
    assert queued.parent == workspace.root / "inbox" / "laptop"
    assert queued.name.startswith(f"pack-{run.name}")  # brainkit 0.8 adds a hash
    assert (queued / "batch.json").is_file()
    assert not (workspace.bundle / "notes" / "topics").exists()
    assert "Queued for the brain's writer" in brains.outcome_line(outcome)


def test_a_broken_workspace_profile_is_reported_not_listed(workspace: Any) -> None:
    (workspace.root / "brainkit.toml").write_text("not = = toml")
    with pytest.raises(ValueError, match="not valid TOML"):
        brains.resolve_brain("proj")
    assert brains.list_brains() == []
