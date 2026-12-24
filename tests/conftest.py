"""Shared pytest fixtures.

Speeds up the retry-based tests by shrinking the unified backoff to near-zero
for the whole session — the tests assert retry *counts*/behavior, not wall-clock
timing, and the review flagged the suite spending ~2 minutes in real sleeps.
"""

from __future__ import annotations

import os

import pytest

import researchkit.network_retry as network_retry


@pytest.fixture(autouse=True, scope="session")
def _fast_network_backoff() -> None:
    # Tiny backoff so retry tests don't sleep for real seconds.
    network_retry.DEFAULT_BACKOFF_MIN = 0.0
    network_retry.DEFAULT_BACKOFF_MAX = 0.01
    network_retry.DEFAULT_JITTER_MAX = 0.01


@pytest.fixture(autouse=True)
def _no_inherited_git_repository(monkeypatch: pytest.MonkeyPatch) -> None:
    # Run from a push hook, the tests inherit GIT_DIR: a test that made a
    # repository of its own staged its files in this one (2026-12-24).
    for name in [n for n in os.environ if n.startswith("GIT_")]:
        monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def _own_run_slots(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The slots are machine-wide: with ten real runs going, every test that
    # runs a pipeline waited for one of them to finish.
    monkeypatch.setenv(
        "RESEARCHKIT_RUNS_DIR", str(tmp_path_factory.mktemp("run-slots"))
    )


@pytest.fixture(autouse=True)
def _own_brainkit_registry(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    # brainkit workspaces registered on the developer's machine are brains to
    # researchkit: no test may see (or add to) that list.
    monkeypatch.setenv(
        "BRAINKIT_CONFIG_DIR", str(tmp_path_factory.mktemp("brainkit-config"))
    )


@pytest.fixture(autouse=True)
def _clean_quota_registry() -> object:
    # The exhausted-pool registry is process-wide by design; tests must not
    # leak a "quota exhausted" verdict into each other.
    from researchkit.failures import clear_exhausted

    clear_exhausted()
    yield
    clear_exhausted()


@pytest.fixture(autouse=True)
def _no_network_archiving(monkeypatch: pytest.MonkeyPatch) -> None:
    # run_project archives cited sources before its writers (PLAN 2.4); unit
    # tests must never hit the network. Tests that exercise fetching patch
    # researchkit.materials.safe_fetch themselves, which overrides this.
    import researchkit.materials as materials
    from researchkit.safe_io import FetchResult

    monkeypatch.setattr(
        materials,
        "safe_fetch",
        lambda url, **kw: FetchResult(url, url, error="network disabled in tests"),
    )


_HARNESS_CLIS = frozenset({"claude", "codex", "grok", "kimi", "agy", "pi"})


@pytest.fixture(autouse=True)
def _no_real_harness_clis(monkeypatch: pytest.MonkeyPatch) -> None:
    # A test that patches the wrong seam must fail, not spend: when the Claude
    # research call moved off one helper, a test patching that helper started
    # a real research run on the subscription (2026-11-29).
    import subprocess
    from pathlib import Path

    real = subprocess.Popen

    class _Guarded(real):  # type: ignore[type-arg]
        def __init__(self, args: object, *a: object, **kw: object) -> None:
            first = args[0] if isinstance(args, (list, tuple)) and args else args
            if Path(str(first).split()[0] if str(first) else "").name in _HARNESS_CLIS:
                raise AssertionError(
                    f"a test tried to launch the real {first!r} CLI; "
                    "patch the call it reaches"
                )
            super().__init__(args, *a, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(subprocess, "Popen", _Guarded)


@pytest.fixture(autouse=True)
def _no_seed_queries(monkeypatch: pytest.MonkeyPatch) -> None:
    # A run with a keyword source and no user keywords asks a model for seed
    # queries first; tests of that opt back in with a stubbed synthesizer.
    monkeypatch.setenv("RESEARCHKIT_SEED_QUERIES", "0")


@pytest.fixture(autouse=True)
def _no_article_finishing(monkeypatch: pytest.MonkeyPatch) -> None:
    # The /deslop + /illustrate pass spawns a tool-enabled Claude Code session
    # and runs `npx skills update`; tests of it opt back in explicitly.
    monkeypatch.setenv("RESEARCHKIT_ARTICLE_FINISH", "0")


@pytest.fixture(autouse=True)
def _no_repo_readers(monkeypatch: pytest.MonkeyPatch) -> None:
    # One Claude Code agent per cited repository; tests of it opt back in.
    monkeypatch.setenv("RESEARCHKIT_REPO_LESSONS", "0")


@pytest.fixture(autouse=True)
def _no_real_claude_writers(monkeypatch: pytest.MonkeyPatch) -> None:
    # The publication stage spawns Claude Code writers; a unit test must never
    # bill a subscription. Tests that exercise the writer command patch
    # researchkit.final_summary.run_subprocess themselves, which overrides this.
    import subprocess

    import researchkit.final_summary as final_summary

    def _blocked(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            cmd, 1, stdout="", stderr="real Claude CLI disabled in tests"
        )

    monkeypatch.setattr(final_summary, "run_subprocess", _blocked)
