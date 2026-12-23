"""标定公开旅游攻略的拒答阈值。默认只读，传入 --write 才会更新集合配置。

uv run python -m strataseek.scripts.calibrate_abstain
uv run python -m strataseek.scripts.calibrate_abstain --write
"""

from __future__ import annotations

import argparse
import asyncio
from uuid import UUID

from strataseek.infra.db import acquire, close_pool, init_pool
from strataseek.infra.settings import get_settings
from strataseek.retrieval.pg.searcher import hybrid_search

# 换语料时需要相应地更换两组问题。
HAS_ANSWER = [
    "兵马俑的门票多少钱",
    "从机场到市区怎么走",
    "有什么本地小吃",
    "景区几点开门",
    "推荐住在哪个区域",
    "当地气候怎么样",
]
NO_ANSWER = [
    "量子色动力学的渐近自由",
    "如何配置 Kubernetes 的 Ingress",
    "房贷利率怎么换算",
    "小狗拉肚子吃什么药",
    "asdkjfh qwoieur",
]


async def probe(coll_id: UUID, query: str) -> tuple[float | None, float | None]:
    """返回第一名的融合分和本次召回中最高的余弦分。"""
    hits = await hybrid_search(
        collection_id=coll_id, query=query, caller_labels=["public"], top_k=30
    )
    if not hits:
        return None, None
    dense = [h.dense_score for h in hits if h.dense_score is not None]
    return hits[0].score, max(dense, default=None)


def _f(x: float | None, digits: int) -> str:
    return "  -   " if x is None else f"{x:.{digits}f}"


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--collection", default="travel-guide")
    ap.add_argument("--write", action="store_true", help="将标定结果写入集合的 abstain_config")
    args = ap.parse_args()

    await init_pool()
    try:
        async with acquire() as conn:
            rows = await conn.fetch(
                """SELECT id, embed_model, embed_dim FROM collections
                   WHERE slug = $1 AND status = 'active'""",
                args.collection,
            )
        if len(rows) != 1:
            raise SystemExit(f"需要唯一的活跃集合 {args.collection}，实际找到 {len(rows)} 个")
        coll = rows[0]
        settings = get_settings()
        if settings.embed_backend != "api" or (settings.model_embed, settings.embed_dim) != (
            coll["embed_model"],
            coll["embed_dim"],
        ):
            raise SystemExit("请使用与集合一致的真实向量模型和维度，未写入配置。")

        print("分组      融合分   余弦分   查询")
        pos: list[float] = []
        neg: list[float] = []
        for group, queries, bucket in (("有答案", HAS_ANSWER, pos), ("没答案", NO_ANSWER, neg)):
            for q in queries:
                fused, dense = await probe(coll["id"], q)
                print(f"{group}    {_f(fused, 4)}   {_f(dense, 3)}   {q}")
                if dense is not None:
                    bucket.append(dense)

        if not pos or not neg:
            raise SystemExit("有一组拿不到余弦分，请检查集合数据和查询权限。")

        lo, hi = min(pos), max(neg)
        threshold = round((lo + hi) / 2, 2)
        print(f"\n有答案最低 {lo:.3f}，没答案最高 {hi:.3f}，建议阈值 {threshold:.2f}")
        if lo <= hi:
            print("两组有重叠，请检查样本并用更多标注数据重新标定。")
        elif not hi < threshold <= lo:
            print("保留两位小数后无法分开两组，请检查阈值精度。")

        if args.write:
            if len(pos) != len(HAS_ANSWER) or len(neg) != len(NO_ANSWER):
                raise SystemExit("部分问题缺少余弦分，未写入配置。")
            if not hi < threshold <= lo:
                raise SystemExit("建议阈值未能区分两组样本，未写入配置。")
            async with acquire() as conn:
                saved = await conn.fetchval(
                    """UPDATE collections SET abstain_config = abstain_config || $1::jsonb
                       WHERE id = $2 AND status = 'active'
                       RETURNING abstain_config""",
                    {"enabled": True, "min_dense_score": threshold},
                    coll["id"],
                )
            if saved is None:
                raise SystemExit("标定期间集合状态已改变，未写入配置。")
            print(
                f"已写入 {args.collection} 的 abstain_config，阈值 {saved['min_dense_score']:.2f}"
            )
    finally:
        await close_pool()


if __name__ == "__main__":
    asyncio.run(main())
