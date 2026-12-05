"""The glm slot on a subscription: `pi -p` with z.ai's two web tools only."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from researchkit.providers import pi_provider as pp
from researchkit.providers.base import depth_of
from researchkit.providers.pi_provider import (
    PiProvider,
    is_pi_model,
    pi_underlying_model,
)


def _events(*events: dict[str, Any]) -> str:
    return "\n".join(json.dumps(e) for e in events) + "\n"


def _assistant(text: str, **extra: Any) -> dict[str, Any]:
    content = [{"type": "thinking", "thinking": "hm"}, {"type": "text", "text": text}]
    message = {"role": "assistant", "content": content} | extra
    return {"type": "message_end", "message": message}


def _tool(name: str, **args: Any) -> dict[str, Any]:
    return {"type": "tool_execution_start", "toolName": name, "args": args}


STREAM = _events(
    {"type": "session", "id": "x"},
    {"type": "message_end", "message": {"role": "user", "content": "q"}},
    _assistant(""),
    _tool("mcp__zsearch__web_search_prime", search_query="q"),
    _tool("mcp__zreader__webReader", url="https://a.example/page"),
    _tool("mcp__zreader__webReader", url="https://a.example/page"),
    _assistant("The answer, from https://a.example/page."),
    {"type": "agent_settled", "aborted": False},
)


def test_spec_parsing() -> None:
    assert is_pi_model("pi") and is_pi_model("PI:glm-5.4")
    assert (
        not is_pi_model("glm-5.4")
        and not is_pi_model("pixel")
        and not is_pi_model(None)
    )
    assert pi_underlying_model("pi:glm-5.4") == "glm-5.4"
    assert pi_underlying_model("pi") is None and pi_underlying_model(None) is None


def test_parse_takes_the_last_answer_and_what_was_opened() -> None:
    text, opened = PiProvider._parse_output(STREAM + "not json\n[1]\n")
    assert text == "The answer, from https://a.example/page."
    assert opened == ["https://a.example/page"] * 2
    assert depth_of(text) == {"searches": 1, "pages_read": 1, "stop_reason": "complete"}


def test_a_failed_model_call_raises_for_the_retry_policy() -> None:
    stream = _events(_assistant("", stopReason="error", errorMessage="429 rate limit"))
    with pytest.raises(RuntimeError, match="429 rate limit"):
        PiProvider._parse_output(stream)


def test_research_gets_two_web_tools_and_side_calls_get_none() -> None:
    p = PiProvider(model="glm-5.4", reasoning_effort="high")
    web = p._build_cmd(True)
    assert web[web.index("--tools") + 1] == "mcp__zsearch__*,mcp__zreader__*"
    assert web[web.index("--model") + 1] == "glm-5.4"
    assert web[web.index("--provider") + 1] == "zai"
    assert web[web.index("--thinking") + 1] == "high"
    assert "--no-session" in web and "--no-context-files" in web
    plain = PiProvider(reasoning_effort="ultra")._build_cmd(False)
    assert "--no-tools" in plain and "--no-mcp" in plain and "--tools" not in plain
    # pi's default model, and an effort pi does not know is left to pi.
    assert "--model" not in plain and "--thinking" not in plain
    assert p._model_label == "pi:glm-5.4" and p.quota_pool == "pi"
    assert PiProvider()._model_label == "pi:default"


def _fake_run(seen: dict[str, Any], stdout: str = STREAM, code: int = 0) -> Any:
    def run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        if cmd[1] == "auth":
            seen["auth_env"] = kw["env"]
            return subprocess.CompletedProcess(cmd, 0, "plan-key\n", "")
        seen.update(cmd=cmd, kw=kw)
        agent_dir = Path(cmd[cmd.index("--agent-dir") + 1])
        seen["agent_dir"] = agent_dir
        seen["mcp"] = (agent_dir / "mcp.json").read_text()
        return subprocess.CompletedProcess(cmd, code, stdout, "boom")

    return run


def test_exec_uses_the_stored_plan_key_and_a_throwaway_agent_dir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ZAI_API_KEY", "pay-per-token-key")
    seen: dict[str, Any] = {}
    monkeypatch.setattr(pp, "run_subprocess", _fake_run(seen))
    text, opened = PiProvider(model="glm-5.4")._exec("Q?", web_search=True, label="t")

    assert text.startswith("The answer") and opened[0] == "https://a.example/page"
    # The key pi stored is read without researchkit's own key in the env ...
    assert "ZAI_API_KEY" not in seen["auth_env"]
    # ... reaches the child by environment only, and the prompt by stdin.
    assert seen["kw"]["env"]["ZAI_API_KEY"] == "plan-key"
    assert seen["kw"]["input"] == "Q?"
    assert "plan-key" not in " ".join(seen["cmd"]) and "plan-key" not in seen["mcp"]
    assert "${ZAI_API_KEY}" in seen["mcp"] and "web_search_prime" in seen["mcp"]
    # The user's pi configuration is not the one in use, and nothing is left.
    assert Path(seen["kw"]["cwd"]).parent == seen["agent_dir"]
    assert not seen["agent_dir"].exists()


def test_exec_failures_clean_up_and_say_why(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}
    monkeypatch.setattr(pp, "run_subprocess", _fake_run(seen, code=1))
    with pytest.raises(RuntimeError, match=r"pi failed \(exit 1\): boom"):
        PiProvider()._exec("Q?", web_search=False, label="t", quick=True)
    assert not seen["agent_dir"].exists()

    monkeypatch.setattr(pp, "run_subprocess", _fake_run(seen, stdout=""))
    with pytest.raises(RuntimeError, match="no answer text"):
        PiProvider()._exec("Q?", web_search=False, label="t", quick=True)

    def logged_out(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 1, "", "no credentials")

    monkeypatch.setattr(pp, "run_subprocess", logged_out)
    with pytest.raises(RuntimeError, match="pi auth login zai"):
        PiProvider()._exec("Q?", web_search=False, label="t")


def test_a_run_cut_at_the_deadline_keeps_its_partial_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        if cmd[1] == "auth":
            return subprocess.CompletedProcess(cmd, 0, "k", "")
        raise subprocess.TimeoutExpired(cmd, 1.0, output=STREAM)

    monkeypatch.setattr(pp, "run_subprocess", run)
    text, _ = PiProvider()._exec("Q?", web_search=True, label="t")
    assert text.startswith("The answer")
    with pytest.raises(subprocess.TimeoutExpired):
        PiProvider()._exec("Q?", web_search=False, label="t", quick=True)


def test_the_glm_slot_and_spec_routing_reach_pi(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from researchkit.council import complete_via_spec, is_cli_backed_spec
    from researchkit.failures import pool_for_spec
    from researchkit.plugin_api import ProviderContext
    from researchkit.plugins_builtin import _make_glm

    made = _make_glm(ProviderContext(model="pi:glm-5.4", sources=frozenset({"web"})))
    assert isinstance(made, PiProvider) and made.model_name == "glm-5.4"
    assert made.provider_name == "glm"
    assert not isinstance(
        _make_glm(ProviderContext(model="glm-5.3", sources=frozenset({"web"}))),
        PiProvider,
    )
    assert is_cli_backed_spec("pi:glm-5.4@high") and pool_for_spec("pi:glm-5.4") == "pi"

    calls: list[tuple[str, bool]] = []

    def fake_exec(self: PiProvider, prompt: str, **kw: Any) -> tuple[str, list[str]]:
        calls.append((prompt, kw["web_search"]))
        return "done", []

    monkeypatch.setattr(PiProvider, "_exec", fake_exec)
    assert complete_via_spec("pi:glm-5.4", "S", "U", label="t") == "done"
    assert calls == [("S\n\nU", False)]
