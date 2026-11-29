"""The entity ledger keeps every grounded name and drops ungrounded ones."""

from __future__ import annotations

import json

import pytest

from researchkit.entities import (
    build_ledger,
    insert_landscape,
    landscape_markdown,
    named_in,
    table_entities,
)
from researchkit.evidence import Evidence, EvidenceSource, Passage

_EXTRACTED = json.dumps(
    {
        "entities": [
            {
                "name": "Stardog",
                "category": "KG",
                "what": "graph platform",
                "sources": [1],
            },
            {
                "name": "GraphDB",
                "category": "KG",
                "what": "RDF store",
                "sources": [1, 2],
            },
            {"name": "Graphwise", "category": "KG", "what": "vendor", "sources": [2]},
            {"name": "Protégé", "category": "Editor", "what": "editor", "sources": [3]},
            {"name": "Neo4j", "sources": [3]},  # source 3 never names it
            {"name": "Acme Corp", "category": "Customer", "sources": [1]},
            {
                "name": "FIBO",
                "kind": "instance",
                "category": "Finance ontologies",
                "what": "finance ontology",
                "sources": [3],
            },
        ]
    }
)

_PROVIDER = """## Key Findings
- x

## Entities mentioned
| Entity | Category | What it is | URL |
|---|---|---|---|
| **RDFox** | Reasoners | In-memory RDF store | https://c.example/tools |
| [Virtuoso](https://v.example) | Databases | Hybrid RDF database | https://v.example |
| Protégé (Stanford) | Editors | Ontology editor | https://c.example/tools |

## Sources
- https://c.example/tools
"""


def _evidence() -> Evidence:
    return Evidence(
        sources=[
            EvidenceSource(1, "https://a.example/kg"),
            EvidenceSource(2, "https://b.example/graphwise"),
            EvidenceSource(3, "https://c.example/tools"),
        ],
        passages=[
            Passage("s1.p1", 1, "Stardog and GraphDB serve Acme Corp."),
            Passage(
                "s2.p1", 2, "Ontotext GraphDB, now part of Graphwise, ships SHACL."
            ),
            Passage("s3.p1", 3, "Protégé is the classic ontology editor."),
            Passage("s3.p2", 3, "Far down the page: RDFox does rule reasoning."),
            Passage("s3.p3", 3, "FIBO models finance."),
        ],
    )


def test_table_entities_reads_the_search_pass_table() -> None:
    assert table_entities(_PROVIDER) == [
        ("RDFox", "Reasoners", "In-memory RDF store", "https://c.example/tools"),
        ("Virtuoso", "Databases", "Hybrid RDF database", "https://v.example"),
        ("Protégé (Stanford)", "Editors", "Ontology editor", "https://c.example/tools"),
    ]
    assert table_entities("| a | b |\n|---|---|\n| x | https://y |") == []


def test_ledger_grounds_merges_and_renders() -> None:
    listings: list[str] = []

    def write(system: str, user: str) -> str:
        if "numbered entity inventory" not in system:
            return _EXTRACTED
        listings.append(user)
        # rows, most-cited first: 1 GraphDB, 2 Acme Corp, 3 Graphwise,
        # 4 Protégé, 5 RDFox, 6 Stardog
        return json.dumps(
            {
                "categories": {"Graph platforms": [3, 6], "Editors": [4]},
                "same": [[3, 1]],
                "drop": [2, 99],
            }
        )

    ledger, unverified = build_ledger(
        "Ontology", _evidence(), write, provider_texts=[_PROVIDER]
    )
    assert "5. RDFox | Reasoners" in listings[0] and "Neo4j" not in listings[0]
    assert "FIBO" not in listings[0]  # an instance: listed, never organised
    by_name = {e.name: e for e in ledger}
    # RDFox: named by the search pass, confirmed deep in the archived page,
    # and kept although the merge call never mentioned its row.
    assert set(by_name) == {"Graphwise", "Stardog", "Protégé", "RDFox", "FIBO"}
    assert by_name["FIBO"].kind == "instance" and by_name["Stardog"].kind == "tool"
    assert by_name["Graphwise"].sources == [1, 2]
    assert by_name["Graphwise"].aliases == ["GraphDB"]
    assert by_name["RDFox"].category == "Other" and by_name["RDFox"].sources == [3]
    assert unverified == ["Virtuoso"]  # its page was never archived
    section = landscape_markdown(ledger, unverified)
    assert section.startswith("## Landscape: 4 named")
    assert "### Graph platforms (2)" in section
    assert "| Graphwise (GraphDB) | vendor | [1][2] |" in section
    assert "| FIBO |" not in section  # instances never take a report row
    assert "also name 1 individual artifacts" in section
    assert section.endswith("confirmed: 1, listed uncited in landscape.md.")
    # The report keeps the most-cited rows; the count and the file hold the rest.
    short = landscape_markdown(ledger, unverified, top=1)
    assert "| Graphwise (GraphDB) |" in short and "| Stardog |" not in short
    assert "…and 1 more in landscape.md, among them Stardog." in short
    # landscape.md: every row, sources as links, the unverified names spelled out.
    urls = {1: "https://a.example/kg", 2: "https://b.example/graphwise"}
    full = landscape_markdown(ledger, unverified, urls=urls)
    assert full.startswith("# Landscape: 4 named")
    assert "[1](https://a.example/kg) [2](https://b.example/graphwise)" in full
    assert "| Stardog |" in full and full.rstrip().endswith("Virtuoso")
    assert "artifacts (1)" in full and "| FIBO | finance ontology |" in full
    body = "## A finding\nText.\n\n## What the sources did not answer\n- q"
    out = insert_landscape(body, section)
    assert out.index("## Landscape") < out.index("## What the sources")
    assert named_in("GraphDB beats Stardog", ledger) == 2


