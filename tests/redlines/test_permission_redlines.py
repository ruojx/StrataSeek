"""混合召回的权限红线。使用本机 demo 租户已接入的语料。"""

from uuid import UUID

import pytest

from strataseek.infra import embed
from strataseek.infra.db import acquire, close_pool, init_pool
from strataseek.retrieval.pg.searcher import hybrid_search


@pytest.fixture(autouse=True)
async def db_pool():
    """每个异步用例独立管理数据库连接池和向量客户端，避免跨事件循环复用连接。"""
    embed._embedder = None
    await init_pool()
    try:
        yield
    finally:
        client = embed._embedder
        embed._embedder = None
        await close_pool()
        if isinstance(client, embed.ApiEmbedder):
            await client._client.close()


async def _coll_id(slug: str) -> UUID:
    """先确认集合有可检索的子块，避免空集合让拒绝测试误通过。"""
    async with acquire() as conn:
        row = await conn.fetchrow(
            """SELECT c.id, EXISTS (
                   SELECT 1 FROM chunks b WHERE b.collection_id = c.id
                   AND b.level = 1 AND b.embedding IS NOT NULL
               ) AS populated
               FROM collections c JOIN tenants t ON t.id = c.tenant_id
               WHERE t.slug = 'demo' AND c.slug = $1 AND c.status = 'active'""",
            slug,
        )
    assert row is not None, f"缺少 active 集合 {slug}，请检查第三章的接入结果"
    assert row["populated"], f"{slug} 没有带向量的子块，无法验证权限"
    return row["id"]


async def test_public_caller_cannot_see_corp_policy():
    """红线 1  公众不能读取企业制度。"""
    hits = await hybrid_search(
        collection_id=await _coll_id("corp-policy"),
        query="住宿标准是多少",
        caller_labels=["public"],
    )
    assert hits == [], f"权限泄漏，public 拿到了 {len(hits)} 条企业制度"


async def test_corp_caller_can_see_own_content():
    """红线 2  本组织的成员应能召回企业制度。"""
    hits = await hybrid_search(
        collection_id=await _coll_id("corp-policy"),
        query="住宿标准是多少",
        caller_labels=["org:demo-corp"],
    )
    assert hits, "有权限却召回为空，请检查过滤条件"


async def test_empty_labels_returns_nothing():
    """红线 3  空标签不能读取公开内容。"""
    hits = await hybrid_search(
        collection_id=await _coll_id("travel-guide"),
        query="兵马俑",
        caller_labels=[],
    )
    assert hits == [], "空标签必须返回空"


async def test_wrong_org_cannot_see_other_org():
    """红线 4  其他组织不能读取本组织制度。"""
    hits = await hybrid_search(
        collection_id=await _coll_id("corp-policy"),
        query="住宿标准是多少",
        caller_labels=["org:other-corp"],
    )
    assert hits == [], "跨组织泄漏"


async def test_manager_only_content_needs_role():
    """红线 5  只验证内部笔记对公众不可见。&& 允许匹配任意一个标签。"""
    hits = await hybrid_search(
        collection_id=await _coll_id("internal-notes"),
        query="入职",
        caller_labels=["public"],
    )
    assert hits == [], "public 不该看到内部笔记"
