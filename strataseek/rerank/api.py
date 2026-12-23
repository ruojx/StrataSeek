"""托管重排接口，默认对接百炼 qwen3-rerank。

只要接口的请求是 {model, query, documents, top_n}、
响应是 {results: [{index, relevance_score}]}，换厂商只需要改 .env。
"""

from __future__ import annotations

import asyncio
import math

import httpx

from strataseek.infra.logging import get_logger
from strataseek.infra.settings import Settings
from strataseek.retrieval.base import Hit

log = get_logger()

MAX_DOC_CHARS = 1000  # 单条候选最多送多少字，防止超过接口的单条长度上限


class ApiReranker:
    name = "api"

    def __init__(self, s: Settings):
        # RERANK_API_KEY 留空时复用 LLM_API_KEY：百炼的重排和 embedding 是同一个 key
        key = (
            s.rerank_api_key.get_secret_value().strip() or s.llm_api_key.get_secret_value().strip()
        )
        if not s.rerank_url or not s.rerank_model:
            raise ValueError("RERANK_BACKEND=api 时必须配置 RERANK_URL 和 RERANK_MODEL")
        if not key or "REPLACE-ME" in key:
            raise ValueError("没有可用的 API Key：先填好 LLM_API_KEY，或单独填 RERANK_API_KEY")

        self._url = s.rerank_url
        self._model = s.rerank_model
        self._timeout = s.rerank_timeout_s
        self._client = httpx.AsyncClient(
            timeout=s.rerank_timeout_s,
            headers={"Authorization": f"Bearer {key}"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def rerank(self, query: str, hits: list[Hit], top_k: int) -> list[Hit]:
        if top_k <= 0:
            return []
        # 同一批候选再次试跑时，失败不能沿用上一次的重排分。
        for hit in hits:
            hit.rerank_score = None
        usable = [h for h in hits if h.content.strip()]
        if not usable or not query.strip():
            return hits[:top_k]

        body = {
            "model": self._model,
            "query": query,
            "documents": [_doc_text(h) for h in usable],
            "top_n": len(usable),
        }
        try:
            async with asyncio.timeout(self._timeout):
                resp = await self._client.post(self._url, json=body)
            if resp.status_code != 200:
                log.warning(f"重排接口返回 HTTP {resp.status_code}，保留原排名")
                return hits[:top_k]
            scores = _parse(resp.json(), len(usable))
        except Exception as exc:  # noqa: BLE001 -- 重排服务发生异常时保留原召回结果
            log.warning(f"重排请求失败（{type(exc).__name__}），保留原排名")
            return hits[:top_k]

        if len(scores) != len(usable):
            log.warning("重排分数缺失或索引无效，保留原排名")
            return hits[:top_k]

        # index 指向过滤掉空正文后的列表。全部校验通过后再写分，同分保持原顺序。
        for idx, score in scores.items():
            usable[idx].rerank_score = score
        ranked = sorted(range(len(usable)), key=scores.__getitem__, reverse=True)
        return [usable[i] for i in ranked[:top_k]]


def _parse(data: dict, n: int) -> dict[int, float]:
    """请求 top_n=n，检查每条正文是否恰有一个有效分数。"""
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list) or len(results) != n:
        return {}
    scores = {}
    for item in results:
        if not isinstance(item, dict):
            return {}
        idx, score = item.get("index"), item.get("relevance_score")
        if type(idx) is not int or idx in scores or not 0 <= idx < n:
            return {}
        if score is None or isinstance(score, bool):
            return {}
        score = float(score)
        if not math.isfinite(score):
            return {}
        scores[idx] = score
    return scores


def _doc_text(hit: Hit) -> str:
    """保留标题路径，给“门票 120 元”这类短句补充所属景点。"""
    crumb = " > ".join(hit.heading_path)
    text = f"{crumb}\n{hit.content}" if crumb else hit.content
    return text[:MAX_DOC_CHARS]
