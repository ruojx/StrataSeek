"""前四条是 Retriever 的共同契约，最后两条只检查 Fake 的测试辅助功能。"""

from uuid import uuid4

import pytest

from strataseek.retrieval.base import Hit, Retriever
from strataseek.retrieval.fake import FakeRetriever


def make_hits(n: int = 5) -> list[Hit]:
    """构造向量独有、两路共有和全文独有的命中。"""
    return [
        Hit(
            chunk_id=f"c{i}",
            document_id=uuid4(),
            parent_id=f"p{i}",
            heading_path=["某节"],
            content=f"内容 {i}",
            char_start=0,
            char_end=10,
            score=1.0 - i * 0.1,
            dense_rank=i + 1 if i < 3 else None,
            sparse_rank=i + 1 if i > 1 else None,
            dense_score=0.9 - i * 0.1 if i < 3 else None,
            sparse_score=0.2 - i * 0.01 if i > 1 else None,
        )
        for i in range(n)
    ]


@pytest.fixture
def retriever() -> Retriever:
    # 倒序输入，确保忘记排序时测试会失败。
    return FakeRetriever(make_hits()[::-1])


@pytest.fixture
def collection_id():
    # Fake 只记录 ID。对真实检索复用契约时传入有公开内容的实际集合 ID。
    return uuid4()


async def test_never_returns_more_than_top_k(retriever, collection_id):
    result = await retriever.search(collection_id, "兵马俑的门票多少钱", ["public"], top_k=3)
    assert 0 < len(result) <= 3


async def test_results_are_sorted_by_score_desc(retriever, collection_id):
    result = await retriever.search(collection_id, "兵马俑的门票多少钱", ["public"], top_k=5)
    assert len(result) >= 2, "需要至少两条命中才能检查顺序"
    scores = [hit.score for hit in result]
    assert scores == sorted(scores, reverse=True)


async def test_every_hit_has_usable_evidence_fields(retriever, collection_id):
    result = await retriever.search(collection_id, "兵马俑的门票多少钱", ["public"])
    assert result, "测试集合应有命中，否则无法验证证据字段"
    for hit in result:
        assert isinstance(hit, Hit)
        assert hit.chunk_id
        assert isinstance(hit.content, str) and hit.content
        assert hit.heading_path is not None
        assert hit.char_end > hit.char_start
        assert hit.score is not None


async def test_at_least_one_rank_is_present(retriever, collection_id):
    result = await retriever.search(collection_id, "兵马俑的门票多少钱", ["public"])
    assert result, "测试集合应有命中，否则无法验证召回来源"
    for hit in result:
        assert hit.dense_rank is not None or hit.sparse_rank is not None


async def test_fake_records_call_arguments():
    fake = FakeRetriever()
    cid = uuid4()
    labels = ["public"]
    filters = {"city": "西安"}
    assert await fake.search(cid, "门票", labels, meta_filter=filters, top_k=3) == []
    labels.append("other")
    filters["city"] = "北京"
    assert fake.calls == [
        {
            "collection_id": cid,
            "query": "门票",
            "caller_labels": ["public"],
            "meta_filter": {"city": "西安"},
            "top_k": 3,
        }
    ]


async def test_fake_selects_best_hits_and_can_replace_them():
    hits = make_hits()
    fake = FakeRetriever(hits[::-1])
    cid = uuid4()
    assert await fake.search(cid, "门票", ["public"], top_k=3) == hits[:3]
    fake.set_hits([])
    assert await fake.search(cid, "门票", ["public"]) == []
    assert len(fake.calls) == 2


def test_rerank_score_is_optional_and_separate_from_rrf():
    """旧代码生成的 Hit 无须传重排分。重排得到零分也不影响融合分。"""
    hit = make_hits(1)[0]
    assert hit.rerank_score is None
    original = hit.score
    hit.rerank_score = 0.0
    assert hit.rerank_score == 0.0
    assert hit.score == original
