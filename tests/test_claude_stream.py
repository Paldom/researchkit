"""The Claude research slot streams its run and keeps a cut-off run's work.

On 2026-11-04 a dropped connection threw away 43 searches and 30 minutes: the
one-shot JSON output has nothing on stdout until the end. The streamed run
leaves every search and every page it read behind, and a run cut off after
real work is finished from those notes instead of redone or lost.
"""

from __future__ import annotations

import json
import subprocess
from typing import Any

import pytest

import researchkit.providers.claude_provider as cp
from researchkit.providers.claude_provider import ClaudeProvider, _parse_stream


def _stream(
    *, searches: int = 0, pages: int = 0, final: dict[str, Any] | None = None
) -> str:
    """A stream-json run: ``searches`` searches, ``pages`` fetches, then ``final``."""
    lines: list[dict[str, Any]] = [{"type": "system", "subtype": "init"}]

    def call(tool_id: str, name: str, args: dict[str, Any], result: str) -> None:
        lines.append(
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {"type": "thinking", "thinking": ""},
                        {
                            "type": "tool_use",
                            "id": tool_id,
                            "name": name,
                            "input": args,
                        },
                    ]
                },
            }
        )
        lines.append(
            {
                "type": "user",
                "message": {
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": tool_id,
                            "content": result,
                        }
                    ]
                },
            }
        )

    for k in range(searches):
        links = json.dumps([{"title": f"Hit {k}", "url": f"https://found.example/{k}"}])
        call(
            f"s{k}", "WebSearch", {"query": f"query {k}"}, f"Results\n\nLinks: {links}"
        )
    for k in range(pages):
        call(
            f"p{k}",
            "WebFetch",
            {"url": f"https://read.example/{k}", "prompt": "summarize"},
            f"Page {k} says Stardog ships SHACL validation.",
        )
    lines.append(
        {
            "type": "assistant",
            "message": {"content": [{"type": "text", "text": "So far: x."}]},
        }
    )
    if final is not None:
        lines.append({"type": "result", **final})
    return "\n".join(json.dumps(line) for line in lines) + "\n"


def _provider(monkeypatch: pytest.MonkeyPatch) -> ClaudeProvider:
    monkeypatch.setattr(cp, "_RESEARCH_RETRY_PAUSE_S", 0.0)
    return ClaudeProvider(model="claude-opus-5-5", sources={"web"})


def _run(outcomes: list[Any]) -> Any:
    """A run_subprocess stand-in that plays ``outcomes`` in order."""
    calls: list[list[str]] = []

    def run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        outcome = outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    run.calls = calls  # type: ignore[attr-defined]
    return run


def _done(
    stdout: str, code: int = 0, stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["claude"], code, stdout=stdout, stderr=stderr)


