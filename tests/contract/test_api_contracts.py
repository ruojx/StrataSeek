"""8.4 公共接口契约，无需连接数据库或模型。"""

import json
from datetime import date
from uuid import uuid4

import pytest
from pydantic import ValidationError

from strataseek.api.contracts import (
    SearchRequest,
    code_of,
    collections_payload,
    error_payload,
    redact,
    to_payload,
)
from strataseek.context.abstain import AbstainSignal
from strataseek.context.models import Citation, Evidence, FactRef
from strataseek.pipeline import SearchResult

BASE = {"collection": "travel-guide", "query": "门票多少？"}


def test_defaults_and_server_only_permissions():
    req = SearchRequest.model_validate(
        {**BASE, "labels": ["admin"], "caller_labels": ["admin"], "caller_id": "x"}
    )
    assert req.model_dump() == {
        **BASE,
        "top_k": None,
        "filters": None,
        "use_rerank": True,
        "use_facts": True,
    }
    req = SearchRequest(
        collection="a" * 64,
        query="问" * 500,
        top_k=50,
        filters={"city": "西安"},
        use_rerank=False,
        use_facts=False,
    )
    assert req.filters == {"city": "西安"} and not req.use_facts and not req.use_rerank
    assert SearchRequest(**BASE, top_k=1).top_k == 1


@pytest.mark.parametrize(
    "field,value",
    [
        ("collection", ""),
        ("collection", "a" * 65),
        ("query", ""),
        ("query", "问" * 501),
        ("top_k", 0),
        ("top_k", 51),
        ("filters", ["city"]),
    ],
)
def test_validation(field, value):
    with pytest.raises(ValidationError) as exc:
        SearchRequest.model_validate({**BASE, field: value})
    assert exc.value.errors()[0]["loc"] == (field,)


def test_public_evidence_and_json():
    doc = uuid4()
    when = date(2026, 12, 23)
    cite = Citation(doc, "a.md", "示例", None, None, ["票价"], 0, 6, "char", when)
    fact = FactRef(
        "F1", "示例", "ticket_price", "门票价格", "全年", "20", "verified", when, None, ["10"]
    )
    ev = Evidence(
        chunk_id="c1",
        text="门票 10元",
        context="门票〔F1 门票价格〕",
        context_level="section",
        citation=cite,
        score=0.03,
        rerank_score=None,
        dense_score=0.8,
        sparse_score=None,
        dense_rank=1,
        sparse_rank=None,
        sibling_hits=2,
        facts=[fact],
    )
    result = SearchResult(
        BASE["query"],
        [ev],
        AbstainSignal(False, None, 0.8, 0.44, 10),
        {"recall_ms": 2.5},
        debug={"internal": True},
    )
    payload = json.loads(json.dumps(to_payload(result, "r1"), allow_nan=False))
    assert set(payload) == {"request_id", "query", "abstain", "evidences", "timings"}
    assert payload["request_id"] == "r1" and payload["query"] == BASE["query"]
    assert payload["timings"] == {"recall_ms": 2.5}
    assert payload["abstain"] == {
        "should_abstain": False,
        "reason": None,
        "top_dense_score": 0.8,
        "threshold": 0.44,
    }
    assert payload["evidences"] == [
        {
            "chunk_id": "c1",
            "text": "门票 10元",
            "context": "门票〔F1 门票价格〕",
            "context_level": "section",
            "citation": {
                "document_id": str(doc),
                "source_uri": "a.md",
                "title": "示例",
                "url": None,
                "license": None,
                "heading_path": ["票价"],
                "char_start": 0,
                "char_end": 6,
                "locator_kind": "char",
                "verified_at": "2026-12-23",
            },
            "facts": [
                {
                    "ref": "F1",
                    "entity": "示例",
                    "attribute": "ticket_price",
                    "label": "门票价格",
                    "qualifier": "全年",
                    "value": "20",
                    "status": "verified",
                    "verified_at": "2026-12-23",
                    "source_url": None,
                    "written_values": ["10"],
                }
            ],
            "score": 0.03,
            "rerank_score": None,
            "dense_score": 0.8,
            "sparse_score": None,
            "sibling_hits": 2,
        }
    ]
    cite.verified_at = fact.verified_at = None
    fact.status = "unverified"
    public = to_payload(result, "r2")["evidences"][0]
    assert public["citation"]["verified_at"] is None and public["facts"][0]["verified_at"] is None


def test_no_hits_is_a_success_payload():
    result = SearchResult("未知", [], AbstainSignal(True, "no_hits", None, 0.44, 0), {})
    payload = to_payload(result, "r")
    assert payload["evidences"] == [] and payload["abstain"]["reason"] == "no_hits"
    assert payload["abstain"]["should_abstain"] and "error" not in payload


def test_errors_collections_and_query_limit():
    assert [code_of(s) for s in (400, 401, 403, 404, 422, 429, 500, 503, 504, 999)] == [
        "bad_request",
        "unauthorized",
        "forbidden",
        "not_found",
        "invalid_request",
        "rate_limited",
        "internal_error",
        "unavailable",
        "timeout",
        "error",
    ]
    assert error_payload(code_of(403), "无权访问", None) == {
        "error": {"code": "forbidden", "message": "无权访问", "request_id": None}
    }
    row = {"slug": "travel-guide", "title": "攻略", "facts_enabled": True}
    assert collections_payload([{**row, "internal": "private"}]) == {"collections": [row]}
    assert collections_payload([]) == {"collections": []}
    assert redact("问" * 500) == "问" * 500
    assert redact("问" * 501) == "问" * 500 + "…"
