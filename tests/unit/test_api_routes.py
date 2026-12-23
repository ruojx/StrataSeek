"""第八章检索 HTTP 契约与日志，不访问外部服务。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import HTTPException

from strataseek.api import logs, routes
from strataseek.api.app import app
from strataseek.api.security import Caller, require_caller
from strataseek.context.abstain import AbstainSignal
from strataseek.pipeline import SearchResult

Q = {"query": "门票多少", "collection": "travel-guide"}


@pytest.fixture
async def api(monkeypatch):
    caller = Caller("test", "travel", ["public"], ["travel-guide"], 120)
    monkeypatch.setitem(app.dependency_overrides, require_caller, lambda: caller)
    result = SearchResult(Q["query"], [], AbstainSignal(True, "no_hits", None, 0.44, 0), {})
    search = AsyncMock(return_value=result)
    log = AsyncMock()
    monkeypatch.setattr(routes, "search_evidence", search)
    monkeypatch.setattr(routes, "log_query", log)
    monkeypatch.setattr(
        routes,
        "get_settings",
        lambda: SimpleNamespace(api_max_top_k=20, default_top_k=8, api_request_timeout_s=0.1),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://local") as client:
        yield client, search, log


async def test_mapping_and_background_log(api):
    client, search, log = api
    rid = str(uuid4())
    response = await client.post(
        "/v1/search",
        headers={"X-Request-Id": rid},
        json={
            **Q,
            "top_k": 50,
            "caller_labels": ["admin"],
            "filters": {"city": "西安"},
            "use_rerank": False,
        },
    )
    assert response.status_code == 200
    assert response.json()["request_id"] == response.headers["X-Request-Id"] == rid
    search.assert_awaited_once_with(
        "travel-guide",
        Q["query"],
        caller_labels=["public"],
        meta_filter={"city": "西安"},
        top_k=20,
        use_rerank=False,
        use_facts=True,
    )
    log.assert_awaited_once_with(
        request_id=rid,
        caller_id="travel",
        collection="travel-guide",
        query=Q["query"],
        top_k=20,
        status=200,
        result=search.return_value,
    )


@pytest.mark.parametrize(
    "fields,status,code",
    [({"collection": "secret"}, 403, "forbidden"), ({"top_k": 0}, 422, "invalid_request")],
)
async def test_reject_before_search(api, fields, status, code):
    client, search, log = api
    r = await client.post("/v1/search", json={**Q, **fields}, headers={"X-Request-Id": "bad"})
    assert r.status_code == status
    assert r.json()["error"]["code"] == code
    assert str(UUID(r.headers["X-Request-Id"])) == r.json()["error"]["request_id"]
    search.assert_not_called()
    assert log.await_count == int(status == 403)


@pytest.mark.parametrize(
    "status,code", [(404, "not_found"), (504, "timeout"), (500, "internal_error")]
)
async def test_error_logging(api, status, code):
    client, search, log = api

    async def slow(*args, **kwargs):
        await asyncio.sleep(2)

    search.side_effect = {404: ValueError("private"), 500: RuntimeError("private"), 504: slow}[
        status
    ]
    r = await client.post("/v1/search", json=Q)
    assert r.status_code == status and "private" not in r.text
    assert r.json()["error"]["code"] == code
    assert (
        r.json()["error"]["request_id"]
        == r.headers["X-Request-Id"]
        == log.await_args.kwargs["request_id"]
    )
    assert log.await_args.kwargs["status"] == status


async def test_retry_header_preserved(api, monkeypatch):
    client, search, _ = api

    async def over_limit():
        raise HTTPException(429, "限流", headers={"Retry-After": "60"})

    monkeypatch.setitem(app.dependency_overrides, require_caller, over_limit)
    r = await client.post("/v1/search", json=Q)
    assert r.status_code == 429 and r.headers["retry-after"] == "60"
    assert r.json()["error"]["code"] == "rate_limited"
    search.assert_not_called()


@pytest.mark.parametrize("enabled", [True, False])
async def test_optional_log_failure_does_not_raise(monkeypatch, enabled):
    acquire = Mock(side_effect=RuntimeError("broken"))
    monkeypatch.setattr(logs, "acquire", acquire)
    monkeypatch.setattr(logs, "get_settings", lambda: SimpleNamespace(api_log_queries=enabled))
    await logs.log_query(
        request_id=str(uuid4()),
        caller_id="test",
        collection="travel-guide",
        query="问题",
        top_k=5,
        status=200,
    )
    assert acquire.call_count == int(enabled)