def test_a_finished_run_returns_its_answer_and_what_it_did(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    final = {
        "is_error": False,
        "subtype": "success",
        "num_turns": 9,
        "result": "A https://a.example/x",
    }
    run = _run([_done(_stream(searches=4, pages=2, final=final))])
    monkeypatch.setattr(cp, "run_subprocess", run)
    result = _provider(monkeypatch).fetch_insights("topic", 30)
    assert result.is_success and "A https://a.example/x" in result.raw_text
    assert result.meta["depth"]["web"] == {
        "turns": 9,
        "searches": 4,
        "pages_read": 2,
        "stop_reason": "success",
    }
    assert "partial" not in result.meta and result.slot_state == "complete"
    cmd = run.calls[0]
    assert cmd[cmd.index("--output-format") + 1] == "stream-json" and "--verbose" in cmd
    assert cmd[cmd.index("--allowed-tools") + 1] == "WebSearch,WebFetch"


def test_a_dropped_connection_is_finished_from_the_notes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dropped = {"is_error": True, "result": "API Error: Connection dropped (ECONNRESET)"}
    run = _run([_done(_stream(searches=2, pages=2, final=dropped), code=1)])
    monkeypatch.setattr(cp, "run_subprocess", run)
    finishing: list[list[str]] = []

    def finish(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        finishing.append(cmd)
        assert kw["timeout"] <= 600.0
        return _done(
            json.dumps({"result": "## Key Findings\n- Stardog https://read.example/0"})
        )

    monkeypatch.setattr(cp, "_run_claude_cli_with_retry", finish)
    result = _provider(monkeypatch).fetch_insights("topic", 30)

    assert len(run.calls) == 1  # never redone from zero
    assert result.is_success and "## Key Findings" in result.raw_text
    assert result.meta["partial"] is True and result.slot_state == "partial"
    assert result.meta["web"]["cut_off"].startswith("API Error: Connection dropped")
    assert result.meta["depth"]["web"]["searches"] == 2
    # Both pages it read are kept, the cited one once.
    assert [s.url for s in result.sources] == [
        "https://read.example/0",
        "https://read.example/1",
    ]
    (cmd,) = finishing
    prompt = cmd[cmd.index("-p") + 1]
    assert "Page 1 says Stardog ships SHACL validation." in prompt
    assert '"query 0": Hit 0 (https://found.example/0)' in prompt
    assert "So far: x." in prompt and "Do not search" in prompt
    assert "WebSearch" in cmd[cmd.index("--disallowed-tools") + 1]
    assert "--allowed-tools" not in cmd


def test_the_deadline_keeps_what_the_run_had_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    partial = _stream(searches=3, pages=1) + '{"type": "assistant", "message": {"cont'
    killed = subprocess.TimeoutExpired(["claude"], 1800, output=partial.encode())
    monkeypatch.setattr(cp, "run_subprocess", _run([killed]))
    monkeypatch.setattr(
        cp,
        "_run_claude_cli_with_retry",
        lambda cmd, **kw: _done(json.dumps({"result": "finished from notes"})),
    )
    result = _provider(monkeypatch).fetch_insights("topic", 30)
    assert result.raw_text.endswith("finished from notes")
    assert (
        "deadline" in result.meta["web"]["cut_off"] and result.slot_state == "partial"
    )


def test_when_finishing_fails_the_notes_are_the_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dropped = {"is_error": True, "result": "API Error: Connection dropped"}
    monkeypatch.setattr(
        cp,
        "run_subprocess",
        _run([_done(_stream(searches=2, pages=1, final=dropped), code=1)]),
    )

    def still_down(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        raise RuntimeError("Claude Code CLI exited with code 1: connection refused")

    monkeypatch.setattr(cp, "_run_claude_cli_with_retry", still_down)
    result = _provider(monkeypatch).fetch_insights("topic", 30)
    assert result.is_success and result.slot_state == "partial"
    assert "The research was cut off before it answered" in result.raw_text
    assert "https://read.example/0" in result.raw_text
    assert result.meta["depth"]["web"]["stop_reason"] == "cut off; notes only"


def test_a_run_that_failed_before_doing_anything_is_retried_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    final = {"is_error": False, "subtype": "success", "result": "answer"}
    run = _run(
        [
            _done("", code=1, stderr="connection reset by peer"),
            _done(_stream(searches=1, final=final)),
        ]
    )
    monkeypatch.setattr(cp, "run_subprocess", run)
    result = _provider(monkeypatch).fetch_insights("topic", 30)
    assert len(run.calls) == 2 and result.raw_text.endswith("answer")

    # Not transient, nothing gathered: the slot fails with the reason.
    run = _run([_done("", code=1, stderr="unknown model claude-nope")])
    monkeypatch.setattr(cp, "run_subprocess", run)
    failed = _provider(monkeypatch).fetch_insights("topic", 30)
    assert len(run.calls) == 1 and not failed.is_success
    assert "unknown model" in (failed.error or "")

    # A deadline with nothing gathered stays a timeout, and is not retried.
    run = _run([subprocess.TimeoutExpired(["claude"], 1800, output=b"")])
    monkeypatch.setattr(cp, "run_subprocess", run)
    timed_out = _provider(monkeypatch).fetch_insights("topic", 30)
    assert len(run.calls) == 1 and "timed out" in (timed_out.error or "")


def test_stream_parser_reads_blocks_and_the_one_shot_envelope() -> None:
    as_blocks = json.dumps(
        {
            "type": "user",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "p",
                        "content": [{"type": "text", "text": "body text"}],
                    },
                    {
                        "type": "tool_result",
                        "tool_use_id": "e",
                        "is_error": True,
                        "content": "x",
                    },
                ]
            },
        }
    )
    use = json.dumps(
        {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "p",
                        "name": "WebFetch",
                        "input": {"url": "https://u"},
                    },
                    {
                        "type": "tool_use",
                        "id": "e",
                        "name": "WebFetch",
                        "input": {"url": "https://bad"},
                    },
                    {
                        "type": "tool_use",
                        "id": "q",
                        "name": "WebSearch",
                        "input": {"query": "no links"},
                    },
                ]
            },
        }
    )
    no_links = json.dumps(
        {
            "type": "user",
            "message": {
                "content": [
                    {"type": "tool_result", "tool_use_id": "q", "content": "nothing"}
                ]
            },
        }
    )
    stream = _parse_stream("\n".join(["not json", "[1]", use, as_blocks, no_links]))
    assert stream.pages == [("https://u", "body text")]
    assert stream.searches == [("no links", [])] and stream.result is None
    assert not stream.substantial
    # The older one-shot output is one object with ``result``.
    assert _parse_stream(json.dumps({"result": "x"})).result == {"result": "x"}