def test_failed_merge_keeps_every_grounded_row() -> None:
    def write(system: str, user: str) -> str | None:
        return None if "numbered entity inventory" in system else _EXTRACTED

    ledger, _ = build_ledger("Ontology", _evidence(), write)
    assert {e.name for e in ledger} == {
        "Stardog",
        "GraphDB",
        "Graphwise",
        "Protégé",
        "Acme Corp",
        "FIBO",
    }
    assert {e.category for e in ledger} == {
        "KG",
        "Editor",
        "Customer",
        "Finance ontologies",
    }


def test_long_inventories_merge_in_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rows beyond one call's attention go in further batches that reuse the
    first batch's categories and keep the global row numbers."""
    import researchkit.entities as ent

    monkeypatch.setattr(ent, "_MERGE_ROWS", 4)
    asked: list[str] = []

    def write(system: str, user: str) -> str:
        if "numbered entity inventory" not in system:
            return _EXTRACTED
        asked.append(user)
        if "1. GraphDB" in user:
            return '{"categories": {"Platforms": [1, 3, 4]}, "drop": [2]}'
        return '{"categories": {"Platforms": [6]}, "drop": [5]}'

    ledger, _ = build_ledger("Ontology", _evidence(), write, provider_texts=[_PROVIDER])
    assert len(asked) == 2
    later = next(a for a in asked if "1. GraphDB" not in a)
    assert "Use only these category labels" in later and "Platforms" in later
    assert "5. RDFox" in later and "6. Stardog" in later
    tools = [e for e in ledger if e.kind != "instance"]
    assert {e.name for e in tools} == {"GraphDB", "Graphwise", "Protégé", "Stardog"}
    assert {e.category for e in tools} == {"Platforms"}


def test_page_published_trusts_markup_not_body_text() -> None:
    """A date a sentence mentions is not the page's date; a wrong date would
    make the writer call an old source the current state."""
    from researchkit.materials import page_published

    declared = (
        '<html><head><meta property="article:published_time" '
        'content="2026-11-03T10:00:00Z"></head><body><p>Text.</p></body></html>'
    )
    mentioned = (
        "<html><body><p>We met on March 4, 2021. Copyright 2019.</p></body></html>"
    )
    future = declared.replace("2026-11-03", "2099-01-01")
    assert page_published(declared) == "2026-11-03"
    assert page_published(mentioned) == ""
    assert page_published(future) == ""
    assert page_published("not html at all") == ""


def test_dated_sources_reach_the_writer_and_the_source_list() -> None:
    from researchkit.evidence import EvidenceSource
    from researchkit.publish import _sources_md

    listed = _sources_md(
        [
            EvidenceSource(
                1,
                "https://a.example/x",
                "A",
                status="fetched",
                file="a.md",
                published="2026-11-03",
            ),
            EvidenceSource(2, "https://b.example/y", "B"),
        ]
    )
    assert "1. [A](https://a.example/x) · 2026-11-03" in listed
    assert "2. [B](https://b.example/y) *(not archived)*" in listed
