"""GLM provider variant that runs via the pi coding agent in print mode.

Instead of calling the z.ai API per token (see ``GLMProvider``), this provider
shells out to ``pi -p --mode json`` on pi's stored z.ai login, which is a GLM
Coding Plan key: pi's ``zai`` provider calls the coding endpoint, so queries
bill the subscription. The same story as ``codex:``, ``agy:``, ``grokcli:``
and ``kimicli:``.

Selecting it: set the ``glm`` model in ``models.yaml`` to ``pi`` (pi's default
model) or ``pi:<model>`` (e.g. ``pi:glm-5.4``; ``pi --list-models zai`` lists
the ids). The glm slot routes here whenever :func:`is_pi_model` matches; it
still reports ``provider_name = "glm"`` and is told apart by its ``model``.

Headless notes (verified 2026-12-05, pi 1.8.0):

- pi has no web search of its own (its tools are bash, read, edit, write).
  Research uses z.ai's two MCP servers, which the Coding Plan key opens:
  ``web_search_prime`` (search) and ``webReader`` (open a page).
- The tools a call may use are an allowlist: research gets exactly those two
  MCP tools, keyword and summary calls get none. No shell and no file tool is
  ever offered, so a planted instruction has nothing to run.
- Every call runs in a throwaway ``--agent-dir``: the user's pi settings,
  extensions, skills, sessions and MCP servers are neither read nor written.
  The directory holds one ``mcp.json`` whose header names ``${ZAI_API_KEY}``;
  the key itself is only ever in the child's environment, never on disk or on
  the command line.
- The key is the one ``pi auth login zai`` stored. It is read with the
  environment scrubbed, so a pay-per-token ``ZAI_API_KEY`` in researchkit's own
  environment is never the one that gets used.

Citations: opened pages come from the event stream (``webReader`` calls), the
rest from URLs cited inline, as in :class:`CodexProvider`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from researchkit.network_retry import with_network_retry
from researchkit.providers.base import (
    CLI_QUICK_TIMEOUT,
    CliText,
    cli_harness_timeout,
    salvage_timeout,
)
from researchkit.providers.codex_provider import CodexProvider
from researchkit.safe_io import run_subprocess, scrubbed_env

PI_PROVIDER = "zai"  # pi's name for the GLM Coding Plan
KEY_ENV = "ZAI_API_KEY"  # the variable pi's zai provider reads
_SEARCH, _READER = "zsearch", "zreader"
_MCP = {
    "mcpServers": {
        name: {
            "url": f"https://api.z.ai/api/mcp/{path}/mcp",
            "headers": {"Authorization": f"Bearer ${{{KEY_ENV}}}"},
            "exposure": "direct",
        }
        for name, path in ((_SEARCH, "web_search_prime"), (_READER, "web_reader"))
    }
}
_SYSTEM = "You are a research assistant. Answer from what you find; cite URLs."
# pi's levels; an effort it does not know falls back to its own default.
_THINKING = frozenset({"off", "minimal", "low", "medium", "high", "xhigh", "max"})


def is_pi_model(model: str | None) -> bool:
    """Return ``True`` when ``model`` selects the pi path (``pi``, ``pi:<id>``)."""
    if not model:
        return False
    return model.lower().split(":", 1)[0].strip() == "pi"


def pi_underlying_model(model: str | None) -> str | None:
    """``"pi:glm-5.4"`` -> ``"glm-5.4"``; ``"pi"`` -> ``None`` (pi's default)."""
    if not model:
        return None
    parts = model.split(":", 1)
    if len(parts) == 2 and parts[1].strip():
        return parts[1].strip()
    return None


def _block_texts(message: dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    return "".join(
        str(block.get("text") or "")
        for block in content or []
        if isinstance(block, dict) and block.get("type") == "text"
    )


class PiProvider(CodexProvider):
    """GLM-via-``pi -p`` provider with z.ai web search.

    Subclasses :class:`CodexProvider` for its whole research shape; only the
    command line, the environment and the output parsing differ.
    """

    @property
    def quota_pool(self) -> str:
        """Subscription allowance this harness bills."""
        return "pi"

    _label_prefix = "pi"
    _error_prefix = "pi"

    def __init__(
        self,
        sources: set[str] | None = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
        pi_bin: str = "pi",
        provider_name: str = "glm",
    ) -> None:
        """Initialize the pi provider.

        Args:
            sources: Set of sources to query ("social", "web", or both).
            model: z.ai model id passed as ``--model zai/<id>`` (None = pi's
                default model for z.ai).
            reasoning_effort: Passed as ``--thinking`` when pi knows the level.
            pi_bin: Path/name of the pi binary.
            provider_name: Slot this provider reports as (default "glm").
        """
        super().__init__(
            sources=sources,
            model=model,
            reasoning_effort=reasoning_effort,
            codex_bin=pi_bin,  # inherited which()-availability checks use this
            provider_name=provider_name,
        )

    @property
    def _model_label(self) -> str:
        """Differentiated model string reported on results."""
        return f"pi:{self.model_name}" if self.model_name else "pi:default"

    def _build_cmd(self, web_search: bool) -> list[str]:
        """The print-mode command, without ``--agent-dir`` (added per call)."""
        cmd = [
            self.codex_bin,
            "-p",
            "--mode",
            "json",
            "--no-session",
            "--no-context-files",
            "--no-skills",
            "--no-prompt-templates",
            "--system-prompt",
            _SYSTEM,
            "--provider",
            PI_PROVIDER,
        ]
        if self.model_name:
            cmd += ["--model", self.model_name]
        if (self.reasoning_effort or "").lower() in _THINKING:
            cmd += ["--thinking", str(self.reasoning_effort).lower()]
        if web_search:
            # An allowlist: these two MCP tools and nothing built in.
            cmd += ["--tools", f"mcp__{_SEARCH}__*,mcp__{_READER}__*"]
        else:
            cmd += ["--no-tools", "--no-mcp"]
        return cmd

    def _stored_key(self) -> str:
        """The key ``pi auth login zai`` stored, read with the env scrubbed."""
        proc = run_subprocess(
            [self.codex_bin, "auth", "print-api-key", "--provider", PI_PROVIDER],
            timeout=30.0,
            env=scrubbed_env(),
        )
        key = (proc.stdout or "").strip()
        if proc.returncode != 0 or not key:
            raise RuntimeError(
                "pi has no z.ai login (run: pi auth login zai --api-key)"
            )
        return key

    @staticmethod
    def _parse_output(stdout: str) -> tuple[str, list[str]]:
        """Parse pi's JSONL events into (final_text, opened_urls).

        The answer is the last assistant message that carries text. An
        assistant message that ended in an error raises, so a rate limit
        reaches the retry policy's phrase matching.
        """
        text = ""
        opened: list[str] = []
        searches = 0
        for line in stdout.split("\n"):
            try:
                evt = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(evt, dict):
                continue
            kind = evt.get("type")
            if kind == "tool_execution_start":
                name = str(evt.get("toolName") or "")
                args = evt.get("args") if isinstance(evt.get("args"), dict) else {}
                if name.startswith(f"mcp__{_SEARCH}__"):
                    searches += 1
                elif name.startswith(f"mcp__{_READER}__"):
                    url = str(args.get("url") or "")
                    if url.startswith("http"):
                        opened.append(url)
            elif kind == "message_end":
                message = evt.get("message")
                if not isinstance(message, dict) or message.get("role") != "assistant":
                    continue
                if message.get("stopReason") == "error" or message.get("errorMessage"):
                    raise RuntimeError(
                        f"pi error: {message.get('errorMessage') or 'model call failed'}"
                    )
                text = _block_texts(message).strip() or text
        return CliText.make(
            text,
            searches=searches,
            pages_read=len(set(opened)),
            stop_reason="complete",
        ), opened

    def _exec(
        self, prompt: str, *, web_search: bool, label: str, quick: bool = False
    ) -> tuple[str, list[str]]:
        """Run one ``pi -p`` invocation; return (final_text, opened_urls)."""
        timeout = (
            cli_harness_timeout(CLI_QUICK_TIMEOUT) if quick else cli_harness_timeout()
        )
        key = self._stored_key()
        agent_dir = Path(tempfile.mkdtemp(prefix="researchkit-pi-"))
        (agent_dir / "mcp.json").write_text(json.dumps(_MCP), encoding="utf-8")
        work = agent_dir / "work"  # neutral cwd: no project files, no AGENTS.md
        work.mkdir()
        cmd = [*self._build_cmd(web_search), "--agent-dir", str(agent_dir)]

        def _call() -> tuple[str, list[str]]:
            proc = run_subprocess(
                cmd,
                input=prompt,  # pi prepends piped stdin to the prompt
                timeout=timeout,
                env={**scrubbed_env(), KEY_ENV: key},
                cwd=str(work),
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "").strip()
                raise RuntimeError(
                    f"pi failed (exit {proc.returncode}): {detail[-500:]}"
                )
            parsed = self._parse_output(proc.stdout)
            if not parsed[0]:
                raise RuntimeError("pi returned no answer text")
            return parsed

        try:
            return with_network_retry(_call, label=label, provider=self.provider_name)
        except subprocess.TimeoutExpired as e:
            salvaged = None if quick else salvage_timeout(e, self._parse_output)
            if salvaged is None:
                raise
            return salvaged
        finally:
            shutil.rmtree(agent_dir, ignore_errors=True)
