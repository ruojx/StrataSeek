"""8.3 的请求契约。用测试身份和计数器，不读取本机密钥。"""

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from redis.exceptions import RedisError

from strataseek.api import security
from strataseek.api.app import app


@pytest.fixture
def identity(monkeypatch):
    db = SimpleNamespace(
        fetchrow=AsyncMock(
            return_value={
                "key_id": "test1234",
                "caller_id": "travel-client",
                "labels": ["public"],
                "collections": ["travel-guide"],
                "rate_limit": 120,
            }
        )
    )

    @asynccontextmanager
    async def acquire():
        yield db

    count = AsyncMock(return_value=1)
    monkeypatch.setattr(security, "acquire", acquire)
    monkeypatch.setattr(security, "count_request", count)
    monkeypatch.setattr(app.state, "redis", object(), raising=False)
    return db, count


def test_utc_window():
    t = datetime(2026, 12, 23, 12, 59, 59, tzinfo=timezone(timedelta(hours=8)))
    assert security.minute_key(t) == "202612230459"
    assert security.minute_key(t + timedelta(seconds=1)) == "202612230500"
    assert security.minute_key(t.astimezone(UTC)) == security.minute_key(t)


@pytest.mark.parametrize("header", ["", "Basic example", "Bearer ", "Bearer    "])
async def test_missing_or_invalid_scheme(identity, header):
    db, count = identity
    with pytest.raises(security.HTTPException) as exc:
        await security.require_caller(None, header)
    assert exc.value.status_code == 401
    db.fetchrow.assert_not_awaited()
    count.assert_not_awaited()


async def test_invalid_or_disabled_key_never_counted(identity):
    db, count = identity
    db.fetchrow.return_value = None
    with pytest.raises(security.HTTPException) as exc:
        await security.require_caller(None, "Bearer inactive")
    assert exc.value.status_code == 401
    assert "active" in db.fetchrow.await_args.args[0]
    count.assert_not_awaited()


async def test_limit_and_state(identity):
    db, count = identity
    count.side_effect = [120, 121, RedisError("unavailable")]

    def request():
        return SimpleNamespace(app=app, state=SimpleNamespace())

    req = request()
    caller = await security.require_caller(req, "Bearer   test-value  ")
    assert caller is req.state.caller
    assert caller.labels == ["public"] and caller.collections == ["travel-guide"]
    assert db.fetchrow.await_args.args[1] == security.hash_key("test-value")
    for expected in (429, 503):
        req = request()
        with pytest.raises(security.HTTPException) as exc:
            await security.require_caller(req, "Bearer test-value")
        assert exc.value.status_code == expected
        assert not hasattr(req.state, "caller")
        if expected == 429:
            assert exc.value.headers == {"Retry-After": "60"}


async def test_document_routes_require_auth_and_reject_outside_collection(identity):
    _, count = identity
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://local"
    ) as c:
        assert (await c.get("/v1/documents/any")).status_code == 401
        path = "/v1/documents?collection_slug=corp-policy&caller_labels=org:demo-corp"
        data = {"file": ("empty.md", b"")}
        assert (await c.post(path, files=data)).status_code == 401
        result = await c.post(path, files=data, headers={"Authorization": "Bearer test-value"})
        assert result.status_code == 403
        count.assert_awaited_once()
