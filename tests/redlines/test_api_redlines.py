"""第八章新增的红线：权限标签只能来自服务端；没有有效的 key 什么都拿不到。"""

import secrets
from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import BackgroundTasks, HTTPException
from redis.asyncio import Redis

from strataseek.api import routes, security
from strataseek.api.contracts import SearchRequest
from strataseek.api.security import Caller, fetch_caller, hash_key, require_caller
from strataseek.infra.db import acquire, close_pool, init_pool
from strataseek.infra.settings import get_settings


def fake_request(redis=None):
    return SimpleNamespace(
        state=SimpleNamespace(request_id=str(uuid4())),
        app=SimpleNamespace(state=SimpleNamespace(redis=redis)),
    )


@pytest.fixture
async def test_identity(monkeypatch):
    """只在未提交的事务中创建测试身份，使用真实 Redis 的独立限流键。"""
    key_id = uuid4().hex[:8]
    token = secrets.token_urlsafe(32)
    await init_pool()
    try:
        async with acquire() as conn, Redis.from_url(get_settings().redis_url) as redis:
            tx = conn.transaction()
            await tx.start()
            try:
                await conn.execute(
                    """INSERT INTO api_keys (key_id,key_hash,caller_id,labels,collections,rate_limit)
                    VALUES ($1,$2,'redline-test','{public}','{travel-guide}',2)""",
                    key_id,
                    hash_key(token),
                )

                @asynccontextmanager
                async def scoped_connection():
                    yield conn

                monkeypatch.setattr(security, "acquire", scoped_connection)
                minute = security.minute_key()
                monkeypatch.setattr(security, "minute_key", lambda now=None: minute)
                yield conn, redis, token, key_id
            finally:
                await tx.rollback()
    finally:
        await close_pool()


async def test_labels_come_from_the_key_not_the_request(monkeypatch):
    """红线 10  请求体里夹带的权限字段不生效；不在白名单的集合直接 403。"""
    seen = {}

    async def fake_search(collection, query, caller_labels, **kwargs):
        seen["labels"] = caller_labels
        return SimpleNamespace(
            query=query,
            evidences=[],
            timings={},
            abstain=SimpleNamespace(
                should_abstain=True, reason="empty", top_dense_score=None, threshold=0.45
            ),
        )

    async def no_log(**kwargs):
        pass

    monkeypatch.setattr(routes, "search_evidence", fake_search)
    monkeypatch.setattr(routes, "log_query", no_log)
    caller = Caller("k", "zhixing", ["public"], ["travel-guide"], 60)

    req = SearchRequest.model_validate(
        {"collection": "travel-guide", "query": "q", "caller_labels": ["org:demo-corp"]}
    )
    assert not hasattr(req, "caller_labels")
    await routes.search(req, fake_request(), BackgroundTasks(), caller=caller)
    assert seen["labels"] == ["public"]

    with pytest.raises(HTTPException) as e:
        await routes.search(
            SearchRequest(collection="corp-policy", query="q"),
            fake_request(),
            BackgroundTasks(),
            caller=caller,
        )
    assert e.value.status_code == 403


async def test_no_valid_key_no_caller(test_identity):
    """红线 11  没有 key、错的 key、停用的 key 一律 401；有效的 key 能换出调用方，超限 429。"""
    conn, redis, token, key_id = test_identity
    for header in ("", "Token abc", "Bearer ss_wrong_key"):
        with pytest.raises(HTTPException) as e:
            await require_caller(fake_request(), authorization=header)
        assert e.value.status_code == 401

    request = fake_request(redis)
    caller = await require_caller(request, authorization=f"Bearer {token}")
    assert caller.caller_id == "redline-test" and caller.labels == ["public"]

    await require_caller(request, authorization=f"Bearer {token}")  # 第 2 次，到上限
    with pytest.raises(HTTPException) as e:
        await require_caller(request, authorization=f"Bearer {token}")  # 第 3 次，超限
    assert e.value.status_code == 429

    assert e.value.headers["Retry-After"] == "60"
    await conn.execute("UPDATE api_keys SET status='disabled' WHERE key_id=$1", key_id)
    assert await fetch_caller(conn, token) is None
    with pytest.raises(HTTPException) as disabled:
        await require_caller(fake_request(redis), authorization=f"Bearer {token}")
    assert disabled.value.status_code == 401
