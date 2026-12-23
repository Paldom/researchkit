"""OpenAI provider variant that runs via the Codex CLI in non-interactive mode.

Instead of calling the OpenAI Responses API directly (see ``OpenAIProvider``),
this provider shells out to ``codex exec`` with web search enabled. The main
draw is auth/billing: when Codex is "Logged in using ChatGPT", queries run
against the ChatGPT subscription rather than per-token API billing.

Selecting it: set the ``openai`` model in ``models.yaml`` to ``codex`` (Codex
default model) or ``codex:<model>`` (e.g. ``codex:gpt-5.5``). The aggregator
routes the OpenAI step to this provider whenever :func:`is_codex_model` matches.
It still reports ``provider_name = "openai"`` so it slots into the existing
"openai" provider slot; the run is differentiated by its ``model`` field, which
is reported as ``codex:<model>`` / ``codex:default``.

Citations. The ``codex exec --json`` JSONL stream emits ``web_search`` items
containing only the *search queries* plus a handful of explicitly-opened page
URLs (``action.type == "other"``); it does NOT return the structured
``url_citation`` annotations (url + title + snippet) the Responses API exposes.
We recover source URLs from those opened pages plus URLs cited inline in the
final message, then backfill page titles with a best-effort ``<title>`` scrape
so sources carry titles like the Responses API path.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from typing import Any

from researchkit.network_retry import with_network_retry
from researchkit.providers.base import (
    CLI_QUICK_TIMEOUT,
    BaseProvider,
    CliText,
    ProviderResult,
    Source,
    SourceType,
    cli_harness_timeout,
    depth_of,
    get_base_system_prompt,
    get_user_prompt,
    get_web_system_prompt,
    get_web_user_prompt,
    run_branches,
    salvage_timeout,
)
from researchkit.safe_io import (
    extract_urls_balanced,
    run_subprocess,
    scrubbed_env,
)

logger = logging.getLogger(__name__)

# Appended to research prompts so the answer carries a parseable citation
# list — the headless CLIs return no citation array, and without the nudge
# they often cite few or zero URLs (the agy/kimi providers ship the same
# instruction; citation yield is the product).
_DEEP_CONTRACT = (
    "\n\nWork in rounds before answering: list the sub-questions this topic "
    "needs answered; search for each; open and read the primary pages (docs, "
    "papers, repos, the original post) rather than coverage of them; note what "
    "is still unanswered or contradicted; then run one more search-and-read "
    "round on exactly those gaps. Report what each round established."
)
_SOURCES_INSTRUCTION = (
    "\n\nAt the very end, add a '## Sources' section listing EVERY web source "
    "you used, one per line as a markdown link: - [title](url)."
)


def is_codex_model(model: str | None) -> bool:
    """Return ``True`` when ``model`` selects the Codex-CLI path.

    Matches ``codex`` and ``codex:<model>`` (case-insensitive).
    """
    if not model:
        return False
    return model.lower().split(":", 1)[0].strip() == "codex"


def codex_underlying_model(model: str | None) -> str | None:
    """Extract the underlying model from a ``codex`` spec.

    ``"codex:gpt-5.5"`` -> ``"gpt-5.5"``; ``"codex"`` -> ``None`` (Codex default).
    """
    if not model:
        return None
    parts = model.split(":", 1)
    if len(parts) == 2 and parts[1].strip():
        return parts[1].strip()
    return None


def codex_model_args(model: str | None, effort: str | None) -> list[str]:
    """``codex exec`` flags for an underlying model and reasoning effort.

    ``<model>:fast`` runs the model in Codex's fast mode: quicker answers for
    more of the plan's usage. Codex ignores the tier on a model without one.
    """
    base = (model or "").removesuffix(":fast")
    args = ["-m", base] if base else []
    if base != (model or ""):
        args += ["-c", "service_tier=fast"]
    if effort:
        args += ["-c", f"model_reasoning_effort={effort}"]
    return args


def _clean_url(url: str) -> str:
    """Strip trailing punctuation that regex/markdown commonly leaves attached."""
    return url.rstrip(".,;:)]}>\"'")


class CodexProvider(BaseProvider):
    """OpenAI-via-``codex exec`` provider with web search.

    Mirrors :class:`OpenAIProvider`'s social/web dual-query shape so results are
    directly comparable, but sources come from the Codex JSONL stream + inline
    citations (titles backfilled) rather than structured annotations.
    """

    @property
    def quota_pool(self) -> str:
        """Subscription allowance this harness bills."""
        return "codex"

    # Subclass knobs: GrokCliProvider reuses this provider's whole research
    # shape and overrides only command construction + output parsing.
    _label_prefix = "codex.exec"
    _error_prefix = "Codex exec"

    def __init__(
        self,
        api_key: str | None = None,  # accepted for parity; unused (Codex handles auth)
        sources: set[str] | None = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
        codex_bin: str = "codex",
        provider_name: str = "openai",
    ) -> None:
        """Initialize the Codex provider.

        Args:
            api_key: Ignored — Codex resolves its own auth (ChatGPT login or
                ``CODEX_API_KEY``). Present only for constructor parity.
            sources: Set of sources to query ("social", "web", or both).
            model: Underlying model passed to ``codex exec -m`` (None = default).
            reasoning_effort: "low" | "medium" | "high" -> ``model_reasoning_effort``.
            codex_bin: Path/name of the Codex CLI binary.
            provider_name: Slot this provider reports as. Defaults to "openai"
                so it drops into the aggregator's OpenAI slot; the codex marker
                lives in the reported ``model`` field instead.
        """
        self.provider_name = provider_name
        self.sources = sources or {"social", "web"}
        self.model_name = model or ""
        self.reasoning_effort = reasoning_effort
        self.codex_bin = codex_bin
        # ponytail: experiment knob for the PLAN 3.8 deep A/B, Codex only (the
        # CLI subclasses build their own commands). Promote to a preset option
        # only if it wins the rubric without a support drop.
        self._deep = (
            os.getenv("RESEARCHKIT_DEPTH", "").lower() == "deep"
            and type(self) is CodexProvider
        )
        if self._deep:
            self.reasoning_effort = "xhigh"

    @property
    def _model_label(self) -> str:
        """Differentiated model string reported on results."""
        return f"codex:{self.model_name}" if self.model_name else "codex:default"

    def _build_cmd(self, web_search: bool) -> list[str]:
        """Assemble the ``codex exec`` command (prompt is fed via stdin)."""
        cmd = [
            self.codex_bin,
            "exec",
            "--json",
            "--ephemeral",
            "--skip-git-repo-check",
            "-s",
            "read-only",
        ]
        if web_search:
            cmd += ["-c", "tools.web_search=true"]
            if self._deep:  # fresh pages, not the search cache
                cmd += ["-c", 'web_search="live"']
        cmd += codex_model_args(self.model_name, self.reasoning_effort)
        cmd += ["-"]  # read prompt from stdin
        return cmd

    @staticmethod
    def _parse_jsonl(stdout: str) -> tuple[str, list[str]]:
        """Parse the Codex JSONL stream into (final_text, opened_urls).

        ``opened_urls`` are URLs the model explicitly fetched (web_search items
        with ``action.type == "other"``). The final text is the last
        ``agent_message`` item.
        """
        text = ""
        opened: list[str] = []
        searches = 0
        messages = 0
        for line in stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                evt = json.loads(line)
            except json.JSONDecodeError:
                continue
            if evt.get("type") != "item.completed":
                continue
            item = evt.get("item") or {}
            itype = item.get("item_type") or item.get("type")
            if itype == "agent_message":
                text = item.get("text") or text
                messages += 1
            elif itype == "web_search":
                action = item.get("action") or {}
                if action.get("type") != "other":
                    searches += 1
                else:
                    q = item.get("query") or ""
                    if q.startswith("http"):
                        opened.append(_clean_url(q))
        depth = {
            "searches": searches,
            "pages_read": len(set(opened)),
            "messages": messages,
            "stop_reason": "complete",
        }
        return CliText.make(text, **depth), opened

    @staticmethod
    def _error_detail(proc: subprocess.CompletedProcess[str]) -> str:
        """Best human-readable failure reason for a failed ``codex exec``.

        Codex reports errors (usage limits, auth) as ``{"type": "error"}`` /
        ``turn.failed`` events in the stdout JSONL stream with an EMPTY
        stderr — surfacing only stderr produced blank error messages.
        """
        if proc.stderr and proc.stderr.strip():
            return proc.stderr.strip()[-500:]
        for line in reversed(proc.stdout.splitlines()):
            try:
                evt = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(evt, dict):
                continue
            if isinstance(evt.get("error"), dict) and evt["error"].get("message"):
                return str(evt["error"]["message"])[:500]
            if evt.get("type") == "error" and evt.get("message"):
                return str(evt["message"])[:500]
        return proc.stdout.strip()[-300:] or "(no output)"

    def _exec(
        self, prompt: str, *, web_search: bool, label: str, quick: bool = False
    ) -> tuple[str, list[str]]:
        """Run one ``codex exec`` invocation; return (final_text, opened_urls)."""
        cmd = self._build_cmd(web_search)
        # Side calls (keywords, summaries) get the short budget; research keeps
        # the full one.
        timeout = (
            cli_harness_timeout(CLI_QUICK_TIMEOUT) if quick else cli_harness_timeout()
        )

        def _call() -> subprocess.CompletedProcess[str]:
            # Own process group + kill-on-timeout (C2), UTF-8 decode (L26), and a
            # scrubbed env so untrusted web content can't exfiltrate other
            # providers' API keys — Codex auths via ChatGPT login / its own
            # OPENAI_API_KEY, so only that is kept. (Review M7.)
            proc = run_subprocess(
                cmd,
                input=prompt,
                timeout=timeout,
                env=scrubbed_env(keep=frozenset({"OPENAI_API_KEY"})),
            )
            if proc.returncode != 0:
                raise RuntimeError(
                    f"codex exec failed (exit {proc.returncode}): "
                    f"{self._error_detail(proc)}"
                )
            return proc

        try:
            proc = with_network_retry(_call, label=label, provider=self.provider_name)
        except subprocess.TimeoutExpired as e:
            salvaged = None if quick else salvage_timeout(e, self._parse_jsonl)
            if salvaged is None:
                raise
            logger.warning(f"{label}: deadline hit, keeping the partial answer")
            return salvaged
        return self._parse_jsonl(proc.stdout)

    def _extract_sources(
        self, text: str, opened_urls: list[str], source_type: SourceType
    ) -> list[Source]:
        """Build Source objects from opened-page URLs + inline-cited URLs."""
        urls: list[str] = list(opened_urls)
        # Balanced-paren extraction keeps Wikipedia-style ..._(genus) URLs intact
        # (the old _URL_RE excluded ')' and truncated them). (Review S3.)
        urls += extract_urls_balanced(text)
        seen: set[str] = set()
        sources: list[Source] = []
        for url in urls:
            if not url or url in seen:
                continue
            seen.add(url)
            sources.append(Source(url=url, title=None, source_type=source_type))
        return sources

    def _run_query(
        self, system_prompt: str, user_prompt: str, label: str
    ) -> tuple[str, list[str]]:
        """Run one web-search query (Codex has no system role, so prompts join)."""
        contract = _DEEP_CONTRACT if self._deep else ""
        return self._exec(
            f"{system_prompt}\n\n{user_prompt}{contract}{_SOURCES_INSTRUCTION}",
            web_search=True,
            label=label,
        )

    def fetch_insights(self, topic: str, days: int) -> ProviderResult:
        """Fetch insights via ``codex exec`` based on configured sources."""
        self._log_start()

        if not shutil.which(self.codex_bin):
            return self._create_error_result(f"{self.codex_bin} CLI not found on PATH")

        try:
            sources: list[Source] = []
            meta: dict[str, Any] = {}
            sections: list[str] = []

            # Social and web run concurrently, each kept on its own: a failed
            # web branch no longer discards a paid social answer.
            branches: dict[str, Any] = {}
            if "social" in self.sources:
                self._log_query("social")
                branches["social"] = lambda: self._run_query(
                    system_prompt=get_base_system_prompt(days),
                    user_prompt=get_user_prompt(topic, days),
                    label=f"{self._label_prefix}:social",
                )
            if "web" in self.sources:
                self._log_query("web")
                branches["web"] = lambda: self._run_query(
                    system_prompt=get_web_system_prompt(days),
                    user_prompt=get_web_user_prompt(topic, days),
                    label=f"{self._label_prefix}:web",
                )
            outcomes = run_branches(branches)
            errors = {
                name: str(out)
                for name, out in outcomes.items()
                if isinstance(out, BaseException)
            }
            if errors and len(errors) == len(outcomes):
                raise RuntimeError("; ".join(f"{n}: {e}" for n, e in errors.items()))
            for name, heading, kind in (
                ("social", "Social Media Analysis", SourceType.SOCIAL),
                ("web", "Web Research Analysis", SourceType.WEB),
            ):
                out = outcomes.get(name)
                if out is None or isinstance(out, BaseException):
                    continue
                text, opened = out
                if getattr(text, "partial", False):
                    meta["partial"] = True
                    meta.setdefault("partial_branches", []).append(name)
                branch_sources = self._extract_sources(text, opened, kind)
                read = set(opened)
                meta.setdefault("depth", {})[name] = {
                    **depth_of(text),
                    # Cited but never opened: provenance is the model's word.
                    "cited_not_read": sum(
                        1 for src in branch_sources if src.url not in read
                    )
                    if read
                    else "unknown",
                }
                sources.extend(branch_sources)
                meta[f"{name}_opened_urls"] = opened
                sections.append(f"# {heading}\n\n{text}")
            if errors:
                meta["branch_errors"] = errors

            # No title backfill: materials fetch every cited page anyway and
            # derive its title there (PLAN 3.3); fetching twice cost time.
            combined_text = "\n\n---\n\n".join(sections)
            self._log_done(len(sources), len(combined_text))

            return ProviderResult(
                provider=self.provider_name,
                model=self._model_label,
                raw_text=combined_text,
                sources=sources,
                meta=meta,
            )

        except Exception as e:
            return self._create_error_result(f"{self._error_prefix} error: {e}")

    def generate_keywords(self, topic: str, days: int, context: str = "") -> list[str]:
        """Generate keywords via ``codex exec`` (no web search)."""
        if not shutil.which(self.codex_bin):
            return []
        try:
            from researchkit.keyword_synthesizer import parse_keyword_json
            from researchkit.prompts import (
                get_keyword_generation_system_prompt,
                get_keyword_generation_user_prompt,
            )

            system_prompt = get_keyword_generation_system_prompt()
            user_prompt = get_keyword_generation_user_prompt(topic, days, context)
            text, _ = self._exec(
                f"{system_prompt}\n\n{user_prompt}\n\nRespond ONLY with the JSON.",
                web_search=False,
                label=f"{self._label_prefix}:keywords",
                quick=True,
            )
            return parse_keyword_json(text)
        except Exception as e:
            logger.warning(f"{self._error_prefix} keyword generation failed: {e}")
            return []

    def summarize_result(self, raw_text: str, topic: str) -> str:
        """Summarize this provider's result via ``codex exec`` (no web search)."""
        if not shutil.which(self.codex_bin):
            return raw_text[:500] + "..." if len(raw_text) > 500 else raw_text

        system_prompt = """You are a precise summarizer. Your task is to distill social insight reports into their essential points.

Rules:
- Extract 5-8 key bullet points
- Preserve specific examples, quotes, or data points
- Keep platform/source attributions
- Be concise but preserve critical details"""

        user_prompt = f"""Summarize this social insight report into 5-8 key bullet points:

**Topic:** {topic}

---
{raw_text}
---

Format as a markdown bullet list. Start each bullet with a bold label when appropriate (e.g., **Trend:**, **Sentiment:**, **Notable:**)."""

        try:
            text, _ = self._exec(
                f"{system_prompt}\n\n{user_prompt}",
                web_search=False,
                label=f"{self._label_prefix}:summarize",
                quick=True,
            )
            return text or (raw_text[:500] + "..." if len(raw_text) > 500 else raw_text)
        except Exception as e:
            return f"*Summarization failed: {e}*\n\n{raw_text[:500]}..."
