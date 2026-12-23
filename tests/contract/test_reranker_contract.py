"""重排契约。HTTP 由本地替身响应，测试不访问百炼。"""

from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import SecretStr

from strataseek import rerank
from strataseek.infra.settings import get_settings
from strataseek.rerank.api import MAX_DOC_CHARS, ApiReranker
from strataseek.rerank.noop import NoopReranker
from strataseek.scripts.verify_rerank import DOCS, QUERY, make_hit


@pytest.fixture
def hits():
    return [make_hit(i, path, text) for i, (path, text) in enumerate(DOCS)]


@pytest.fixture
async def api(monkeypatch):
    settings = get_settings().model_copy(
        update={
            "rerank_backend": "api",
            "rerank_api_key": SecretStr("test-only"),
            "rerank_url": "https://example.invalid/reranks",
        }
    )
    monkeypatch.setattr(rerank, "get_settings", lambda: settings)
    monkeypatch.setattr(rerank, "_reranker", None)
    ranker = rerank.get_reranker()
    assert isinstance(ranker, ApiReranker)
    assert ranker is rerank.get_reranker()
    monkeypatch.setattr(ranker._client, "post", AsyncMock())
    try:
        yield ranker
    finally:
        await rerank.close_reranker()


async def test_noop_preserves_order(monkeypatch, hits):
    settings = get_settings().model_copy(update={"rerank_backend": "noop"})
    monkeypatch.setattr(rerank, "get_settings", lambda: settings)
    monkeypatch.setattr(rerank, "_reranker", None)
    ranker = rerank.get_reranker()
    assert isinstance(ranker, NoopReranker)
    result = await ranker.rerank(QUERY, hits, 2)
    assert result == hits[:2]
    assert all(h.rerank_score is None for h in result)


async def test_rerank_maps_filtered_indices_and_preserves_evidence(api, hits):
    hits[0] = make_hit(0, [], " ")
    hits[2] = make_hit(2, ["西安"], "长文" * 700)
    before = [(h.chunk_id, h.content, h.char_start, h.char_end, h.score) for h in hits]
    api._client.post.return_value = httpx.Response(
        200,
        json={
            "results": [
                {"index": 1, "relevance_score": 0.0},
                {"index": 0, "relevance_score": 0.98},
            ]
        },
    )
    result = await api.rerank(QUERY, hits, 1)
    sent = api._client.post.call_args.kwargs["json"]
    assert sent["top_n"] == 2
    assert sent["documents"][0] == "西安 > 兵马俑\n" + hits[1].content
    assert len(sent["documents"][1]) == MAX_DOC_CHARS
    assert result == [hits[1]]
    assert [h.rerank_score for h in hits] == [None, 0.98, 0.0]
    assert before == [(h.chunk_id, h.content, h.char_start, h.char_end, h.score) for h in hits]


async def test_no_call_for_empty_input(api, hits):
    assert await api.rerank(QUERY, [], 3) == []
    assert await api.rerank(QUERY, hits, 0) == []
    assert await api.rerank(" ", hits, 2) == hits[:2]
    api._client.post.assert_not_awaited()


@pytest.mark.parametrize("failure", ["401", "timeout", "bad_json", "partial", "duplicate", "nan"])
async def test_failure_preserves_original_top_k(api, hits, failure):
    hits[0].rerank_score = 0.8
    post = api._client.post
    if failure == "401":
        post.return_value = httpx.Response(401)
    elif failure == "timeout":
        post.side_effect = httpx.ReadTimeout("mock")
    elif failure == "bad_json":
        post.return_value = httpx.Response(200, text="invalid")
    else:
        rows = [{"index": i, "relevance_score": 0.1 * i} for i in range(3)]
        if failure == "partial":
            rows = rows[:1]
        elif failure == "duplicate":
            rows[2]["index"] = 1
        else:
            rows[2]["relevance_score"] = "NaN"
        post.return_value = httpx.Response(200, json={"results": rows})
    result = await api.rerank(QUERY, hits, 2)
    assert [h.chunk_id for h in result] == ["smoke-0", "smoke-1"]
    assert all(h.rerank_score is None for h in hits)
