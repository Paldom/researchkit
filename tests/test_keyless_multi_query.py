"""Keyword sources run one request per query and merge the results."""

from __future__ import annotations

from typing import Any

import pytest

from researchkit.providers.hackernews_provider import HackerNewsProvider


class _Resp:
    def __init__(self, hits: list[dict[str, Any]]) -> None:
        self._hits = hits

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return {"hits": self._hits}


def test_hackernews_searches_each_query_and_merges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []
    pages = {
        "query planning": [
            {"objectID": "1", "title": "Planning", "points": 40},
            {"objectID": "2", "title": "Both", "points": 90},
        ],
        "citation chasing": [
            {"objectID": "2", "title": "Both", "points": 90},
            {"objectID": "3", "title": "Chasing", "points": 60},
            {"objectID": "4", "title": "Quiet", "points": 1},
        ],
    }

    def get(url: str, params: dict[str, Any], timeout: object) -> _Resp:
        assert params["restrictSearchableAttributes"] == "title"
        asked.append(params["query"])
        return _Resp(pages[params["query"]])

    monkeypatch.setattr("researchkit.providers.hackernews_provider.requests.get", get)
    provider = HackerNewsProvider(
        keywords=["query planning agents", "citation chasing"]
    )
    brief = "What are the best current methods for a deep-research pipeline today"
    result = provider.fetch_insights(brief, 30)
    assert asked == ["query planning", "citation chasing"]  # two terms each
    titles = [s.title for s in result.sources]
    assert titles == ["Both", "Chasing", "Planning"]  # merged once, by points
