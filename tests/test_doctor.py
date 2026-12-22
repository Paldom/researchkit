"""Tests for the `researchkit doctor` preflight and its CLI routing."""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

import researchkit.doctor as doctor_mod
from researchkit.doctor import (
    CheckResult,
    _check_api_key,
    _check_spec,
    _CliProbe,
    format_report,
    run_doctor,
)


def _proc(rc: int, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(["x"], rc, stdout=stdout, stderr=stderr)


class TestCliProbe:
    def test_listable_model_present_and_missing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(doctor_mod.shutil, "which", lambda _: "/bin/grok")
        calls: list[list[str]] = []

        def run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess:
            calls.append(cmd)
            return _proc(0, stdout="Available models:\n  * grok-4.5 (default)\n")

        monkeypatch.setattr(doctor_mod, "run_subprocess", run)
        probe = _CliProbe()
        assert probe.check_listable("grok", ["models"], "grok-4.5")[0] == "ok"
        status, detail = probe.check_listable("grok", ["models"], "grok-build")
        assert status == "fail" and "grok-build" in detail
        assert len(calls) == 1  # the list command runs once per binary (cached)

    def test_model_match_is_whole_token_not_substring(self) -> None:
        from researchkit.doctor import _model_listed

        # A dead `grok-4` pin must NOT pass because `grok-4.5`/-fast is listed.
        assert not _model_listed("grok-4", "Available:\n  grok-4.5\n  grok-4-fast\n")
        assert _model_listed("grok-4.5", "Available:\n  * grok-4.5 (default)\n")
        # Display names with spaces/parens match exactly, not partially.
        listing = "Gemini 3.5 Flash (Medium)\nGemini 3.5 Flash (High)\n"
        assert _model_listed("Gemini 3.5 Flash (High)", listing)
        assert not _model_listed("Gemini 3.5 Flash", listing)

    def test_listable_failures(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(doctor_mod.shutil, "which", lambda _: None)
        probe = _CliProbe()
        assert probe.check_listable("grok", ["models"], None)[0] == "fail"

        monkeypatch.setattr(doctor_mod.shutil, "which", lambda _: "/bin/agy")
        monkeypatch.setattr(
            doctor_mod,
            "run_subprocess",
            lambda *a, **k: _proc(1, stderr="not logged in"),
        )
        status, detail = _CliProbe().check_listable("agy", ["models"], "X")
        assert status == "fail" and "not logged in" in detail

    def test_listable_spawn_exception(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(doctor_mod.shutil, "which", lambda _: "/bin/grok")

        def boom(*a: Any, **k: Any) -> subprocess.CompletedProcess:
            raise TimeoutError("timed out")

        monkeypatch.setattr(doctor_mod, "run_subprocess", boom)
        status, detail = _CliProbe().check_listable("grok", ["models"], None)
        assert status == "fail" and "timed out" in detail

    def test_binary_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(doctor_mod.shutil, "which", lambda _: "/bin/kimi")
        assert _CliProbe().check_binary_only("kimi", "installed") == (
            "ok",
            "installed",
        )
        monkeypatch.setattr(doctor_mod.shutil, "which", lambda _: None)
        assert _CliProbe().check_binary_only("kimi", "installed")[0] == "fail"


class TestApiKeyChecks:
    def test_key_present_warn_and_fail(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PERPLEXITY_API_KEY", "k")
        ok = _check_api_key(
            "perplexity", "sonar", ("PERPLEXITY_API_KEY",), skippable=True
        )
        assert ok.status == "ok" and "PERPLEXITY_API_KEY" in ok.detail

        monkeypatch.delenv("PERPLEXITY_API_KEY", raising=False)
        warn = _check_api_key(
            "perplexity", "sonar", ("PERPLEXITY_API_KEY",), skippable=True
        )
        assert warn.status == "warn" and "skipped" in warn.detail
        fail = _check_api_key(
            "summarizer", "sonar", ("PERPLEXITY_API_KEY",), skippable=False
        )
        assert fail.status == "fail"


class TestSpecRouting:
    def test_cli_specs_route_to_their_binaries(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(doctor_mod.shutil, "which", lambda b: f"/bin/{b}")
        monkeypatch.setattr(
            doctor_mod,
            "run_subprocess",
            lambda cmd, **k: _proc(
                0, stdout="grok-4.6\ngemini-3.8-flash-high\tGemini 3.8 Flash (High)\n"
            ),
        )
        probe = _CliProbe()
        assert _check_spec("grok", "grokcli:grok-4.6@high", probe).status == "ok"
        # `agy models` prints `<id>\t<display name>`; the id is what --model takes.
        assert _check_spec("gemini", "agy:gemini-3.8-flash-high", probe).status == "ok"
        assert _check_spec("openai", "codex:gpt-5.6-sol@xhigh", probe).status == "ok"
        assert _check_spec("kimi", "kimicli:kimi-code/k3", probe).status == "ok"
        assert _check_spec("m", "copilot:gemini-4-neon@medium", probe).status == "ok"
        assert _check_spec("claude", "claude:claude-opus-5", probe).status == "ok"
        assert _check_spec("claude", "deep:claude-sonnet-5", probe).status == "ok"

    def test_pi_spec_needs_a_listed_model_and_a_zai_login(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(doctor_mod.shutil, "which", lambda b: f"/bin/{b}")
        login = {"code": 0}

        def run(cmd: list[str], **k: object) -> object:
            if cmd[1] == "auth":
                return _proc(login["code"], stdout="ready")
            return _proc(0, stdout="zai  glm-5.3  1M\nzai  glm-5.4  1M\n")

        monkeypatch.setattr(doctor_mod, "run_subprocess", run)
        assert _check_spec("glm", "pi:glm-5.4", _CliProbe()).status == "ok"
        dead = _check_spec("glm", "pi:glm-9", _CliProbe())
        assert dead.status == "fail" and "not in" in dead.detail
        login["code"] = 1
        out = _check_spec("glm", "pi:glm-5.4", _CliProbe())
        assert out.status == "fail" and "pi auth login zai" in out.detail

    def test_plain_id_routes_to_key_check(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("MOONSHOT_API_KEY", raising=False)
        monkeypatch.delenv("KIMI_API_KEY", raising=False)
        result = _check_spec("summarizer", "kimi-k2.6", _CliProbe())
        assert result.status == "fail" and "MOONSHOT_API_KEY" in result.detail
        monkeypatch.setenv("GEMINI_API_KEY", "k")
        assert _check_spec("summarizer", "gemini-3.5-flash", _CliProbe()).status == "ok"


class TestRunDoctorAndReport:
    def test_harness_preset_end_to_end(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(doctor_mod.shutil, "which", lambda b: f"/bin/{b}")
        monkeypatch.setattr(
            doctor_mod,
            "run_subprocess",
            lambda cmd, **k: _proc(
                0,
                stdout="grok-4.7\ngemini-4-hydrogen-medium\tGemini 4 Hydrogen (Medium)\n",
            ),
        )
        results = run_doctor("harness")
        slots = [r.slot for r in results]
        assert "kimi" in slots and "boss" in slots and "council[5]" in slots
        assert all(r.status != "fail" for r in results if r.slot.startswith("council"))

        report = format_report(results, "harness")
        assert "preset 'harness'" in report and "checks:" in report

    def test_dead_model_id_fails_loudly(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(doctor_mod.shutil, "which", lambda b: f"/bin/{b}")
        monkeypatch.setattr(
            doctor_mod,
            "run_subprocess",
            lambda cmd, **k: _proc(0, stdout="grok-4.6\n"),  # agy list lacks the model
        )
        results = run_doctor("harness")
        gemini = next(r for r in results if r.slot == "gemini")
        assert gemini.status == "fail" and "not in" in gemini.detail

    def test_missing_provider_binary_warns_but_dead_model_fails(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # kimi CLI absent -> the kimi PROVIDER slot warns (provider skipped);
        # a council member on the same broken spec still hard-fails.
        monkeypatch.setattr(
            doctor_mod.shutil, "which", lambda b: None if b == "kimi" else f"/bin/{b}"
        )
        monkeypatch.setattr(
            doctor_mod,
            "run_subprocess",
            lambda cmd, **k: _proc(
                0, stdout="grok-4.7\ngemini-3.8-flash-high\tGemini 3.8 Flash (High)\n"
            ),
        )
        results = run_doctor("harness")
        kimi_slot = next(r for r in results if r.slot == "kimi")
        assert kimi_slot.status == "warn" and "not found on PATH" in kimi_slot.detail
        kimi_member = next(r for r in results if r.slot == "council[5]")
        assert kimi_member.status == "fail"


class TestClaudeAuth:
    def _with_auth_json(self, monkeypatch: pytest.MonkeyPatch, payload: str) -> None:
        monkeypatch.setattr(doctor_mod.shutil, "which", lambda b: f"/bin/{b}")
        monkeypatch.setattr(
            doctor_mod,
            "run_subprocess",
            lambda cmd, **k: (
                _proc(0, stdout=payload)
                if cmd[1:] == ["auth", "status"]
                else _proc(0, stdout="grok-4.6\ngemini-3.8-flash-high\tG\n")
            ),
        )

    def test_logged_in(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._with_auth_json(
            monkeypatch,
            '{"loggedIn": true, "authMethod": "claude.ai", "subscriptionType": "max"}',
        )
        status, detail = _CliProbe().check_claude_auth()
        assert status == "ok" and detail == "logged in (claude.ai, max)"

    def test_logged_out_fails_the_claude_slot_and_writers(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The Oct 2026 outage: `claude auth status` said loggedIn=false for
        # nine days while doctor kept printing 18/18 ok.
        self._with_auth_json(monkeypatch, '{"loggedIn": false}')
        probe = _CliProbe()
        assert _check_spec("claude", "claude:claude-opus-5", probe).status == "fail"
        assert _check_spec("boss", "claude:claude-opus-5@xhigh", probe).status == "fail"
        writers = next(r for r in run_doctor("harness") if r.slot == "writers")
        assert writers.status == "fail" and "claude auth login" in writers.detail

    def test_non_json_output_is_unverifiable_not_a_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._with_auth_json(monkeypatch, "unknown command: auth")
        status, detail = _CliProbe().check_claude_auth()
        assert status == "ok" and "not verifiable" in detail

    def test_missing_binary_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(doctor_mod.shutil, "which", lambda b: None)
        assert _CliProbe().check_claude_auth()[0] == "fail"

    def test_api_billed_login_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # apiKeyHelper lives in Claude Code settings, out of the env scrub's reach.
        self._with_auth_json(
            monkeypatch,
            '{"loggedIn": true, "authMethod": "api_key", "apiKeySource": "apiKeyHelper"}',
        )
        status, detail = _CliProbe().check_claude_auth()
        assert status == "fail" and "apiKeyHelper" in detail

    def test_cloud_provider_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._with_auth_json(
            monkeypatch,
            '{"loggedIn": true, "authMethod": "claude.ai", "apiProvider": "bedrock"}',
        )
        status, detail = _CliProbe().check_claude_auth()
        assert status == "fail" and "bedrock" in detail

    def test_status_runs_with_the_subscription_env(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-x")
        seen: dict[str, Any] = {}

        def run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess:
            seen.update(kw)
            return _proc(0, stdout='{"loggedIn": true, "authMethod": "claude.ai"}')

        monkeypatch.setattr(doctor_mod, "run_subprocess", run)
        assert doctor_mod.claude_auth_status()[0] is True
        assert "ANTHROPIC_API_KEY" not in seen["env"]


class TestHarnessOnly:
    def test_pipeline_api_step_fails_and_api_only_provider_warns(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from dataclasses import replace

        from researchkit.system_config import SystemConfigManager

        em = replace(
            SystemConfigManager().resolve_effective_models("harness"),
            summarizer="gemini-3.8-flash",
            glm="glm-5.3",
        )
        results = [CheckResult("glm", "glm-5.3", "ok", "ZAI_API_KEY set")]
        out = {r.slot: r for r in doctor_mod._apply_harness_only(em, results)}
        assert out["glm"].status == "warn" and "refuses" in out["glm"].detail
        assert out["summarizer"].status == "fail"
        assert len(out) == 2  # glm replaced in place, summarizer appended

    def test_non_harness_preset_is_untouched(self) -> None:
        from researchkit.system_config import SystemConfigManager

        em = SystemConfigManager().resolve_effective_models("default")
        results = [CheckResult("glm", "glm-5.3", "ok")]
        assert doctor_mod._apply_harness_only(em, results) == results


class TestCliRouting:
    def test_every_subparser_is_in_the_instant_mode_guard(self) -> None:
        # A subcommand missing from SUBCOMMANDS silently becomes a PAID
        # instant research run on its own name (this bit `doctor` live).
        import argparse

        import researchkit.cli as cli

        parser = cli.create_parser()
        sub_actions = [
            a for a in parser._actions if isinstance(a, argparse._SubParsersAction)
        ]
        registered = set(sub_actions[0].choices)
        assert registered == set(cli.SUBCOMMANDS)

    def test_single_token_typo_refused_not_researched(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # The incident: `researchkit docter` must NOT become a paid run.
        import researchkit.cli as cli

        monkeypatch.setattr(cli.sys, "argv", ["researchkit", "docter"])
        assert cli.main() == 2
        err = capsys.readouterr().err
        assert "did you mean 'doctor'" in err
        # A multi-word topic is never mistaken for a typo'd subcommand.
        monkeypatch.setattr(cli.sys, "argv", ["researchkit", "docter visits trend"])
        monkeypatch.setattr(
            cli, "cmd_instant", lambda args, service, topic: 0, raising=True
        )
        assert cli.main() == 0

    def test_cmd_doctor_exit_codes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import argparse

        import researchkit.cli as cli

        results_ok = [CheckResult("openai", "x", "ok", "fine")]
        results_bad = [CheckResult("grok", "x", "fail", "dead id")]
        monkeypatch.setattr(doctor_mod, "run_doctor", lambda p: results_ok)
        args = argparse.Namespace(preset="harness")
        assert cli.cmd_doctor(args) == 0
        monkeypatch.setattr(doctor_mod, "run_doctor", lambda p: results_bad)
        assert cli.cmd_doctor(args) == 1


class TestProbe:
    def test_probe_classifies_and_dedupes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import researchkit.council as council

        calls: list[str] = []

        def fake(spec: str, system: str, user: str, **kw: Any) -> str:
            calls.append(spec)
            if spec.startswith("kimicli"):
                raise RuntimeError("429 You've reached your 5-hour usage limit")
            if spec.startswith("agy"):
                raise RuntimeError("timed out after 120 seconds")
            return "ok"

        monkeypatch.setattr(council, "complete_via_spec", fake)
        results = {r.spec: r for r in doctor_mod.run_probe("harness")}
        assert len(calls) == len(set(calls))  # each distinct spec probed once
        assert results["kimicli:kimi-code/k3.1-pro"].status == "fail"
        assert "quota" in results["kimicli:kimi-code/k3.1-pro"].detail
        assert results["agy:gemini-4-hydrogen-medium"].status == "warn"
        assert results["codex:gpt-6.3-astra"].status == "ok"
        # API slots are not probed unless asked (they bill tokens)
        assert not any(s.startswith(("gpt-", "glm-")) for s in calls)

    def test_probe_restores_timeout_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import os

        import researchkit.council as council

        monkeypatch.setenv("RESEARCHKIT_CLI_TIMEOUT", "777")
        monkeypatch.setattr(council, "complete_via_spec", lambda *a, **k: "ok")
        doctor_mod.run_probe("harness-fast")
        assert os.environ["RESEARCHKIT_CLI_TIMEOUT"] == "777"
