"""拒答信号和标定脚本的契约，用构造的命中测试，不访问模型接口。"""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from strataseek.context.abstain import AbstainSignal, judge
from strataseek.retrieval.base import Hit
from strataseek.scripts import calibrate_abstain


def _hit(dense_score: float | None) -> Hit:
    return Hit(
        chunk_id=str(uuid4()),
        document_id=uuid4(),
        parent_id=None,
        heading_path=["测试"],
        content="样本",
        char_start=0,
        char_end=2,
        score=0.0153,
        dense_score=dense_score,
        dense_rank=1 if dense_score is not None else None,
        sparse_rank=1,
        sparse_score=0.1,
        rerank_score=0.99,
    )


@pytest.mark.parametrize(
    ("scores", "config", "expected"),
    [
        ([], None, AbstainSignal(True, "no_hits", None, 0.45, 0)),
        ([], {"enabled": False}, AbstainSignal(False, None, None, None, 0)),
        ([None], {}, AbstainSignal(False, "no_signal", None, 0.45, 1)),
        ([0.0], None, AbstainSignal(True, "low_score", 0.0, 0.45, 1)),
        ([0.44999], None, AbstainSignal(True, "low_score", 0.45, 0.45, 1)),
        ([0.44], {"min_dense_score": 0.44}, AbstainSignal(False, None, 0.44, 0.44, 1)),
        ([0.27, None, 0.563], None, AbstainSignal(False, None, 0.563, 0.45, 3)),
    ],
)
def test_judge(scores, config, expected):
    assert judge([_hit(score) for score in scores], config) == expected


async def test_probe_uses_highest_dense_score_not_first(monkeypatch):
    hits = [_hit(None), _hit(0.273), _hit(0.563)]
    search = AsyncMock(return_value=hits)
    monkeypatch.setattr(calibrate_abstain, "hybrid_search", search)
    cid = uuid4()
    assert await calibrate_abstain.probe(cid, "测试") == (hits[0].score, 0.563)
    search.assert_awaited_once_with(
        collection_id=cid, query="测试", caller_labels=["public"], top_k=30
    )
