"""Tests for the concurrent provider fan-out (review M14, L1).

Previously the heart of the product — collect_async + _create_provider routing —
had zero coverage; the "integration" tests patched collect_async out entirely.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from researchkit.aggregator import InsightAggregator
from researchkit.providers import (
    AntigravityProvider,
    ClaudeProvider,
    CodexProvider,
    GrokCliProvider,
    OpenAIProvider,
)
from researchkit.providers.base import ProviderResult, Source, SourceType
from researchkit.system_config import EffectiveModels


class _StubProvider:
    def __init__(self, name: str, mode: str) -> None:
        self.provider_name = name
        self._name = name
        self._mode = mode

    def fetch_insights(self, topic: str, days: int) -> ProviderResult:
        if self._mode == "ok":
            return ProviderResult(
                provider=self._name,
                model="stub",
                raw_text="some findings",
                sources=[Source(url="https://x/1", source_type=SourceType.WEB)],
            )
        if self._mode == "error":
            return ProviderResult(
                provider=self._name, model="stub", raw_text="", error="soft failure"
            )
        raise RuntimeError("provider constructor/impl blew up")


def test_collect_async_keeps_all_providers_in_order() -> None:
    """A succeeding, a soft-failing, and a *raising* provider all appear in the
    result, in the requested order — the raising one is no longer dropped under
    an 'unknown' key. (Review M14, L1.)"""
    agg = InsightAggregator()
    stubs = {
        "openai": _StubProvider("openai", "ok"),
        "gemini": _StubProvider("gemini", "error"),
        "grok": _StubProvider("grok", "raise"),
    }
    agg._create_provider = lambda name, keywords=None: stubs[name]  # type: ignore[assignment]

    results = agg.collect_sync("some topic", 7, ["openai", "gemini", "grok"])

    assert [r.provider for r in results] == ["openai", "gemini", "grok"]
    assert results[0].is_success and results[0].raw_text == "some findings"
    assert not results[1].is_success and results[1].error == "soft failure"
    # The raising provider is captured, not silently dropped.
    assert not results[2].is_success
    assert "blew up" in (results[2].error or "")


def test_collect_async_empty_provider_list() -> None:
    agg = InsightAggregator()
    assert agg.collect_sync("t", 7, []) == []


def _effective(**overrides: object) -> EffectiveModels:
    base = EffectiveModels(
        openai="gpt-5.4-mini",
        gemini="gemini-3.5-flash",
        grok="grok-4.3",
        perplexity="sonar",
        tavily="tavily-search",
        claude="claude-sonnet-4-6",
        github="gpt-5.4-mini",
        glm="glm-5.2",
        kimi="kimi-k2.6",
        summarizer="gemini-3.5-flash",
        site_summarizer="gemini-3-flash-preview",
        improver="gpt-5.4-mini",
        reasoning_effort="low",
        perplexity_search_type="fast",
        tavily_search_depth="fast",
        claude_max_budget=5.0,
        preset_name="test",
    )
    return replace(base, **overrides)  # type: ignore[arg-type]


def test_create_provider_routes_codex_and_agy_and_deep() -> None:
    """codex:/agy:/deep: specs route to the CLI-backed provider classes; plain
    ids route to the API provider. (Review M14.)"""
    agg = InsightAggregator(
        effective_models=_effective(
            openai="codex:gpt-5.5",
            gemini="agy:gemini-3.5-flash",
            grok="grokcli:grok-build",
            claude="deep:claude-sonnet-5",
        )
    )
    assert isinstance(agg._create_provider("openai"), CodexProvider)
    assert isinstance(agg._create_provider("gemini"), AntigravityProvider)
    grok = agg._create_provider("grok")
    assert isinstance(grok, GrokCliProvider)
    assert grok.reasoning_effort == "low"  # preset knob flows through options
    claude = agg._create_provider("claude")
    assert isinstance(claude, ClaudeProvider) and claude.deep_research is True


def test_create_provider_routes_plain_ids() -> None:
    agg = InsightAggregator(effective_models=_effective())
    assert isinstance(agg._create_provider("openai"), OpenAIProvider)
    claude = agg._create_provider("claude")
    assert isinstance(claude, ClaudeProvider) and claude.deep_research is False


def test_create_provider_unknown_raises() -> None:
    agg = InsightAggregator()
    with pytest.raises(ValueError):
        agg._create_provider("nope")


class TestPartialResultsAndResume:
    """A killed run must keep what it paid for, and never buy it twice."""

    def test_sink_receives_each_result_as_it_lands(self) -> None:
        agg = InsightAggregator()
        stubs = {
            "openai": _StubProvider("openai", "ok"),
            "gemini": _StubProvider("gemini", "error"),
        }
        agg._create_provider = lambda name, keywords=None: stubs[name]  # type: ignore[assignment]
        saved: list[ProviderResult] = []
        agg.partial_sink = saved.append

        agg.collect_sync("t", 7, ["openai", "gemini"])

        # Failures are persisted too: resuming must not silently re-buy them
        # under the illusion they were never attempted.
        assert sorted(r.provider for r in saved) == ["gemini", "openai"]

    def test_a_failing_sink_never_loses_the_run(self) -> None:
        agg = InsightAggregator()
        agg._create_provider = lambda name, keywords=None: _StubProvider(name, "ok")  # type: ignore[assignment]

        def explode(result: ProviderResult) -> None:
            raise OSError("disk full")

        agg.partial_sink = explode
        results = agg.collect_sync("t", 7, ["openai"])
        assert results[0].is_success  # bookkeeping failure ≠ lost paid answer

    def test_preloaded_providers_are_not_queried_again(self) -> None:
        called: list[str] = []

        def _create(name: str, keywords: object = None) -> _StubProvider:
            called.append(name)
            return _StubProvider(name, "ok")

        restored = ProviderResult(
            provider="openai", model="stub", raw_text="already paid for"
        )
        agg = InsightAggregator(preloaded_results={"openai": restored})
        agg._create_provider = _create  # type: ignore[assignment]

        results = agg.collect_sync("t", 7, ["openai", "gemini"])

        assert called == ["gemini"], "a restored provider must not be re-queried"
        # Requested order is preserved across the resumed/fresh mix.
        assert [r.provider for r in results] == ["openai", "gemini"]
        assert results[0].raw_text == "already paid for"

    def test_all_providers_preloaded_skips_the_fan_out_entirely(self) -> None:
        restored = ProviderResult(provider="openai", model="stub", raw_text="cached")
        agg = InsightAggregator(preloaded_results={"openai": restored})
        agg._create_provider = lambda name, keywords=None: pytest.fail(  # type: ignore[assignment]
            "no provider should be constructed"
        )
        results = agg.collect_sync("t", 7, ["openai"])
        assert [r.raw_text for r in results] == ["cached"]


def test_exhausted_pool_is_skipped_and_quota_is_recorded() -> None:
    """A quota failure marks the pool; the next run skips it without calling
    the provider (PLAN 1.2)."""
    from researchkit.failures import exhausted_reason

    calls: list[str] = []

    class _Quota(_StubProvider):
        def fetch_insights(self, topic: str, days: int) -> ProviderResult:
            calls.append(self._name)
            return ProviderResult(
                provider=self._name,
                model="stub",
                raw_text="",
                error="You've hit your session limit · resets 10pm",
            )

    agg = InsightAggregator()
    agg._create_provider = lambda name, keywords=None: _Quota(name, "x")  # type: ignore[assignment]
    agg.collect_sync("t", 7, ["openai"])
    assert calls == ["openai"]
    assert exhausted_reason("openai-api")

    results = agg.collect_sync("t", 7, ["openai"])
    assert calls == ["openai"]  # not called again
    assert results[0].slot_state == "quota"
    assert "skipped" in (results[0].error or "")


def _entity_table(names: list[str]) -> str:
    rows = "".join(f"| {n} | tools | a tool | https://x/{n} |\n" for n in names)
    return (
        "## Entities mentioned\n| Entity | Category | What it is | URL |\n"
        f"|---|---|---|---|\n{rows}\n"
        "## Not covered\n- Chinese-language vendors\n- package registries\n\n"
        "## Sources\n- x\n"
    )


def test_gap_fill_asks_fast_harness_slots_for_the_missing_names() -> None:
    """A first pass that tabulated a field triggers one more web pass on the
    subscription slots, with the found names in the prompt; its answer and
    sources join the first result. An API-billed slot is never run twice."""
    from researchkit.prompts import get_web_system_prompt, get_web_user_prompt
    from researchkit.providers.base import cli_harness_timeout

    prompts: list[tuple[str, str]] = []
    second_pass_calls: list[tuple[str, float]] = []

    class _Field(_StubProvider):
        def __init__(self, name: str, pool: str) -> None:
            super().__init__(name, "ok")
            self.quota_pool = pool

        def fetch_insights(self, topic: str, days: int) -> ProviderResult:
            prompt = get_web_user_prompt(topic, days)
            prompts.append((self._name, prompt))
            second = "Second pass" in prompt
            if second:
                second_pass_calls.append(
                    (get_web_system_prompt(days), cli_harness_timeout())
                )
            names = ["Virtuoso", "Tool1"] if second else [f"Tool{i}" for i in range(8)]
            return ProviderResult(
                provider=self._name,
                model="stub",
                raw_text=_entity_table(names),
                sources=[
                    Source(url=f"https://x/{n}", source_type=SourceType.WEB)
                    for n in names[:2]
                ],
            )

    stubs = {"grok": _Field("grok", "grokcli"), "kimi": _Field("kimi", "kimi-api")}
    created: list[tuple[str, set[str] | None]] = []

    def create(
        name: str, keywords: object = None, sources: set[str] | None = None
    ) -> _Field:
        created.append((name, sources))
        return stubs[name]

    seen_by_summary: list[str] = []

    class _Summary:
        model = "stub"

        def create_meta_summary(
            self, topic: str, days: int, results: list[ProviderResult]
        ) -> str:
            seen_by_summary.extend(r.raw_text for r in results)
            return "meta"

    agg = InsightAggregator(summarizer=_Summary(), site_research_enabled=False)  # type: ignore[arg-type]
    agg._create_provider = create  # type: ignore[assignment]
    bundle = agg.collect_and_summarize_sync("Ontology", 180, ["kimi", "grok"])
    kimi, grok = bundle.provider_results

    # The second pass runs beside the summary and joins the results after it.
    assert not any("Virtuoso" in text for text in seen_by_summary)
    assert grok.meta["gap_fill"] == {"known": 8, "new": 1, "error": None}
    assert (
        "names the first pass missed" in grok.raw_text and "Virtuoso" in grok.raw_text
    )
    assert [s.url for s in grok.sources] == [
        "https://x/Tool0",
        "https://x/Tool1",
        "https://x/Virtuoso",
    ]
    assert "gap_fill" not in kimi.meta  # API-billed: one pass only
    second = [p for _, p in prompts if "Second pass" in p]
    assert len(second) == 1 and "- tools (8): Tool0, Tool1, Tool2" in second[0]
    # The only slot takes every slice of the field, an inventory-only system
    # prompt (not the news-shaped one), and a deadline.
    assert "enterprise suites" in second[0] and "older desktop" in second[0]
    # What the first pass said it missed is the second pass's first lead.
    assert "- Chinese-language vendors\n- package registries" in second[0]
    system, timeout = second_pass_calls[0]
    assert "Key Findings" not in system and "inventory" in system
    assert timeout == 600.0
    assert ("grok", {"web"}) in created
    assert "Second pass" not in get_web_user_prompt("Ontology", 180)  # scope ended
    assert "Key Findings" in get_web_system_prompt(180)
    assert cli_harness_timeout() > 600.0


def test_no_gap_fill_without_a_field() -> None:
    class _Summary:
        model = "stub"

        def create_meta_summary(self, *args: object) -> str:
            return "meta"

    agg = InsightAggregator(summarizer=_Summary(), site_research_enabled=False)  # type: ignore[arg-type]
    agg._create_provider = lambda name, keywords=None, sources=None: _StubProvider(  # type: ignore[assignment]
        name, "ok"
    )
    bundle = agg.collect_and_summarize_sync("a narrow question", 7, ["grok"])
    assert "gap_fill" not in bundle.provider_results[0].meta


def test_keyword_sources_get_seed_queries_and_llm_slots_do_not_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no user keywords, one quick call writes the queries the keyword
    sources search with; a sentence-long topic gives them nothing usable."""
    from researchkit.keyword_synthesizer import KeywordSynthesizer

    monkeypatch.setenv("RESEARCHKIT_SEED_QUERIES", "1")
    asked: list[str] = []

    def seed(
        self: KeywordSynthesizer, topic: str, days: int, count: int = 6
    ) -> list[str]:
        asked.append(topic)
        return ["query planning agents", "citation chasing"]

    monkeypatch.setattr(KeywordSynthesizer, "seed", seed)
    created: dict[str, object] = {}

    def create(
        name: str, keywords: list[str] | None = None, sources: object = None
    ) -> _StubProvider:
        created[name] = keywords
        return _StubProvider(name, "ok")

    agg = InsightAggregator()
    agg._create_provider = create  # type: ignore[assignment]
    agg.collect_sync("a long research brief", 30, ["grok", "hackernews", "arxiv"])
    assert asked == ["a long research brief"]  # one call for the whole run
    assert created["hackernews"] == ["query planning agents", "citation chasing"]
    assert created["arxiv"] == created["hackernews"]
    assert created["grok"] is None  # an LLM slot searches for itself

    # The user's own keywords win, and no model is asked.
    asked.clear()
    agg.collect_sync("brief", 30, ["hackernews"], keywords=["mine"])
    assert asked == [] and created["hackernews"] == ["mine"]


def test_failed_seed_queries_fall_back_to_the_topic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from researchkit.keyword_synthesizer import KeywordSynthesizer

    monkeypatch.setenv("RESEARCHKIT_SEED_QUERIES", "1")

    def boom(
        self: KeywordSynthesizer, topic: str, days: int, count: int = 6
    ) -> list[str]:
        raise RuntimeError("codex is down")

    monkeypatch.setattr(KeywordSynthesizer, "seed", boom)
    created: dict[str, object] = {}

    def create(
        name: str, keywords: list[str] | None = None, sources: object = None
    ) -> _StubProvider:
        created[name] = keywords
        return _StubProvider(name, "ok")

    agg = InsightAggregator()
    agg._create_provider = create  # type: ignore[assignment]
    (result,) = agg.collect_sync("brief", 30, ["hackernews"])
    assert result.is_success and not created["hackernews"]
