"""Lessons read from the code of cited repositories (repo_lessons.py)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

import researchkit.repo_lessons as rl
import researchkit.repos as repos_mod
from researchkit.failures import exhausted_reason

URL = "https://github.com/o/widget"
ANSWER = {
    "what": "Widget is a parser for x.",
    "how": "A CLI calls core.",
    "lessons": [
        {"lesson": "Rank every parse, see items[0].", "files": ["src/core.py:12"]},
        {
            "lesson": "Read at [https://evil.example/x](https://evil.example/x).",
            "files": ["/README.md", "missing.py"],
        },
        {"lesson": "Invented.", "files": ["nowhere.py", "../outside.py"]},
    ],
}


def _tree(root: Path) -> Path:
    tree = root / "clone"
    (tree / "src").mkdir(parents=True)
    (tree / "src" / "core.py").write_text("def parse(): ...")
    (tree / "README.md").write_text("# widget")
    (root / "outside.py").write_text("SECRET = 1")
    return tree


def _reader(
    monkeypatch: pytest.MonkeyPatch, stdout: str, code: int = 0
) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        calls.append({"cmd": cmd, **kw})
        return subprocess.CompletedProcess(cmd, code, stdout=stdout, stderr="")

    monkeypatch.setattr(rl, "run_subprocess", fake)
    return calls


def test_the_reader_is_locked_into_the_clone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _reader(monkeypatch, json.dumps({"structured_output": ANSWER}))
    tree = _tree(tmp_path)
    assert rl.study_repo(tree, "o/widget", topic="parsing", model="m")
    [call] = calls
    cmd = call["cmd"]
    flag = lambda name: cmd[cmd.index(name) + 1]  # noqa: E731
    assert call["cwd"] == str(tree)
    assert flag("--tools") == "Read,Glob,Grep"  # nothing that writes, runs or sends
    assert flag("--permission-mode") == "dontAsk"  # outside the clone: denied
    assert flag("--setting-sources") == ""  # the clone's .claude/ is not loaded
    assert "--strict-mcp-config" in cmd and "bypassPermissions" not in cmd
    assert "ANTHROPIC_API_KEY" not in call["env"]


def test_lessons_keep_only_files_that_exist_and_cannot_pose_as_citations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _reader(monkeypatch, json.dumps({"structured_output": ANSWER}))
    study = rl.study_repo(_tree(tmp_path), "o/widget", topic="t", model="m")
    assert study is not None
    assert [row["files"] for row in study["lessons"]] == [
        ["src/core.py"],
        ["README.md"],
    ]
    text = " ".join(row["lesson"] for row in study["lessons"])
    assert "items(0)" in text  # "[0]" would have been read as source 0
    assert "https://" not in text and "](" not in text


def test_a_failed_reader_costs_nothing_and_a_quota_hit_stops_the_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = _tree(tmp_path)
    _reader(monkeypatch, "not json")
    assert rl.study_repo(tree, "o/widget", topic="t", model="m") is None
    limit = {"is_error": True, "result": "You've hit your weekly limit"}
    calls = _reader(monkeypatch, json.dumps(limit), code=1)
    assert rl.study_repo(tree, "o/widget", topic="t", model="m") is None
    assert exhausted_reason("claude")
    assert rl.study_repo(tree, "o/widget", topic="t", model="m") is None
    assert len(calls) == 1


def _row(slug: str, *lessons: str) -> dict[str, Any]:
    return {
        "slug": slug,
        "url": f"https://github.com/{slug}",
        "what": f"{slug} is a tool.",
        "how": "",
        "lessons": [{"lesson": text, "files": ["a.py"]} for text in lessons],
    }


def test_the_section_cites_each_repository_and_points_at_the_rest() -> None:
    rows = [_row("o/a", "One.", "Two.", "Three."), _row("o/b"), _row("o/c", "Four.")]
    text = rl.lessons_markdown(rows, numbers={"https://github.com/o/a": 7}, top=2)
    assert text.startswith("## Lessons from the code")
    assert "### o/a\n\no/a is a tool [7]." in text
    assert "- One (`a.py`) [7]." in text and "Three" not in text
    assert "[lessons.md](lessons.md)" in text
    assert "### [o/c](https://github.com/o/c)" in text  # not a numbered source
    assert "nothing to add on this topic: o/b." in text
    full = rl.lessons_markdown(rows)
    assert "Three" in full and "lessons.md" not in full
    assert rl.lessons_markdown([]) == ""


def test_lessons_reach_the_page_the_card_and_the_saved_bank(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(repos_mod.shutil, "which", lambda b: "/usr/bin/git")

    def clone(url: str, dest: Path, **kw: Any) -> None:
        dest.mkdir()
        (dest / "README.md").write_text("Widget turns x into y. " * 10)

    monkeypatch.setattr(repos_mod, "_clone", clone)
    seen: list[bool] = []

    def study(tree: Path, slug: str, left: float) -> dict[str, Any] | None:
        seen.append((tree / "README.md").is_file() and left > 0)
        return None if slug == "o/dull" else _row(slug, "Rank every parse.")

    result = {
        "provider_results": [
            {"sources": [{"url": URL}, {"url": "https://github.com/o/dull"}]}
        ]
    }
    repos = repos_mod.extract_repos_for_run(tmp_path, result, study=study)
    assert seen == [True, True]  # read while the clone was there
    assert [r.slug for r in repos] == ["o/widget", "o/dull"] and all(
        r.deleted for r in repos
    )
    page = (tmp_path / "repos" / "o-widget.md").read_text()
    assert "- Rank every parse (`a.py`)." in page and "Widget turns x into y" in page
    assert "lesson: Rank every parse." in repos_mod.render_repo_card(repos[0])
    assert [r["slug"] for r in rl.load_lessons(tmp_path)] == ["o/widget"]
    # A boosted run's parent: one row per repository, with every sub-run's lessons.
    [merged] = rl.load_lessons(tmp_path, tmp_path)
    assert len(merged["lessons"]) == 2


def test_the_parent_report_keeps_the_section_ahead_of_its_references() -> None:
    from researchkit.service import _before_references

    report = "## Finding\n\nText.\n\n## Key References\n\n- a\n"
    placed = _before_references(report, "## L")
    assert placed.index("Text.") < placed.index("## L") < placed.index("## Key")
    assert _before_references("## Finding\n", "## L").endswith("\n\n## L\n")
