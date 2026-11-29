"""Deterministic keyless query synthesis (PLAN 1.11)."""

from __future__ import annotations

import pytest

from researchkit.queries import (
    arxiv_query,
    fan_out,
    key_terms,
    keyword_query,
    merged,
    search_queries,
)


def test_names_outrank_plain_words() -> None:
    terms = key_terms("Best practices to design and build an MCP server", max_terms=3)
    assert terms[0] == "MCP"


def test_dates_numbers_and_sentence_capitals_are_dropped() -> None:
    terms = key_terms(
        "Investigate posts published from 2026-07-23 through 2026-08-22 comparing "
        "Camoufox and Patchright for 10 sites",
        max_terms=4,
    )
    assert "Investigate" not in terms
    assert not any(t[0].isdigit() for t in terms)
    assert terms[:2] == ["Camoufox", "Patchright"]


def test_context_preamble_and_decision_tail_are_ignored() -> None:
    prompt = (
        "Context: researchkit is an open-source Python CLI that runs research.\n\n"
        "Research question: How does OpenAlex keyword search compare with "
        "Semantic Scholar?\n\nThe answer must support this decision: pick one API"
    )
    terms = key_terms(prompt, max_terms=4)
    assert "researchkit" not in terms and "API" not in terms
    assert {"OpenAlex", "Semantic", "Scholar"} <= set(terms)


def test_slash_pairs_split_but_versions_stay() -> None:
    assert {"YouTube", "Google"} <= set(key_terms("YouTube/Google transcript policy"))
    assert "HTTP/2" in key_terms("HTTP/2 multiplexing", max_terms=2)


def test_arxiv_is_an_and_of_terms_not_a_phrase() -> None:
    q = arxiv_query("How do retrieval-augmented writers cite sources?")
    assert '"' not in q and " AND " in q and q.startswith("all:")


def test_user_keywords_win() -> None:
    assert (
        keyword_query("long topic about many things", ["MinHash", "dedup"])
        == "MinHash dedup"
    )


@pytest.mark.parametrize(
    "topic",
    [
        "What is an FDE? How to be a good FDE?",
        "glob* patterns (and) [brackets] {braces}: why?",
        '"quoted phrase" vs ?? and **stars**',
        "",
        "???",
        "a" * 400,
    ],
)
def test_queries_never_carry_wildcards(topic: str) -> None:
    # OpenAlex returned HTTP 400 on '?' (it reads '?' and '*' as wildcards).
    q = keyword_query(topic)
    assert "?" not in q and "*" not in q and '"' not in q
    assert len(q.split()) <= 3


def test_each_keyword_is_its_own_short_query() -> None:
    """Three phrases joined into one query match nothing on an API that ANDs
    its terms; each phrase is searched on its own, cut to its key terms."""
    queries = search_queries(
        "What are the best current methods for a deep-research pipeline today",
        [
            "search saturation stopping rule research agent",
            "LLM-maintained wiki GraphRAG entity pages",
            "Search Saturation stopping rule",  # same four terms: dropped
        ],
    )
    assert queries == [
        "search saturation stopping rule",
        "LLM-maintained wiki GraphRAG entity",
    ]
    phrases = ["query planning agents", "citation chasing snowball", "recall estimate"]
    assert search_queries("", phrases, max_queries=2) == phrases[:2]


def test_a_short_topic_is_its_own_first_query() -> None:
    """Seed queries add to a short topic's query; they do not replace it."""
    assert search_queries(
        "Ontology", ["OWL RDF SHACL modeling", "Palantir Foundry"]
    ) == [
        "Ontology",
        "OWL RDF SHACL modeling",
        "Palantir Foundry",
    ]
    # A sentence-long topic's own terms are noise once real queries exist.
    brief = "Finding everything: query planning and source discovery for LLM research agents"
    assert search_queries(brief, ["query planning agents"]) == ["query planning agents"]
    assert search_queries(brief) == [keyword_query(brief)]


def test_without_keywords_the_topic_terms_are_the_one_query() -> None:
    assert search_queries("Best practices to build an MCP server") == [
        keyword_query("Best practices to build an MCP server")
    ]
    assert search_queries("e.g. the and of") == []  # nothing searchable


def test_merged_interleaves_and_dedupes() -> None:
    a = [{"id": "1"}, {"id": "2"}, {"id": "3"}]
    b = [{"id": "2"}, {"id": "9"}, {"id": ""}]
    assert [h["id"] for h in merged([a, b], "id", limit=3)] == ["1", "2", "9"]
    assert merged([], "id", limit=5) == []


def test_fan_out_survives_a_failed_query_and_reports_a_total_failure() -> None:
    """One rate-limited query must not cost the source its other answers."""

    def fetch(query: str) -> list[dict[str, str]]:
        if query == "limited":
            raise RuntimeError("429 Too Many Requests")
        return [{"id": query}]

    assert fan_out(["a", "limited", "b"], fetch) == [[{"id": "a"}], [{"id": "b"}]]
    with pytest.raises(RuntimeError, match="429"):
        fan_out(["limited", "limited"], fetch)
    assert fan_out([], fetch) == []
