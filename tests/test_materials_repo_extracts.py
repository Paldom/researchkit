"""Repo extracts join the materials manifest as files inside materials/."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from researchkit.materials import download_materials
from researchkit.project import Project, ProjectConfig


def test_repo_extract_is_copied_into_materials_and_listed(tmp_path: Path) -> None:
    folder = tmp_path / "20260705_repo_topic"
    (folder / "repos").mkdir(parents=True)
    extract = "---\nslug: o-r\nurl: https://github.com/o/r\nkind: repo_extract\n---\n\n# o-r\n"
    (folder / "repos" / "o-r.md").write_text(extract, encoding="utf-8")
    (folder / "result.json").write_text(
        json.dumps(
            {
                "topic": "repo topic",
                "provider_results": [],
                "repo_extracts": [
                    {
                        "url": "https://github.com/o/r",
                        "slug": "o-r",
                        "extract_file": "o-r.md",
                    },
                    {
                        "url": "https://github.com/o/gone",
                        "slug": "gone",
                        "extract_file": "gone.md",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    project = Project(
        path=folder,
        config=ProjectConfig(topic="repo topic"),
        created_at=datetime(2026, 7, 5),
    )

    manifest = download_materials(project, limit=5)

    rows = [e for e in manifest["entries"] if e.get("origin") == "repo_extract"]
    # The missing extract is skipped; the present one is copied in, so the
    # manifest never names a file outside materials/ (brainkit fails closed).
    assert [r["file"] for r in rows] == ["repo-o-r.md"]
    assert rows[0]["status"] == "fetched"
    assert (folder / "materials" / "repo-o-r.md").read_text(encoding="utf-8") == extract
    assert manifest["repo_extracts"] == 1


def test_extracts_finished_after_the_archive_join_its_manifest(tmp_path: Path) -> None:
    from researchkit.materials import record_repo_extracts

    (tmp_path / "repos").mkdir()
    (tmp_path / "materials").mkdir()
    (tmp_path / "repos" / "o-r.md").write_text(
        "---\nurl: x\n---\n# o-r\n", encoding="utf-8"
    )
    index = tmp_path / "materials" / "index.json"
    index.write_text(json.dumps({"entries": [{"url": "u", "status": "failed"}]}))

    extracts = [
        {"url": "https://github.com/o/r", "slug": "o/r", "extract_file": "o-r.md"}
    ]
    assert record_repo_extracts(tmp_path, extracts) == 1
    assert record_repo_extracts(tmp_path, extracts) == 1  # idempotent

    manifest = json.loads(index.read_text())
    assert [e.get("file") for e in manifest["entries"]] == [None, "repo-o-r.md"]
    assert manifest["repo_extracts"] == 1
    assert (tmp_path / "materials" / "repo-o-r.md").is_file()


def test_the_extract_takes_the_place_of_the_repos_web_page() -> None:
    from researchkit.materials import _with_repo_extracts

    page = {
        "url": "https://github.com/o/r/",
        "origin": "http",
        "file": "001-githubcom.md",
        "providers": ["grok"],
    }
    other = {"url": "https://github.com/o/r/issues/3", "origin": "http"}
    row = {"url": "https://github.com/o/r", "origin": "repo_extract", "file": "repo.md"}
    new = {"url": "https://github.com/o/new", "origin": "repo_extract"}
    merged = _with_repo_extracts([page, other], [row, new])
    # One entry per URL, in place, so a source keeps its number and providers.
    assert merged == [{**page, **row}, other, new]
    assert _with_repo_extracts(merged, [row, new]) == merged  # idempotent
    # A later pass that could not read the repo keeps what an earlier one did.
    assert _with_repo_extracts(merged, []) == merged
