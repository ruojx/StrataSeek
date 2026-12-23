"""7.3 指标和评测流程。只使用构造的引用、题库和客户端。"""

from contextlib import asynccontextmanager
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from strataseek.eval import runner
from strataseek.eval.judge import judge_one
from strataseek.eval.metrics import QueryResult, gate_check, gold_rank, is_gold, percentile, summarize
from strataseek.infra.settings import get_settings


def evidence(doc_id, start, end):
    return NS(
        citation=NS(
            document_id=doc_id,
            char_start=start,
            char_end=end,
            source_uri="city.md",
            heading_path=["交通"],
        ),
        chunk_id="child",
        context_level="neighbors",
        context="邻块中有答案",
        facts=[],
    )


def test_gold_requires_same_document_and_complete_inclusion():
    doc = uuid4()
    spans = [(doc, 10, 20)]
    assert is_gold(evidence(doc, 10, 20), spans)
    assert is_gold(evidence(doc, 11, 15), spans)
    assert not is_gold(evidence(uuid4(), 10, 20), spans)
    assert not is_gold(evidence(doc, 8, 12), spans)
    assert not is_gold(evidence(doc, 11, 21), spans)
    assert not is_gold(evidence(doc, 11, 11), spans)


def test_first_rank_ignores_neighbor_content():
    doc = uuid4()
    spans = [(doc, 10, 20), (doc, 30, 40)]
    miss = evidence(doc, 20, 26)
    assert gold_rank([miss], spans) is None
    assert gold_rank([miss, evidence(doc, 31, 39), evidence(doc, 11, 15)], spans) == 2
    assert gold_rank([], spans) is None


def test_metric_denominators_and_missing_rank():
    items = [
        QueryResult(
            "a", "A", "answerable", 1, False, 3, 10, judge="supported", fact_status={"verified": 1}
        ),
        QueryResult("b", "B", "answerable", 2, True, 2, 20, judge="partial"),
        QueryResult("c", "C", "answerable", None, False, 1, 30),
        QueryResult("d", "D", "unanswerable", None, True, 3, 40, fact_status={"verified": 2}),
    ]
    assert summarize(items) == {
        "queries": 4,
        "recall": 0.6667,
        "mrr": 0.5,
        "top1": 0.3333,
        "false_abstain": 0.3333,
        "abstain_correct": 1.0,
        "supported": 0.5,
        "judged": 2,
        "p50_ms": 20.0,
        "p95_ms": 40.0,
        "facts": {"verified": 3},
    }


def test_no_judge_is_not_zero_support():
    m = summarize([QueryResult("q", "Q", "unanswerable", None, False, 2, 50)])
    assert m["judged"] == 0 and m["supported"] is None
    assert m["recall"] is None and m["mrr"] is None and m["abstain_correct"] == 0


def test_nearest_rank():
    assert percentile([], 95) == 0
    assert percentile(list(range(63, 0, -1)), 95) == 60
    assert percentile([30, 10, 20, 40], 50) == 20


def test_gate_only_fails_above_limit_for_measured_metrics():
    assert gate_check({"recall": 0.8, "supported": None}, {"recall": 0.75, "supported": 0}) == []
    assert (
        len(
            gate_check(
                {"recall": 0.8, "abstain_correct": 1}, {"recall": 0.74, "abstain_correct": 0.89}
            )
        )
        == 2
    )


async def test_judge_reply_is_validated():
    create = AsyncMock()
    client = NS(chat=NS(completions=NS(create=create)))
    msg = NS(content='{"verdict":"partial","reason":"只给了地点"}')
    create.return_value = NS(choices=[NS(message=msg)])
    assert await judge_one(client, "model", "几点开门？", ["景点在城南"]) == (
        "partial",
        "只给了地点",
    )
    msg.content = '{"verdict":"unknown"}'
    assert await judge_one(client, "model", "几点开门？", []) == (None, "裁判输出不合规")


@pytest.mark.parametrize("missing", [True, False])
async def test_baseline_skips_judge_and_validates_gold(monkeypatch, missing):
    cid, doc = uuid4(), uuid4()
    questions = [{"query": "怎么坐车", "qid": "abc", "kind": "answerable", "gold_chunks": ["p"]}]
    gold = [{"chunk_id": "p", "document_id": doc, "char_start": 5, "char_end": 10}]
    conn = NS(
        fetchrow=AsyncMock(
            return_value={"slug": "travel-guide", "abstain_config": {}, "facts_enabled": True}
        ),
        fetch=AsyncMock(side_effect=[questions, [] if missing else gold]),
    )

    @asynccontextmanager
    async def acquire():
        yield conn

    judge = Mock()
    save = AsyncMock()
    result = NS(
        evidences=[evidence(doc, i, i + 1) for i in [1, 2, 3, 5]],
        abstain=NS(should_abstain=False, top_dense_score=0.75),
    )
    search = AsyncMock(return_value=result)
    monkeypatch.setattr(runner, "acquire", acquire)
    monkeypatch.setattr(runner, "make_client", judge)
    monkeypatch.setattr(runner, "search_evidence", search)
    monkeypatch.setattr(runner, "_save", save)
    job = runner.run_eval(
        get_settings(),
        "travel-guide",
        cid,
        "baseline",
        top_k=5,
        use_rerank=False,
        use_facts=False,
        use_judge=False,
    )
    if missing:
        with pytest.raises(ValueError, match="金块"):
            await job
        save.assert_not_awaited()
        search.assert_not_awaited()
    else:
        _, metrics, items = await job
        search.assert_awaited_once_with(
            "travel-guide",
            "怎么坐车",
            caller_labels=["public"],
            top_k=5,
            use_rerank=False,
            use_facts=False,
        )
        assert metrics["mrr"] == 0.25 and items[0].hit_rank == 4
        assert len(items[0].evidence) == 3
        save.assert_awaited_once()
    judge.assert_not_called()
