"""第五章新增的红线：整条链路（含父块、邻块回捞）不能绕过权限。"""

import pytest

from strataseek.infra import embed
from strataseek.infra.db import close_pool, init_pool
from strataseek.pipeline import search_evidence
from strataseek.rerank import close_reranker, reset_reranker


@pytest.fixture(autouse=True)
async def db_pool():
    # pytest-asyncio 每个用例换一个事件循环：
    # 连接池、向量化客户端、重排客户端都要跟着重建
    embed._embedder = None
    reset_reranker()
    await init_pool()
    try:
        yield
    finally:
        await close_pool()
        await close_reranker()
        client = embed._embedder
        embed._embedder = None
        if isinstance(client, embed.ApiEmbedder):
            await client._client.close()


async def test_public_caller_gets_no_corp_evidence():
    """红线 6  public 调用者拿不到企业制度的任何证据。"""
    r = await search_evidence("corp-policy", "住宿标准是多少", caller_labels=["public"])
    assert r.abstain.reason == "no_hits" and r.debug["candidates"] == 0
    assert r.evidences == [], f"权限泄漏：public 拿到了 {len(r.evidences)} 条企业制度证据"


async def test_corp_caller_gets_evidence_with_context():
    """红线 7  有权限的调用者能拿到证据，而且上下文里一定包含命中块本身。"""
    r = await search_evidence("corp-policy", "住宿标准是多少", caller_labels=["org:demo-corp"])
    assert r.evidences, "有权限却拿不到证据，过滤写得过严"
    for e in r.evidences:
        assert e.citation.source_uri.startswith("corp-policy/")
        assert e.text in e.context, "上下文里必须包含命中块本身"
