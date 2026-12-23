"""拒答信号：检索平台给出建议，由上游决定如何回应。"""

from __future__ import annotations

from dataclasses import dataclass

from strataseek.retrieval.base import Hit

DEFAULT_CONFIG = {"enabled": True, "min_dense_score": 0.45}


@dataclass
class AbstainSignal:
    should_abstain: bool
    reason: str | None  # no_hits、low_score、no_signal，或没有异常
    top_dense_score: float | None
    threshold: float | None
    hit_count: int


def judge(hits: list[Hit], config: dict | None = None) -> AbstainSignal:
    """检查召回结果中的最高余弦分，config 来自 collections.abstain_config。"""
    cfg = {**DEFAULT_CONFIG, **(config or {})}
    n = len(hits)
    if not cfg["enabled"]:
        return AbstainSignal(False, None, None, None, n)

    threshold = float(cfg["min_dense_score"])
    if n == 0:
        return AbstainSignal(True, "no_hits", None, threshold, 0)

    # 融合排名第一的结果未必拥有最高余弦分。纯全文命中没有余弦分。
    dense = [h.dense_score for h in hits if h.dense_score is not None]
    if not dense:
        return AbstainSignal(False, "no_signal", None, threshold, n)

    top = max(dense)
    low = top < threshold  # 用原始精度比较，只在展示时四舍五入。
    return AbstainSignal(low, "low_score" if low else None, round(top, 4), threshold, n)
