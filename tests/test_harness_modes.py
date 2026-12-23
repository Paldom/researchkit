"""Tests for the subscription-only harness modes (advise / council / explore)."""

from __future__ import annotations

import argparse
import json
from typing import Any

import pytest

import researchkit.cli as cli
import researchkit.council as council_mod
from researchkit.council import (
    ConsultAnswer,
    LLMCouncil,
    complete_via_spec,
    is_cli_backed_spec,
    split_effort_spec,
)
from researchkit.providers.base import cli_harness_timeout


class TestEffortSpec:
    def test_split(self) -> None:
        assert split_effort_spec("codex:gpt-6-astra@xhigh") == (
            "codex:gpt-6-astra",
            "xhigh",
        )
        assert split_effort_spec("claude-opus-4-8@XHIGH") == (
            "claude-opus-4-8",
            "xhigh",
        )
        assert split_effort_spec("grokcli:grok-build") == ("grokcli:grok-build", None)
        # non-alpha suffix is part of the model id, not an effort
        assert split_effort_spec("weird@3.5") == ("weird@3.5", None)

    def test_is_cli_backed(self) -> None:
        for spec in (
            "claude:claude-opus-4-8@xhigh",
            "claude-opus-4-8@xhigh",  # legacy spelling still routes to the CLI
            "codex:gpt-6-astra@xhigh",
            "agy:Gemini 3.5 Flash (High)",
            "grokcli:grok-4.5",
            "kimicli:kimi-code/k3",
            "kimicli",
            "pi:glm-5.4",
            "pi",
            "copilot:gemini-4-neon@medium",
            "copilot",
            "codex",
            "claude",
        ):
            assert is_cli_backed_spec(spec), spec
        for spec in (
            "gpt-5.5",
            "gemini-3.5-flash",
            "grok-4.3",
            "sonar",
            "kimi-k2.6",  # plain Kimi API id, not the CLI spec
            None,
            "",
        ):
            assert not is_cli_backed_spec(spec), spec


