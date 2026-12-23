"""5.4 的上下文扩展规则。无需启动数据库或调用外部模型。"""

from dataclasses import replace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from strataseek.context import Citation, Evidence
from strataseek.context.expand import (
    apply_budget,
    context_options,
    dedupe_by_parent,
    fetch_neighbors,
    fetch_parents,
)
from strataseek.retrieval.base import Hit


@pytest.fixture
def hit() -> Hit:
    return Hit(
        chunk_id="c1",
        document_id=uuid4(),
        parent_id="p1",
        heading_path=["交通"],
        content="高铁",
        char_start=10,
        char_end=12,
        score=0.01,
        dense_rank=3,
        sparse_rank=None,
        dense_score=0.6,
        sparse_score=None,
        rerank_score=0.9,
    )


def test_parent_dedupe_preserves_final_order(hit):
    other = replace(hit, chunk_id="c2", parent_id="p2")
    sibling = replace(hit, chunk_id="c3", score=0.02, rerank_score=0.1)
    single = replace(hit, chunk_id="c4", parent_id=None)
    assert dedupe_by_parent([hit, other, sibling, single]) == [(hit, 1), (other, 0), (single, 0)]


def test_context_and_citation_keep_different_scopes(hit):
    parent = {"ord": 1, "content": "高铁报销"}
    neighbors = [{"ord": 0, "content": "住宿"}, {"ord": 2, "content": "餐补"}]
    options = context_options(parent, neighbors, hit.content)
    assert options == [
        ("neighbors", "住宿\n\n高铁报销\n\n餐补"),
        ("section", "高铁报销"),
        ("chunk", "高铁"),
    ]
    citation = Citation(
        document_id=hit.document_id,
        source_uri="demo.md",
        title=None,
        url=None,
        license=None,
        heading_path=hit.heading_path,
        char_start=hit.char_start,
        char_end=hit.char_end,
        locator_kind="char",
    )
    level, text = apply_budget([options], 6000)[0]
    evidence = Evidence(
        chunk_id=hit.chunk_id,
        text=hit.content,
        context=text,
        context_level=level,
        citation=citation,
        score=hit.score,
        rerank_score=hit.rerank_score,
        dense_score=hit.dense_score,
        sparse_score=hit.sparse_score,
        dense_rank=hit.dense_rank,
        sparse_rank=hit.sparse_rank,
        sibling_hits=0,
    )
    assert evidence.text in evidence.context
    assert evidence.citation.char_end - evidence.citation.char_start == len(evidence.text)
    assert evidence.citation.verified_at is None


def test_missing_parent_or_neighbors():
    assert context_options(None, [], "高铁") == [("chunk", "高铁")]
    assert context_options({"ord": 0, "content": "高铁报销"}, [], "高铁") == [
        ("section", "高铁报销"),
        ("chunk", "高铁"),
    ]


def test_budget_shrinks_then_stops_in_rank_order():
    options = [("neighbors", "12345678"), ("section", "3456"), ("chunk", "45")]
    assert apply_budget([options] * 3, 14) == [options[0], options[1], options[2]]
    assert apply_budget([options, options, [("chunk", "1")]], 9) == [options[0]]
    assert apply_budget([], 6000) == []


def test_top_hit_survives_even_if_over_budget():
    assert apply_budget([[("section", "高铁报销"), ("chunk", "高铁")]], 1) == [("chunk", "高铁")]


async def test_batch_neighbors_keep_documents_separate():
    conn = AsyncMock()
    first, second, coll = uuid4(), uuid4(), uuid4()
    parents = [
        {"chunk_id": "a", "document_id": first, "ord": 1},
        {"chunk_id": "b", "document_id": second, "ord": 1},
    ]
    conn.fetch.return_value = [
        {"document_id": second, "center_ord": 1, "ord": 0, "content": "乙"},
        {"document_id": first, "center_ord": 1, "ord": 2, "content": "甲"},
    ]
    assert await fetch_neighbors(conn, coll, parents, 0, ["public"]) == {}
    assert await fetch_parents(conn, coll, [None], ["public"]) == {}
    conn.fetch.assert_not_awaited()
    data = await fetch_neighbors(conn, coll, parents, 1, ["public"])
    conn.fetch.assert_awaited_once()
    assert data["a"][0]["content"] == "甲"
    assert data["b"][0]["content"] == "乙"
