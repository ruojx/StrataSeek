"""5.3 在同一批公开候选中，对比 RRF 与重排的第一名和重排耗时。"""

from __future__ import annotations

import argparse
import asyncio
import statistics
import time

from strataseek.infra.db import acquire, close_pool, init_pool
from strataseek.infra.settings import get_settings
from strataseek.rerank import close_reranker, get_reranker
from strataseek.retrieval.base import Hit
from strataseek.retrieval.pg.searcher import hybrid_search

QUERIES = [
    "兵马俑的门票多少钱",
    "从机场到市区怎么走",
    "有什么本地小吃值得尝",
    "景区几点开门",
    "需要提前预约吗",
    "住在哪个区域比较方便",
    "冬天去合适吗",
    "有没有适合带孩子去的地方",
    "当地交通卡怎么买",
    "去下一个城市坐什么车",
]


def preview(hit: Hit) -> str:
    path = " / ".join(hit.heading_path)
    return f"{path} | {' '.join(hit.content.split())[:60]}"


async def main(show_top: bool = False) -> None:
    settings = get_settings()
    reranker = get_reranker()
    if reranker.name == "noop":
        print("RERANK_BACKEND=noop，未开启模型重排，跳过对照。请先按 5.2.3 配置 api。")
        return

    try:
        await init_pool()
        async with acquire() as conn:
            coll_id = await conn.fetchval(
                """SELECT c.id FROM collections c JOIN tenants t ON t.id = c.tenant_id
                   WHERE t.slug = 'demo' AND c.slug = 'travel-guide' AND c.status = 'active'"""
            )
        if coll_id is None:
            raise SystemExit("找不到 demo 租户的活跃集合 travel-guide，请检查 ingest_corpus。")

        print(f"候选数 {settings.rerank_candidates}\n")
        print("原排名  第1名  重排耗时   查询")
        positions: list[int] = []
        costs: list[float] = []

        for q in QUERIES:
            # A 组就是未重排的 RRF 结果。每题只召回一次，B 组用同一批候选。
            hits = await hybrid_search(
                collection_id=coll_id,
                query=q,
                caller_labels=["public"],
                top_k=settings.rerank_candidates,
            )
            if not hits:
                print(f"   -     -          -   {q}（没有召回）")
                continue
            before = [h.chunk_id for h in hits]
            original_top = hits[0]

            # 只计重排调用和本地处理，不计向量化和 PostgreSQL 检索。
            start = time.perf_counter()
            ranked = await reranker.rerank(q, hits, top_k=len(hits))
            cost = (time.perf_counter() - start) * 1000

            # 服务降级保留原顺序，不能把降级当成“模型没有换第一名”。
            if not ranked or ranked[0].rerank_score is None:
                raise SystemExit(f"「{q}」未真正重排，对照作废。请先运行 verify_rerank 排查。")

            winner = ranked[0]
            pos = before.index(winner.chunk_id) + 1
            positions.append(pos)
            costs.append(cost)
            print(f"{pos:>4}    {'换了' if pos != 1 else '没换'}   {cost:6.0f} ms   {q}")
            if show_top:
                print(f"        关：{preview(original_top)}")
                print(f"        开：{preview(winner)}")

        if not positions:
            raise SystemExit("所有问题都没有召回，无法比较。")
        changed = sum(p != 1 for p in positions)
        print("\n" + "=" * 48)
        print(f"第 1 名被换掉    {changed}/{len(positions)}")
        print(f"重排耗时中位数  {statistics.median(costs):.0f} ms")
    finally:
        await close_pool()
        await close_reranker()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--show-top", action="store_true", help="显示重排前后首条证据的摘要")
    asyncio.run(main(show_top=parser.parse_args().show_top))
