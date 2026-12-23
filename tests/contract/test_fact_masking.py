"""查询时的事实遮蔽测试。用固定日期与构造的价格演示冲突。"""

from datetime import date, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

from strataseek.context.expand import apply_budget
from strataseek.facts.attach import FactMasker, fetch_mentions, verified_date
from strataseek.pipeline import _context_options
from strataseek.retrieval.base import Hit

TODAY = date(2026, 12, 21)


def price(block, start, written="30", official="50", age=1):
    return {
        "chunk_id": block,
        "span_start": start,
        "span_end": start + len(written) + 1,
        "entity_name": "甲馆",
        "attribute": "ticket_price",
        "qualifier": "全年",
        "written_value": written,
        "official_name": "甲博物馆" if official else None,
        "official_value": official,
        "verified_at": TODAY - timedelta(days=age) if official else None,
        "source_url": "https://example.com/test" if official else None,
    }


def test_conflict_preserves_original_and_exposes_reference():
    masker = FactMasker([price("p", 2)], 90, TODAY)
    original = "门票30元，学生15元"
    contexts, [facts] = masker.finalize([masker.mask("p", original)])
    assert original == "门票30元，学生15元"
    assert contexts == ["门票〔F1 门票价格〕，学生15元"]
    [fact] = facts
    assert (fact.ref, fact.value, fact.written_values) == ("F1", "50", ["30"])
    assert fact.status == "verified" and fact.source_url
    assert verified_date(facts) == TODAY - timedelta(days=1)


def test_expired_and_unverified_are_distinct():
    masker = FactMasker([price("a", 0, age=91), price("b", 0, official=None)], 90, TODAY)
    _, [facts] = masker.finalize([masker.mask("a", "30元") + masker.mask("b", "30元")])
    assert [(f.status, f.value) for f in facts] == [("expired", "50"), ("unverified", "30")]
    assert verified_date(facts[:1]) == TODAY - timedelta(days=91)
    assert verified_date(facts) is None and verified_date([]) is None


def test_only_selected_mentions_contribute_to_merged_values():
    rows = [price("a", 0, "30"), price("b", 0, "40"), price("c", 0, "45")]
    masker = FactMasker(rows, 90, TODAY)
    masker.mask("a", "30元")  # 被预算挤掉的内容
    contexts, facts = masker.finalize([masker.mask("c", "45元"), masker.mask("b", "40元")])
    assert contexts == ["〔F1 门票价格〕"] * 2
    assert facts[0][0].written_values == ["45", "40"]
    assert facts[0][0] == facts[1][0]


def test_without_reference_distinct_prices_keep_distinct_ids():
    masker = FactMasker([price("a", 0, official=None), price("b", 0, "40", None)], 90, TODAY)
    a, b = masker.mask("a", "30元"), masker.mask("b", "40元")
    contexts, [facts] = masker.finalize([b + a + b])
    assert contexts == ["〔F1 门票价格〕〔F2 门票价格〕〔F1 门票价格〕"]
    assert [f.value for f in facts] == ["40", "30"]


def test_offset_neighbors_budget_and_unchanged_source():
    h = Hit("c", uuid4(), "p", ["门票"], "门票30元", 104, 109, 0.01, 1, None, 0.6, None)
    parent = {"chunk_id": "p", "char_start": 100, "content": "早上免费门票30元", "ord": 1}
    near = {"chunk_id": "n", "content": "40元", "ord": 0}
    masker = FactMasker([price("p", 6), price("n", 0, "40", None)], 90, TODAY)
    opts = _context_options(h, {"p": parent}, {"p": [near]}, masker)
    assert [level for level, _ in opts] == ["neighbors", "section", "chunk"]
    assert all("30元" not in body and "40元" not in body for _, body in opts)
    chosen = apply_budget([opts], len(opts[-1][1]))
    assert chosen[0][0] == "chunk"
    contexts, [facts] = masker.finalize([chosen[0][1]])
    assert contexts == ["门票〔F1 门票价格〕"] and len(facts) == 1
    assert parent["content"] == "早上免费门票30元" and near["content"] == "40元"
    assert _context_options(h, {"p": parent}, {"p": [near]}, None)[-1] == ("chunk", h.content)


def test_literal_marker_does_not_attach_discarded_fact():
    masker = FactMasker([price("a", 0)], 90, TODAY)
    masker.mask("a", "30元")
    literal = "文档写着〔F1 门票价格〕"
    assert masker.finalize([masker.mask("b", literal)]) == ([literal], [[]])


async def test_fetch_deduplicates_block_ids_and_passes_acl():
    conn = AsyncMock()
    cid = uuid4()
    assert await fetch_mentions(conn, cid, ["a"], []) == []
    assert await fetch_mentions(conn, cid, [], ["public"]) == []
    conn.fetch.assert_not_awaited()
    conn.fetch.return_value = []
    await fetch_mentions(conn, cid, ["a", "a", "b"], ["public"])
    assert conn.fetch.await_args.args[1:] == (cid, ["a", "b"], ["public"])
