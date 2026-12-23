"""上游客户端契约，使用模拟 HTTP 响应，不请求模型。"""

import json
from unittest.mock import AsyncMock

import httpx
import pytest

from sdk.strataseek_client import (
    StrataSeekAuthError,
    StrataSeekClient,
    StrataSeekError,
    StrataSeekRateLimited,
    StrataSeekUnavailable,
    parse_result,
    render_for_prompt,
)


def client(handler):
    return StrataSeekClient(
        "https://example.test",
        "demo",
        http=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


async def test_search():
    def serve(req):
        assert req.method == "POST" and req.url.path == "/v1/search"
        assert req.headers["Authorization"] == "Bearer demo"
        assert json.loads(req.content) == {
            "collection": "travel-guide",
            "query": "票价",
            "top_k": 5,
            "filters": {"city": "西安"},
        }
        return httpx.Response(
            200,
            json={
                "request_id": "r",
                "query": "票价",
                "abstain": {"should_abstain": True, "reason": "no_hits"},
                "evidences": [],
            },
        )

    async with client(serve) as c:
        result = await c.search("travel-guide", "票价", top_k=5, filters={"city": "西安"})
    assert result.abstain_reason == "no_hits"
    assert "暂时无法回答" in render_for_prompt(result)


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
async def test_no_retry(status):
    calls = []

    def serve(req):
        calls.append(req)
        return httpx.Response(status, headers={"X-Request-Id": "rid"}, text="error")

    async with client(serve) as c:
        with pytest.raises(StrataSeekAuthError if status in (401, 403) else StrataSeekError) as exc:
            await c.collections()
    assert len(calls) == 1 and exc.value.request_id == "rid"


@pytest.mark.parametrize(
    ("status", "error"),
    [(429, StrataSeekRateLimited), (503, StrataSeekUnavailable), (0, StrataSeekUnavailable)],
)
async def test_retry_budget(monkeypatch, status, error):
    sleep = AsyncMock()
    monkeypatch.setattr("sdk.strataseek_client.asyncio.sleep", sleep)
    calls = []

    def serve(req):
        calls.append(req)
        if not status:
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(status, headers={"Retry-After": "60"})

    async with client(serve) as c:
        with pytest.raises(error):
            await c.collections()
    assert len(calls) == 3 and sleep.await_count == 2
    if status == 429:
        sleep.assert_awaited_with(10.0)


@pytest.mark.parametrize(
    ("status", "note"),
    [("verified", "核实于"), ("expired", "可能已有变化"), ("unverified", "未经核实")],
)
def test_prompt(status, note):
    fact = {
        "ref": "F1",
        "entity": "景区",
        "label": "门票价格",
        "qualifier": "全年",
        "value": "100",
        "status": status,
        "verified_at": "2025-01-01",
    }
    item = {
        "chunk_id": "c",
        "text": "旧价",
        "context": "〔F1 门票价格〕",
        "context_level": "parent",
        "facts": [fact],
        "citation": {
            "source_uri": "西安.md",
            "heading_path": ["景点"],
            "char_start": 1,
            "char_end": 3,
        },
    }
    result = parse_result(
        {
            "request_id": "r",
            "query": "票价",
            "abstain": {"should_abstain": False},
            "evidences": [item, item],
        }
    )
    prompt = render_for_prompt(result)
    assert "旧价" not in prompt and "〔F1 门票价格〕" in prompt
    assert prompt.count("- F1 ") == 1 and note in prompt
    result.should_abstain = True
    assert "F1" not in render_for_prompt(result)
