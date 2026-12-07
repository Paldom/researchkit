"""Every article gets /deslop and an HTML figure (owner rules, 2026-10-26/11-28)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from researchkit import article_finish as af

ARTICLE = (
    "# Caching\n\nIt's not just a setting, it's a shift [1]. Live costs 3x more [2].\n"
)


@pytest.fixture
def skills_present(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    # The lint script is looked up on disk before it is run; a machine without
    # the noslop skills installed (CI) must take the same path as one with them.
    skills = tmp_path_factory.mktemp("skills")
    script = skills / "slop-lint" / "scripts" / "slop_lint.py"
    script.parent.mkdir(parents=True)
    script.write_text("", encoding="utf-8")
    monkeypatch.setattr(af, "_SKILL_DIRS", (skills,))
    monkeypatch.setattr(af, "missing_skills", lambda: [])
    monkeypatch.setattr(af, "_chrome", lambda: "chrome")
    monkeypatch.setattr(af, "_update_result", [None])  # already updated


def _fake_run(on_deslop: str | None, figure: bool = True) -> Any:
    calls: list[list[str]] = []

    def run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[0] == "python3":  # slop-lint
            return subprocess.CompletedProcess(
                cmd, 0, '[{"score": 40, "band": "mild"}]', ""
            )
        if cmd[0] != "claude":  # the browser: screenshot what it was given
            shot = next(a for a in cmd if a.startswith("--screenshot="))
            Path(shot.split("=", 1)[1]).write_bytes(b"png")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        work = Path(kw["cwd"])
        prompt = cmd[2]
        if prompt.startswith("/deslop") and on_deslop is not None:
            (work / "article.md").write_text(on_deslop, encoding="utf-8")
        if "figure.html" in prompt and figure:
            (work / "figure.html").write_text(
                "<html><head></head><body><script>x()</script>fig</body></html>",
                encoding="utf-8",
            )
        return subprocess.CompletedProcess(cmd, 0, '{"result": "ok"}', "")

    run.calls = calls  # type: ignore[attr-defined]
    return run


def test_deslop_and_illustration_land_in_the_article(
    tmp_path: Path, skills_present: None
) -> None:
    clean = "# Caching\n\nThe setting changes research [1]. Live costs 3x more [2].\n"
    run = _fake_run(clean)
    done = af.finish_article(
        ARTICLE,
        title="Caching",
        project_dir=tmp_path,
        model="m",
        max_budget=1.0,
        run=run,
    )
    assert done.deslopped and done.notes == []
    assert done.illustrations == ["article-assets/caching.png"]
    assert (tmp_path / "article-assets" / "caching.png").is_file()
    assert (tmp_path / "article-assets" / "caching.html").is_file()
    assert done.markdown.splitlines()[:3] == [
        "# Caching",
        "",
        "![Caching](article-assets/caching.png)",
    ]
    figure = [c for c in run.calls if c[0] == "claude" and "figure" in c[2]]
    assert len(figure) == 2  # draft, then review against the render
    assert figure[0][figure[0].index("--model") + 1] == af.ILLUSTRATION_MODEL
    assert figure[0][figure[0].index("--effort") + 1] == "medium"
    assert figure[0][figure[0].index("--allowed-tools") + 1] == "Read,Write,Edit"
    assert done.lint["before"] == {"score": 40, "band": "mild"}
    cmd = next(c for c in run.calls if c[0] == "claude" and "/deslop" in c[2])
    assert "genre: technical" in cmd[2]
    assert "--strict-mcp-config" in cmd and "bypassPermissions" not in cmd
    assert "WebSearch,WebFetch" in cmd


def test_a_deslop_that_drops_a_citation_is_rejected(
    tmp_path: Path, skills_present: None
) -> None:
    lossy = "# Caching\n\nThe setting changes research. Live costs 3x more [2].\n"
    done = af.finish_article(
        ARTICLE,
        title="Caching",
        project_dir=tmp_path,
        model="m",
        max_budget=1.0,
        run=_fake_run(lossy, figure=False),
    )
    assert not done.deslopped and done.markdown == ARTICLE
    assert any("original kept" in n for n in done.notes)
    assert "figure: no figure.html written" in done.notes


def test_missing_skills_skip_the_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(af, "_update_result", [None])
    monkeypatch.setattr(af, "missing_skills", lambda: ["deslop"])
    monkeypatch.setattr(af, "_chrome", lambda: None)
    done = af.finish_article(
        ARTICLE,
        title="t",
        project_dir=tmp_path,
        model="m",
        max_budget=1.0,
        run=_fake_run(None),
    )
    assert done.markdown == ARTICLE and "skills not installed" in done.notes[0]
    assert any("no Chrome" in n for n in done.notes)


def test_skills_update_runs_once_per_process(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(af, "_update_result", [])
    calls: list[list[str]] = []

    def run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    assert af.update_skills(run) is None
    assert af.update_skills(run) is None
    assert len(calls) == 1 and calls[0][:5] == [
        "npx",
        "--yes",
        "skills",
        "update",
        "-g",
    ]


def test_off_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESEARCHKIT_ARTICLE_FINISH", "0")
    assert not af.enabled()
    monkeypatch.setenv("RESEARCHKIT_ARTICLE_FINISH", "1")
    assert af.enabled()


def test_render_blocks_scripts_and_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    html = tmp_path / "figure.html"
    html.write_text("<html><HEAD></HEAD><script>fetch('x')</script></html>")
    seen: list[str] = []

    def run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        seen.append((tmp_path / "render.html").read_text())
        Path(cmd[-2].split("=", 1)[1]).write_bytes(b"png")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(af, "_chrome", lambda: "chrome")
    af._render(html, tmp_path / "f.png", run)
    assert "<script" not in seen[0] and "default-src 'none'" in seen[0]


def test_a_failed_review_keeps_the_rendered_draft(
    tmp_path: Path, skills_present: None
) -> None:
    base = _fake_run(None)

    def run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "claude" and "figure.png is the render" in cmd[2]:
            assert kw["timeout"] <= 600.0  # figure calls have their own ceiling
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        return base(cmd, **kw)

    done = af.finish_article(
        ARTICLE,
        title="Caching",
        project_dir=tmp_path,
        model="m",
        max_budget=1.0,
        run=run,
    )
    assert done.illustrations == ["article-assets/caching.png"]
    assert any(n.startswith("figure review failed, draft kept") for n in done.notes)
