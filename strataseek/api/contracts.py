"""对外契约。Pydantic 校验请求，显式选择可返回给调用方的字段。"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from strataseek.context.models import Citation, Evidence, FactRef
    from strataseek.pipeline import SearchResult


class SearchRequest(BaseModel):
    """权限标签与允许访问的集合由服务端根据 API Key 决定。"""

    collection: str = Field(min_length=1, max_length=64)
    query: str = Field(min_length=1, max_length=500)
    top_k: int | None = Field(default=None, ge=1, le=50)
    filters: dict[str, Any] | None = None
    use_rerank: bool = True
    use_facts: bool = True


def _iso(value: date | None) -> str | None:
    return None if value is None else value.isoformat()


def _citation(c: Citation) -> dict:
    return {
        "document_id": str(c.document_id),
        "source_uri": c.source_uri,
        "title": c.title,
        "url": c.url,
        "license": c.license,
        "heading_path": list(c.heading_path),
        "char_start": c.char_start,
        "char_end": c.char_end,
        "locator_kind": c.locator_kind,
        "verified_at": _iso(c.verified_at),
    }


def _fact(f: FactRef) -> dict:
    return {
        "ref": f.ref,
        "entity": f.entity,
        "attribute": f.attribute,
        "label": f.label,
        "qualifier": f.qualifier,
        "value": f.value,
        "status": f.status,
        "verified_at": _iso(f.verified_at),
        "source_url": f.source_url,
        "written_values": list(f.written_values),
    }


def _evidence(e: Evidence) -> dict:
    return {
        "chunk_id": e.chunk_id,
        "text": e.text,
        "context": e.context,
        "context_level": e.context_level,
        "citation": _citation(e.citation),
        "facts": [_fact(f) for f in e.facts],
        "score": e.score,
        "rerank_score": e.rerank_score,
        "dense_score": e.dense_score,
        "sparse_score": e.sparse_score,
        "sibling_hits": e.sibling_hits,
    }


def to_payload(result: SearchResult, request_id: str) -> dict:
    """构造成功响应，不传出内部 debug 信息和召回排名。"""
    a = result.abstain
    return {
        "request_id": request_id,
        "query": result.query,
        "abstain": {
            "should_abstain": a.should_abstain,
            "reason": a.reason,
            "top_dense_score": a.top_dense_score,
            "threshold": a.threshold,
        },
        "evidences": [_evidence(e) for e in result.evidences],
        "timings": dict(result.timings),
    }


def error_payload(code: str, message: str, request_id: str | None) -> dict:
    """上游按 code 分支，按 request_id 关联日志。"""
    return {"error": {"code": code, "message": message, "request_id": request_id}}


def collections_payload(rows: list) -> dict:
    return {
        "collections": [
            {"slug": r["slug"], "title": r["title"], "facts_enabled": r["facts_enabled"]}
            for r in rows
        ]
    }


STATUS_CODES: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    422: "invalid_request",
    429: "rate_limited",
    500: "internal_error",
    503: "unavailable",
    504: "timeout",
}


def code_of(status: int) -> str:
    return STATUS_CODES.get(status, "error")


def redact(query: str, limit: int = 500) -> str:
    """只截断日志中的超长问题，不做敏感信息脱敏。"""
    return query if len(query) <= limit else query[:limit] + "…"
