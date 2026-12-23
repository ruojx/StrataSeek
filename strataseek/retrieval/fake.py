"""FakeRetriever。给契约测试和离线开发用。"""

from __future__ import annotations

from uuid import UUID

from strataseek.retrieval.base import Hit


class FakeRetriever:
    """只返回预设命中，不连接数据库。调用参数用于记录，不执行权限或元数据过滤。"""

    def __init__(self, canned: list[Hit] | None = None):
        self._canned = list(canned or [])
        self.calls: list[dict] = []

    async def search(
        self,
        collection_id: UUID,
        query: str,
        caller_labels: list[str],
        meta_filter: dict | None = None,
        top_k: int = 10,
    ) -> list[Hit]:
        self.calls.append(
            {
                "collection_id": collection_id,
                "query": query,
                "caller_labels": list(caller_labels),
                "meta_filter": dict(meta_filter or {}),
                "top_k": top_k,
            }
        )
        ordered = sorted(self._canned, key=lambda h: h.score, reverse=True)
        return ordered[:top_k]

    def set_hits(self, hits: list[Hit]) -> None:
        """替换下一次检索的预设结果，保留历史调用记录。"""
        self._canned = list(hits)
