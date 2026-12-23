"""开发环境检索调试接口。调用者标签仅供在本机模拟身份。"""

import time
from pathlib import Path

from fastapi import APIRouter, HTTPException
from openai import APIError
from pydantic import BaseModel, Field

from strataseek.common.vectors import to_halfvec_literal
from strataseek.infra.db import acquire
from strataseek.infra.settings import get_settings
from strataseek.retrieval.pg.searcher import _prepare_query

router = APIRouter(prefix="/debug", tags=["debug"])
_SQL = (Path(__file__).resolve().parents[2] / "retrieval/pg/sql/debug_search.sql").read_text(
    encoding="utf-8"
)


class DebugQuery(BaseModel):
    query: str = ""
    collection: str = "travel-guide"
    caller_labels: list[str] = Field(default_factory=lambda: ["public"])
    meta_filter: dict = Field(default_factory=dict)
    top_k: int = Field(10, ge=1, le=100)
    weight_dense: float = Field(0.5, ge=0, allow_inf_nan=False)
    weight_sparse: float = Field(0.5, ge=0, allow_inf_nan=False)
    rrf_k: int = Field(60, ge=0, le=2147483647)


@router.post("/search")
async def debug_search(payload: DebugQuery):
    """一次检索返回两路候选、融合结果、实际分词表达式和各阶段耗时。"""
    if get_settings().app_env != "development":
        raise HTTPException(403, "调试接口仅开发环境可用")
    query = payload.query.strip()
    if not query:
        raise HTTPException(400, "query 不能为空")
    if not (payload.weight_dense or payload.weight_sparse):
        raise HTTPException(400, "至少有一路权重需要大于 0")

    # 省略标签时默认 public；显式传入空列表时保持 4.4 的默认拒绝行为。
    labels = [label.strip() for label in payload.caller_labels if label.strip()]
    if not labels:
        return {
            "query": query,
            "tsquery": "",
            "dense": [],
            "sparse": [],
            "merged": [],
            "timings": {"lookup_ms": 0, "prepare_ms": 0, "sql_ms": 0, "total_ms": 0},
        }

    start = time.perf_counter()
    async with acquire() as conn:
        coll_id = await conn.fetchval(
            """SELECT c.id FROM collections c JOIN tenants t ON t.id = c.tenant_id
               WHERE t.slug = 'demo' AND c.slug = $1 AND c.status = 'active'""",
            payload.collection,
        )
    if coll_id is None:
        raise HTTPException(404, f"集合不存在或未激活 {payload.collection}")
    lookup_end = time.perf_counter()

    try:
        vectors, tsquery = await _prepare_query(query)
    except APIError:
        raise HTTPException(502, "向量化请求失败，请检查模型配置和网络连接") from None
    vector = to_halfvec_literal(vectors[0])
    prepare_end = time.perf_counter()

    async with acquire() as conn, conn.transaction(readonly=True):
        await conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
        await conn.execute("SET LOCAL hnsw.max_scan_tuples = 20000")
        row = await conn.fetchrow(
            _SQL,
            coll_id,
            labels,
            payload.meta_filter,
            vector,
            tsquery,
            50,
            50,
            payload.weight_dense,
            payload.weight_sparse,
            payload.rrf_k,
            payload.top_k,
        )
    end = time.perf_counter()
    return {
        "query": query,
        "tsquery": tsquery,
        "dense": row["dense"] or [],
        "sparse": row["sparse"] or [],
        "merged": row["merged"] or [],
        "timings": {
            "lookup_ms": (lookup_end - start) * 1000,
            "prepare_ms": (prepare_end - lookup_end) * 1000,
            "sql_ms": (end - prepare_end) * 1000,
            "total_ms": (end - start) * 1000,
        },
    }