class TestCopilot:
    def _run(
        self, monkeypatch: pytest.MonkeyPatch, code: int, out: str, err: str
    ) -> dict[str, Any]:
        import subprocess

        seen: dict[str, Any] = {}

        def fake_run(cmd: list[str], **kwargs: Any):
            seen.update(kwargs, cmd=cmd)
            return subprocess.CompletedProcess(cmd, code, stdout=out, stderr=err)

        monkeypatch.setattr(council_mod, "run_subprocess", fake_run)
        return seen

    def test_runs_without_tools_or_foreign_credentials(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GITHUB_TOKEN", "a-rest-token")  # would beat the login
        monkeypatch.setenv("COPILOT_PROVIDER_BASE_URL", "https://api.example")
        seen = self._run(monkeypatch, 0, "hi\n", "")
        out = complete_via_spec("copilot:gemini-4-neon@medium", "s", "u", label="t")
        assert out == "hi"
        cmd, env = seen["cmd"], seen["env"]
        assert cmd[cmd.index("--model") + 1] == "gemini-4-neon"
        assert cmd[cmd.index("--reasoning-effort") + 1] == "medium"
        # The bare flag would leave every tool on; the value must stay.
        assert "--available-tools=none" in cmd
        assert seen["input"].endswith("s\n\nu")
        assert "GITHUB_TOKEN" not in env and "COPILOT_PROVIDER_BASE_URL" not in env
        assert env["COPILOT_HOME"] == seen["cwd"]

    @pytest.mark.parametrize(
        ("code", "err", "match"),
        [(1, "Model is not available.", "not available"), (0, "", "no answer")],
    )
    def test_failure_is_reported(
        self, monkeypatch: pytest.MonkeyPatch, code: int, err: str, match: str
    ) -> None:
        self._run(monkeypatch, code, "", err)
        with pytest.raises(RuntimeError, match=match):
            complete_via_spec("copilot", "s", "u", label="t")


def test_flagship_set_stops_at_xhigh() -> None:
    from researchkit.cli import MAX_EFFORT_HARNESSES

    efforts = {split_effort_spec(s)[1] for s in MAX_EFFORT_HARNESSES}
    assert efforts <= {None, "medium", "xhigh"}
    assert all(is_cli_backed_spec(s) for s in MAX_EFFORT_HARNESSES)


class TestRouterEffort:
    def test_codex_and_grokcli_receive_effort(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[tuple[str, str | None]] = []

        def fake_exec(self, prompt: str, *, web_search: bool, label: str):
            seen.append((type(self).__name__, self.reasoning_effort))
            return "ok", []

        from researchkit.providers.codex_provider import CodexProvider
        from researchkit.providers.grokcli_provider import GrokCliProvider

        monkeypatch.setattr(CodexProvider, "_exec", fake_exec)
        monkeypatch.setattr(GrokCliProvider, "_exec", fake_exec)
        assert complete_via_spec("codex:gpt-6-astra@xhigh", "s", "u", label="t") == "ok"
        assert complete_via_spec("grokcli:grok-build", "s", "u", label="t") == "ok"
        assert seen == [("CodexProvider", "xhigh"), ("GrokCliProvider", None)]

    def test_claude_canonical_spec_unwraps_model(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: list[list[str]] = []

        def fake_run(cmd: list[str], **kwargs: Any):
            captured.append(cmd)
            import subprocess

            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps({"result": "hi"}), stderr=""
            )

        monkeypatch.setattr(council_mod, "run_subprocess", fake_run)
        # canonical harness-pattern spec: model unwrapped after the prefix
        assert (
            complete_via_spec("claude:claude-opus-4-8@xhigh", "s", "u", label="t")
            == "hi"
        )
        cmd = captured[0]
        assert cmd[cmd.index("--model") + 1] == "claude-opus-4-8"
        assert cmd[cmd.index("--effort") + 1] == "xhigh"
        # bare `claude` -> CLI default model (no --model flag at all)
        assert complete_via_spec("claude", "s", "u", label="t") == "hi"
        assert "--model" not in captured[1]

    def test_claude_receives_effort_flag(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: list[list[str]] = []

        def fake_run(cmd: list[str], **kwargs: Any):
            captured.append(cmd)
            import subprocess

            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps({"result": "hi"}), stderr=""
            )

        monkeypatch.setattr(council_mod, "run_subprocess", fake_run)
        out = complete_via_spec(
            "claude-opus-4-8@xhigh", "sys", "user", label="t", claude_budget=9.0
        )
        assert out == "hi"
        cmd = captured[0]
        assert cmd[cmd.index("--model") + 1] == "claude-opus-4-8"  # effort stripped
        assert cmd[cmd.index("--effort") + 1] == "xhigh"
        assert cmd[cmd.index("--max-budget-usd") + 1] == "9.0"


class TestCliHarnessTimeout:
    """One generous budget shared by every harness subprocess."""

    def test_default_floor_is_generous(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("RESEARCHKIT_CLI_TIMEOUT", raising=False)
        monkeypatch.delenv("PROVIDER_HTTP_TIMEOUT", raising=False)
        # Regression: 300s killed codex mid-answer on dense prompts.
        assert cli_harness_timeout() >= 1800.0

    def test_explicit_override_wins_over_http_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The dedicated knob is authoritative — a stale PROVIDER_HTTP_TIMEOUT
        # must not silently override the cap someone deliberately set.
        monkeypatch.setenv("RESEARCHKIT_CLI_TIMEOUT", "60")
        for http in ("2400", "10"):
            monkeypatch.setenv("PROVIDER_HTTP_TIMEOUT", http)
            assert cli_harness_timeout() == 60.0

    def test_http_timeout_still_raises_the_default_when_unset(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("RESEARCHKIT_CLI_TIMEOUT", raising=False)
        monkeypatch.setenv("PROVIDER_HTTP_TIMEOUT", "2400")  # documented hatch
        assert cli_harness_timeout() == 2400.0
        monkeypatch.setenv("PROVIDER_HTTP_TIMEOUT", "10")  # but never lowers it
        assert cli_harness_timeout() == 1800.0

    def test_quick_budget_is_separate_and_shorter(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from researchkit.providers.base import CLI_QUICK_TIMEOUT

        monkeypatch.delenv("RESEARCHKIT_CLI_TIMEOUT", raising=False)
        monkeypatch.delenv("PROVIDER_HTTP_TIMEOUT", raising=False)
        assert cli_harness_timeout(CLI_QUICK_TIMEOUT) == CLI_QUICK_TIMEOUT
        assert cli_harness_timeout() > CLI_QUICK_TIMEOUT

    @pytest.mark.parametrize("bad", ["soon", "", "0", "-1", "nan", "inf"])
    def test_unusable_env_falls_back(
        self, monkeypatch: pytest.MonkeyPatch, bad: str
    ) -> None:
        monkeypatch.setenv("RESEARCHKIT_CLI_TIMEOUT", bad)
        monkeypatch.delenv("PROVIDER_HTTP_TIMEOUT", raising=False)
        assert cli_harness_timeout() == 1800.0

    def test_council_claude_uses_harness_budget(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("RESEARCHKIT_CLI_TIMEOUT", "1234")
        monkeypatch.delenv("PROVIDER_HTTP_TIMEOUT", raising=False)
        captured: list[float] = []

        def fake_run(cmd: list[str], **kwargs: Any):
            captured.append(kwargs["timeout"])
            import subprocess

            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps({"result": "hi"}), stderr=""
            )

        monkeypatch.setattr(council_mod, "run_subprocess", fake_run)
        complete_via_spec("claude:claude-opus-5", "s", "u", label="t")
        assert captured == [1234.0]

    def test_agy_print_timeout_tracks_the_budget(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from researchkit.providers.antigravity_provider import AntigravityProvider

        monkeypatch.setenv("RESEARCHKIT_CLI_TIMEOUT", "1800")
        monkeypatch.delenv("PROVIDER_HTTP_TIMEOUT", raising=False)
        cmd = AntigravityProvider(model="gemini-3.8-flash-high")._build_cmd(
            "hi", timeout=cli_harness_timeout()
        )
        # agy's own clock stops short of ours, so it reports its own timeout.
        assert cmd[cmd.index("--print-timeout") + 1] == "1740s"
        assert cmd[cmd.index("--model") + 1] == "gemini-3.8-flash-high"

    @pytest.mark.parametrize("budget", [5.0, 60.0, 90.0, 300.0, 1800.0])
    def test_agy_print_timeout_never_exceeds_the_budget(self, budget: float) -> None:
        # A floor above the budget would invert the invariant and hand agy back
        # to SIGKILL — the exact failure the inner clock exists to prevent.
        from researchkit.providers.antigravity_provider import AntigravityProvider

        cmd = AntigravityProvider()._build_cmd("hi", timeout=budget)
        inner = int(cmd[cmd.index("--print-timeout") + 1].rstrip("s"))
        assert 0 < inner < budget


def _fake_member_json(answer: str, confidence: str = "high") -> str:
    return json.dumps(
        {"answer": answer, "confidence": confidence, "rationale": "because"}
    )


class TestConsult:
    def _council(self) -> LLMCouncil:
        return LLMCouncil(
            members=["m1", "m2", "m3"], boss="boss-model", claude_budget=3.0
        )

    def test_boss_synthesis(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def fake_complete(self, spec, system, user, label):
            if spec == "boss-model":
                return json.dumps(
                    {
                        "answer": "synthesized",
                        "confidence": "high",
                        "convergence": "medium",
                        "dissent": "m2 disagrees",
                    }
                )
            return _fake_member_json(f"answer from {spec}")

        monkeypatch.setattr(LLMCouncil, "_complete", fake_complete)
        result = self._council().consult("what should we do?")
        assert result.answer == "synthesized"
        assert result.boss_synthesized
        assert result.dissent == "m2 disagrees"
        assert len(result.answers) == 3
        assert {a.lens for a in result.answers} == {
            "Direct & Practical",
            "Skeptic & Risks",
            "Context & Tradeoffs",
        }

    def test_boss_failure_falls_back_to_first_valid(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake_complete(self, spec, system, user, label):
            if spec == "boss-model":
                raise RuntimeError("boss down")
            if spec == "m1":
                raise RuntimeError("m1 down")
            return _fake_member_json(f"answer from {spec}")

        monkeypatch.setattr(LLMCouncil, "_complete", fake_complete)
        result = self._council().consult("q")
        # deterministic: first VALID member in configured order, never longest
        assert result.answer == "answer from m2"
        assert not result.boss_synthesized
        assert result.answers[0].error is not None

    def test_semantically_empty_boss_verdict_rejected(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake_complete(self, spec, system, user, label):
            if spec == "boss-model":
                return json.dumps({"answer": "   ", "confidence": "high"})
            return _fake_member_json(f"answer from {spec}")

        monkeypatch.setattr(LLMCouncil, "_complete", fake_complete)
        result = self._council().consult("q")
        assert not result.boss_synthesized
        assert result.answer == "answer from m1"

    def test_all_members_failed_raises_with_details(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake_complete(self, spec, system, user, label):
            raise RuntimeError(f"{spec} unavailable")

        monkeypatch.setattr(LLMCouncil, "_complete", fake_complete)
        with pytest.raises(RuntimeError, match="m1 unavailable"):
            self._council().consult("q")


class TestAdvise:
    def test_gathers_each_answer_and_isolates_failures(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake_complete(spec, system, user, *, label, claude_budget=3.0):
            if spec == "m2":
                raise RuntimeError("cli missing")
            return f"answer from {spec}"

        monkeypatch.setattr(council_mod, "complete_via_spec", fake_complete)
        council = LLMCouncil(members=["m1", "m2"], boss="b")
        answers = council.advise("q")
        assert [a.member for a in answers] == ["m1", "m2"]
        assert answers[0].ok and answers[0].answer == "answer from m1"
        assert not answers[1].ok and "cli missing" in (answers[1].error or "")


class TestSummarizerCliRouting:
    def test_cli_spec_routes_through_router(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import researchkit.summarizer as summarizer_mod
        from researchkit.summarizer import Summarizer

        calls: list[str] = []

        def fake_complete(spec, system, user, *, label, claude_budget=3.0):
            calls.append(spec)
            return "meta summary text"

        monkeypatch.setattr(council_mod, "complete_via_spec", fake_complete)
        s = Summarizer(model="agy:gemini-3.5-flash")
        assert s._is_cli
        assert s._available()  # no API key required
        out = s._generate("prompt", label="t", temperature=0.2, max_output_tokens=100)
        assert out == "meta summary text"
        assert calls == ["agy:gemini-3.5-flash"]
        assert summarizer_mod  # imported for parity with other tests

    def test_plain_model_still_uses_api_client(self) -> None:
        from researchkit.summarizer import Summarizer

        s = Summarizer(model="gemini-3.5-flash", api_key="k")
        assert not s._is_cli


class TestExploreCommand:
    def test_forces_harness_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}

        def fake_boosted(args: Any, service: Any, topic: str) -> int:
            captured.update(vars(args))
            captured["topic"] = topic
            return 0

        monkeypatch.setattr(cli, "_cmd_instant_boosted", fake_boosted)
        args = argparse.Namespace(
            topic="agent memory",
            preset="harness",
            days=7,
            materials=False,
            materials_limit=25,
            ingest=None,
            no_raw=False,
            verbose=False,
            log_level="INFO",
            providers=None,
        )
        assert cli.cmd_explore(args, service=None) == 0
        assert captured["topic"] == "agent memory"
        assert captured["boost"] is True
        # The six CLI harnesses plus every keyless provider: adding those keeps
        # explore's "no API keys" promise while widening coverage.
        assert captured["providers"] == [
            "openai",
            "gemini",
            "grok",
            "claude",
            "kimi",
            "glm",
            "hackernews",
            "skillsh",
            "arxiv",
            "stackexchange",
            "openalex",
        ]
        assert captured["no_site_research"] is True
        assert captured["preset_name"] == "harness"

    def test_explicit_providers_override_the_default_set(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}
        monkeypatch.setattr(
            cli,
            "_cmd_instant_boosted",
            lambda args, service, topic: (captured.update(vars(args)), 0)[1],
        )
        args = argparse.Namespace(
            topic="t",
            preset="harness",
            days=7,
            materials=False,
            materials_limit=25,
            ingest=None,
            no_raw=False,
            verbose=False,
            log_level="INFO",
            providers=["claude"],
        )
        assert cli.cmd_explore(args, service=None) == 0
        assert captured["providers"] == ["claude"]


class TestHarnessPreset:
    def test_preset_is_fully_cli_backed(self) -> None:
        from researchkit.system_config import SystemConfigManager

        em = SystemConfigManager().resolve_effective_models("harness")
        # every slot the harness flows actually use routes to a CLI
        for spec in (
            em.openai,
            em.gemini,
            em.grok,
            em.claude,
            em.kimi,
            em.glm,
            em.summarizer,
        ):
            assert is_cli_backed_spec(spec), spec
        for member in em.council_members:
            assert is_cli_backed_spec(member), member
        assert is_cli_backed_spec(em.council_boss)

    @pytest.mark.parametrize("preset", ["harness", "harness-fast"])
    def test_harness_only_every_llm_step_is_a_harness(self, preset: str) -> None:
        from dataclasses import replace

        from researchkit.system_config import SystemConfigManager

        em = SystemConfigManager().resolve_effective_models(preset)
        assert em.harness_only and em.to_dict()["harness_only"] is True
        research = ["openai", "gemini", "grok", "claude", "kimi", "glm", "github"]
        # search APIs (perplexity/tavily) are allowed; glm runs on pi
        assert em.api_billed_llm_slots([*research, "perplexity", "tavily"]) == []
        assert em.glm == "pi:glm-5.4"
        # ... and a plain GLM id would still bill the z.ai API.
        api = replace(em, glm="glm-5.3")
        assert api.api_billed_llm_slots(["glm"]) == ["glm=glm-5.3"]

    def test_api_billed_steps_are_refused_before_spend(self) -> None:
        from dataclasses import replace

        from researchkit.service import refuse_api_billed_llm
        from researchkit.system_config import SystemConfigManager

        mgr = SystemConfigManager()
        em = replace(
            mgr.resolve_effective_models("harness"),
            improver="gpt-6-luna",
            glm="glm-5.3",
            claude="deep:claude-opus-5-6",  # /deep-research is still a harness
        )
        assert em.api_billed_llm_slots(["claude"]) == ["improver=gpt-6-luna"]
        with pytest.raises(ValueError, match=r"glm=glm-5\.3, improver=gpt-6-luna"):
            refuse_api_billed_llm(em, ["claude", "glm"])
        # non-harness presets keep their API routes
        default = mgr.resolve_effective_models("default")
        assert not default.harness_only
        refuse_api_billed_llm(default, ["glm"])

    def test_default_members_match_goal_spec(self) -> None:
        from researchkit.system_config import SystemConfigManager

        em = SystemConfigManager().resolve_effective_models("harness")
        assert em.council_members == [
            "claude:claude-opus-5-6@medium",
            "codex:gpt-6.3-astra@medium",
            "agy:gemini-4-hydrogen-medium",
            "grokcli:grok-4.7",
            "kimicli:kimi-code/k3.1-pro",
        ]


class TestClaudeSpecHelpers:
    def test_canonical_spec_matching(self) -> None:
        from researchkit.providers import (
            claude_cli_underlying_model,
            is_claude_cli_spec,
        )

        assert is_claude_cli_spec("claude")
        assert is_claude_cli_spec("claude:opus")
        assert is_claude_cli_spec("CLAUDE:claude-sonnet-4-6")
        assert not is_claude_cli_spec("claude-opus-4-8")  # legacy bare id
        assert not is_claude_cli_spec("codex:gpt-5.5")
        assert not is_claude_cli_spec(None)
        assert claude_cli_underlying_model("claude:claude-opus-4-8") == (
            "claude-opus-4-8"
        )
        assert claude_cli_underlying_model("claude:opus") == "opus"
        assert claude_cli_underlying_model("claude") is None

    def test_factory_unwraps_canonical_spec(self) -> None:
        from researchkit.plugin_api import ProviderContext
        from researchkit.plugins_builtin import _make_claude
        from researchkit.providers import ClaudeProvider

        ctx = ProviderContext(
            model="claude:claude-opus-4-8",
            sources=frozenset({"web"}),
            keywords=(),
            options={"max_budget": 15.0, "reasoning_effort": "xhigh"},
        )
        provider = _make_claude(ctx)
        assert isinstance(provider, ClaudeProvider)
        assert provider.model_name == "claude-opus-4-8"  # prefix unwrapped

    def test_final_summary_unwraps_canonical_slot(self) -> None:
        from researchkit.final_summary import ClaudeFinalSummaryGenerator
        from researchkit.system_config import SystemConfigManager

        em = SystemConfigManager().resolve_effective_models("harness")
        gen = ClaudeFinalSummaryGenerator.from_effective_models(em)
        assert gen.model == "claude-opus-5-6"


class TestSuperSummaryEffortStripping:
    def test_boss_effort_suffix_is_stripped(self) -> None:
        # Red-team B1: 'claude-opus-4-8@xhigh' reached `claude --model`
        # verbatim, killing every boosted harness run's super-summary.
        from researchkit.final_summary import SuperSummaryGenerator
        from researchkit.system_config import SystemConfigManager

        em = SystemConfigManager().resolve_effective_models("harness")
        gen = SuperSummaryGenerator.from_effective_models(em)
        assert gen.model == "claude-opus-5-6"


class TestCliOnlyCouncilFallback:
    def test_all_cli_members_failed_skips_api_fallback(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Red-team m1: a subscription-only council must not silently fall
        # back to the API-key improver.
        called: list[str] = []

        def fake_complete(self, spec, system, user, label):
            raise RuntimeError("cli down")

        monkeypatch.setattr(LLMCouncil, "_complete", fake_complete)
        import researchkit.prompt_improver as pi

        monkeypatch.setattr(
            pi.PromptImprover,
            "from_system_config",
            classmethod(lambda cls, *a: called.append("api") or None),
        )
        council = LLMCouncil(
            members=["codex:gpt-6-astra@xhigh", "grokcli:grok-build"], boss="codex"
        )
        result = council.deliberate("some topic")
        assert result.improved_topic == "some topic"
        assert "no API fallback" in result.rationale.lower() or not called
        assert called == []


class TestSlotCliRouting:
    """Every model slot accepts harness specs (hybrid/harness presets)."""

    def test_improver_cli_spec_routes_via_router(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from researchkit.prompt_improver import PromptImprover

        calls: list[str] = []

        def fake(spec, system, user, *, label, claude_budget=3.0):
            calls.append(spec)
            return "improved topic"

        monkeypatch.setattr(council_mod, "complete_via_spec", fake)
        imp = PromptImprover(model="codex:gpt-6-astra")
        assert imp.provider == "cli"  # spec overrides the default provider
        assert imp._call_provider("s", "u") == "improved topic"
        assert calls == ["codex:gpt-6-astra"]

    def test_improver_from_system_config_cli(self) -> None:
        from researchkit.prompt_improver import PromptImprover
        from researchkit.system_config import SystemConfigManager

        real = SystemConfigManager()

        class HarnessMgr:
            def resolve_effective_models(self, name=None):
                return real.resolve_effective_models("harness")

        imp = PromptImprover.from_system_config(HarnessMgr())  # type: ignore[arg-type]
        assert imp.provider == "cli"
        assert imp.model == "codex:gpt-6.3-astra"

    def test_keyword_synthesizer_cli_spec(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from researchkit.keyword_synthesizer import KeywordSynthesizer

        def fake(spec, system, user, *, label, claude_budget=3.0):
            return json.dumps({"keywords": ["agent memory", "crypto signals"]})

        monkeypatch.setattr(council_mod, "complete_via_spec", fake)
        ks = KeywordSynthesizer(model="grokcli:grok-build")
        out = ks.synthesize_from_provider_keywords(
            "t", 7, {"gemini": ["agent memory", "other thing"]}
        )
        assert out == ["agent memory", "crypto signals"]

    def test_exa_connector_summarize_cli_spec(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from researchkit.site_research.connectors.exa import ExaConnector
        from researchkit.site_research.types import SiteItem

        def fake(spec, system, user, *, label, claude_budget=3.0):
            assert spec == "codex:gpt-6-astra"
            return "## Key Themes\n- summarized on CLI"

        monkeypatch.setattr(council_mod, "complete_via_spec", fake)
        conn = ExaConnector(api_key="x", gemini_model="codex:gpt-6-astra")
        items = [
            SiteItem(url="https://a.test/1", title="A", site="exa", query="q"),
            SiteItem(url="https://a.test/2", title="B", site="exa", query="q"),
        ]
        out = conn.summarize_batch("topic", items)
        assert "summarized on CLI" in out

    def test_github_improver_cli_spec(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from researchkit.providers.github_provider import GitHubProvider

        def fake(spec, system, user, *, label, claude_budget=3.0):
            assert spec == "claude:claude-opus-4-8"
            return "- **summary bullet**"

        monkeypatch.setattr(council_mod, "complete_via_spec", fake)
        gh = GitHubProvider(improver_model="claude:claude-opus-4-8")
        assert gh.summarize_result("raw text", "topic") == "- **summary bullet**"

    def test_github_harness_slot_needs_no_openai_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from researchkit.providers.github_provider import GitHubProvider

        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        gh = GitHubProvider(model="codex:gpt-6.1-sol", improver_model="gpt-6-luna")
        assert gh.harness and gh.improver_model == "codex:gpt-6.1-sol"
        assert gh._search_openai_github("topic", 7) == ([], "")  # API phase skipped
        monkeypatch.setattr(gh, "_search_github_api", lambda kw, days: ([], []))
        monkeypatch.setattr(
            council_mod, "complete_via_spec", lambda spec, s, u, **k: f"via {spec}"
        )
        result = gh.fetch_insights("topic", 7)
        assert result.error is None and result.raw_text == "via codex:gpt-6.1-sol"

    def test_hybrid_preset_resolves_mixed(self) -> None:
        from researchkit.system_config import SystemConfigManager

        em = SystemConfigManager().resolve_effective_models("hybrid")
        assert is_cli_backed_spec(em.openai) and is_cli_backed_spec(em.grok)
        assert not is_cli_backed_spec(em.gemini)  # API stays API
        assert not is_cli_backed_spec(em.perplexity)
        assert is_cli_backed_spec(em.summarizer)
        assert is_cli_backed_spec(em.improver)
        assert not is_cli_backed_spec(em.site_summarizer)  # volume slot on API
        # harness preset is now fully CLI on every LLM slot
        emh = SystemConfigManager().resolve_effective_models("harness")
        for spec in (emh.summarizer, emh.site_summarizer, emh.improver):
            assert is_cli_backed_spec(spec), spec

    def test_preset_flag_reaches_service(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}

        class FakeService:
            def create_and_run_project(self, **kwargs: Any):
                captured.update(kwargs)
                raise KeyboardInterrupt  # stop before any output handling

        args = argparse.Namespace(
            topic="t",
            preset="hybrid",
            boost=False,
            verbose=False,
            log_level="INFO",
            keywords=[],
            days=7,
            providers=None,
            sources=None,
            no_raw=False,
            no_site_research=False,
            site_research_sites=None,
            materials=False,
            materials_limit=25,
            ingest=None,
        )
        assert cli.cmd_instant(args, FakeService(), "t") == 130
        assert captured["preset_name"] == "hybrid"


class TestCmdCouncilOutput:
    def test_prints_synthesis_and_members(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from researchkit.council import ConsultResult

        result = ConsultResult(
            answer="Do X.",
            confidence="high",
            convergence="medium",
            dissent="one member prefers Y",
            answers=[
                ConsultAnswer(
                    member="m1",
                    lens="Direct & Practical",
                    answer="Do X.",
                    confidence="high",
                    rationale="works",
                ),
                ConsultAnswer(member="m2", lens="Skeptic & Risks", error="down"),
            ],
        )
        monkeypatch.setattr(LLMCouncil, "consult", lambda self, q: result)
        args = argparse.Namespace(
            question="what?",
            context_file=None,
            harnesses=["m1", "m2"],
            boss="b",
            preset="harness",
            verbose=False,
        )
        assert cli.cmd_council(args) == 0
        out = capsys.readouterr().out
        assert "Council answer" in out and "Do X." in out
        assert "Dissent" in out and "one member prefers Y" in out
        assert "failed: down" in out


class TestSideCallBudgets:
    """Keywords and summaries are short formatting calls: 300 s, not the
    1800 s research budget (PLAN 1.7). Research calls keep the full budget."""

    def _capture(self, monkeypatch: pytest.MonkeyPatch, module: Any) -> list[float]:
        import subprocess

        seen: list[float] = []

        def fake(cmd: Any, **kw: Any) -> subprocess.CompletedProcess[str]:
            seen.append(kw["timeout"])
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        monkeypatch.setattr(module, "run_subprocess", fake)
        monkeypatch.setattr(module.shutil, "which", lambda b: f"/bin/{b}")
        monkeypatch.delenv("RESEARCHKIT_CLI_TIMEOUT", raising=False)
        monkeypatch.delenv("PROVIDER_HTTP_TIMEOUT", raising=False)
        return seen

    def test_codex_side_calls_are_quick(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import researchkit.providers.codex_provider as mod

        seen = self._capture(monkeypatch, mod)
        p = mod.CodexProvider(model="gpt-6.1-sol")
        p.summarize_result("raw", "topic")
        p.generate_keywords("topic", 7)
        p._exec("research", web_search=True, label="codex:web")
        assert seen == [300.0, 300.0, 1800.0]

    def test_agy_side_calls_are_quick(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import researchkit.providers.antigravity_provider as mod

        seen = self._capture(monkeypatch, mod)
        p = mod.AntigravityProvider(model="gemini-3.8-flash-high")
        p.summarize_result("raw", "topic")
        p._run_cli("research", "agy.print:web")
        assert seen[0] == 300.0 and seen[-1] == 1800.0


class TestPresetRunDefaults:
    """PLAN 1.6: harness presets declare their providers and site research."""

    def test_harness_fast_alone_is_zero_key_and_time_boxed(self) -> None:
        from researchkit.service import SocialResearchService

        svc = SocialResearchService()
        providers, site = svc.resolve_run_defaults("harness-fast", None, None)
        assert {"openai", "claude", "gemini", "grok", "kimi"} <= set(providers)
        assert not {"perplexity", "tavily", "brave", "exa"} & set(providers)
        assert site is False

    def test_harness_fast_researches_on_flagships_and_keeps_bulk_on_sonnet(
        self,
    ) -> None:
        from researchkit.publish import _bulk, _writers
        from researchkit.system_config import SystemConfigManager

        em = SystemConfigManager().resolve_effective_models("harness-fast")
        assert em.openai == "codex:gpt-6.3-astra:fast"
        assert em.claude == "claude:claude-opus-5-6"
        assert _bulk(em)[0] == _writers(em)[0] == "claude-sonnet-5-6"
        assert not em.plugin_models  # `ledger` is a built-in slot

    def test_bulk_calls_default_to_the_claude_slot(self) -> None:
        from dataclasses import replace

        from researchkit.publish import _bulk
        from researchkit.system_config import SystemConfigManager

        em = SystemConfigManager().resolve_effective_models("harness-optimal")
        assert _bulk(em)[0] == em.claude.removeprefix("claude:")
        # Spelling out the default keeps the fingerprint; changing it does not.
        assert replace(em, ledger=em.claude).fingerprint() == em.fingerprint()
        other = replace(em, ledger="claude:claude-haiku-5-5")
        assert other.fingerprint() != em.fingerprint()

    def test_caller_wins_over_preset(self) -> None:
        from researchkit.service import SocialResearchService

        svc = SocialResearchService()
        providers, site = svc.resolve_run_defaults("harness", ["grok"], True)
        assert providers == ["grok"] and site is True

    def test_api_presets_keep_their_defaults(self) -> None:
        from researchkit.service import DEFAULT_PROVIDERS, SocialResearchService

        providers, site = SocialResearchService().resolve_run_defaults(
            "default", None, None
        )
        assert providers == list(DEFAULT_PROVIDERS) and site is True


def test_cli_providers_default_defers_to_the_preset() -> None:
    """Live validation (2026-10-21) found `--providers` defaulting to the API
    list, so `--preset harness-fast` silently ran openai/perplexity slots."""
    import argparse

    from researchkit.cli import _add_research_args
    from researchkit.service import SocialResearchService

    parser = argparse.ArgumentParser()
    _add_research_args(parser)
    args = parser.parse_args(["--preset", "harness-fast"])
    assert args.providers is None
    providers, _ = SocialResearchService().resolve_run_defaults(
        "harness-fast", args.providers, None
    )
    assert "kimi" in providers and "perplexity" not in providers


def test_codex_fast_mode_is_a_tier_not_part_of_the_model_id() -> None:
    from researchkit.providers.codex_provider import CodexProvider, codex_model_args

    fast = ["-m", "gpt-6.3-astra", "-c", "service_tier=fast"]
    effort = ["-c", "model_reasoning_effort=medium"]
    assert codex_model_args("gpt-6.3-astra:fast", "medium") == [*fast, *effort]
    assert codex_model_args("gpt-6.3-astra", None) == ["-m", "gpt-6.3-astra"]
    assert codex_model_args(None, None) == []
    provider = CodexProvider(model="gpt-6.3-astra:fast", reasoning_effort="medium")
    cmd = provider._build_cmd(web_search=True)
    assert cmd[-7:] == [*fast, *effort, "-"]
    # What a run reports says it ran fast.
    assert provider._model_label == "codex:gpt-6.3-astra:fast"


def test_github_search_uses_short_queries_and_is_issue(monkeypatch) -> None:
    from researchkit.providers import github_provider as gp

    seen: list[str] = []

    class _Resp:
        status_code = 200

        def raise_for_status(self) -> None: ...

        def json(self) -> dict[str, object]:
            return {"items": []}

    def fake_get(url: str, **kw: object) -> _Resp:
        seen.append(str(kw["params"]["q"]))  # type: ignore[index]
        return _Resp()

    monkeypatch.setattr(gp.requests, "get", fake_get)
    p = gp.GitHubProvider(keywords=["ESLint vs Biome vs Oxlint 2026"])
    p._search_github_api(p._resolve_keywords("Node linting"), 30)
    assert "ESLint Biome Oxlint pushed:>" in " | ".join(seen)
    assert all("vs" not in q.split() for q in seen)
    assert any(" is:issue " in q for q in seen)
