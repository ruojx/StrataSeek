"""事实层的权限和关闭开关测试，连接本地 PostgreSQL。"""

import pytest

from strataseek.facts.attach import fetch_mentions
from strataseek.infra import embed
from strataseek.infra.db import acquire, close_pool, init_pool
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


async def test_mentions_follow_chunk_acl():
    """红线 8  同一批父块，无权限取不到事实，有权限必须取到。"""
    async with acquire() as conn:
        coll_id = await conn.fetchval(
            """SELECT c.id FROM collections c JOIN tenants t ON t.id = c.tenant_id
               WHERE t.slug = 'demo' AND c.slug = 'travel-guide' AND c.status = 'active'"""
        )
        assert coll_id is not None, "缺少 demo 下的 travel-guide 活跃集合"
        rows = await conn.fetch(
            """SELECT DISTINCT chunk_id FROM fact_mentions WHERE collection_id = $1
               ORDER BY chunk_id LIMIT 20""",
            coll_id,
        )
        ids = [r["chunk_id"] for r in rows]
        assert ids, "fact_mentions 是空的，先跑 6.3 的抽取"
        assert await fetch_mentions(conn, coll_id, ids, ["nobody"]) == []
        assert await fetch_mentions(conn, coll_id, ids, ["public"]), "有权限却拿不到提及"


async def test_use_facts_false_keeps_original_context():
    """红线 9  集合已启用事实层，单次关闭后仍返回原文，且没有事实和核实日期。"""
    async with acquire() as conn:
        enabled = await conn.fetchval(
            "SELECT facts_enabled FROM collections WHERE slug = 'travel-guide' AND status = 'active'"
        )
    assert enabled, "请先按 6.2 为 travel-guide 启用事实层，才能验证单次关闭"
    r = await search_evidence(
        "travel-guide", "门票多少钱", caller_labels=["public"], use_facts=False
    )
    assert r.evidences
    assert not r.debug["facts_enabled"] and "facts_ms" not in r.timings
    for e in r.evidences:
        assert e.text and e.text in e.context
        assert "〔F" not in e.context and not e.facts
        assert e.citation.verified_at is None
