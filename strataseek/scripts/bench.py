"""并发压测标注集的有答案问题，统计各阶段耗时，不写评测表。"""

from __future__ import annotations

import argparse
import asyncio
import time
from collections import Counter

from strataseek.eval.metrics import pad, percentile
from strataseek.infra.db import acquire, close_pool, init_pool
from strataseek.infra.settings import get_settings
from strataseek.pipeline import search_evidence
from strataseek.rerank import close_reranker

STAGES = ("lookup_ms", "recall_ms", "rerank_ms", "expand_ms", "facts_ms", "assemble_ms")
BUDGET_MS = 800


async def load_queries(slug: str) -> list[str]:
    async with acquire() as conn:
        matches = await conn.fetch(
            "SELECT id FROM collections WHERE slug=$1 AND status='active'", slug
        )
        if len(matches) != 1:
            raise ValueError(f"活跃集合 {slug} 不存在或不唯一")
        rows = await conn.fetch(
            "SELECT query FROM eval_queries WHERE collection_id=$1 AND kind='answerable' ORDER BY qid",
            matches[0]["id"],
        )
    if not rows:
        raise ValueError("标注集里没有有答案的问题，先跑 7.2 的导入脚本")
    return [row["query"] for row in rows]


async def benchmark(args, queries: list[str]) -> int:
    s = get_settings()
    # 多个协程共用一个迭代器。取下一个序号和问题之间没有 await。
    tickets = iter(range(args.requests))
    totals: list[float] = []
    stages = {k: [] for k in STAGES}
    failures = Counter()
    reranked = facts = 0

    async def worker():
        nonlocal reranked, facts
        for i in tickets:
            query = queries[i % len(queries)]
            started = time.perf_counter()
            try:
                result = await search_evidence(
                    args.collection,
                    query,
                    caller_labels=["public"],
                    top_k=s.eval_top_k,
                    use_rerank=not args.no_rerank,
                    use_facts=not args.no_facts,
                )
            except Exception as exc:  # noqa: BLE001 -- 单次请求失败计入统计，继续剩余压测
                failures[type(exc).__name__] += 1
                continue
            totals.append((time.perf_counter() - started) * 1000)
            reranked += int(result.debug["reranked"])
            facts += int(result.debug["facts_enabled"])
            for k in STAGES:
                if k in result.timings:
                    stages[k].append(result.timings[k])

    start = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(min(args.requests, args.concurrency))))
    wall = time.perf_counter() - start
    n = len(totals)
    print(
        f"并发 {args.concurrency}，请求 {n} 成功 / {failures.total()} 失败，"
        f"耗时 {wall:.2f} 秒，吞吐 {n / max(wall, 0.001):.2f} 次/秒"
    )
    print(
        f"重排开关 {'关' if args.no_rerank else '开'}，实际重排 {reranked}/{n}，"
        f"事实层生效 {facts}/{n}，题库 {len(queries)} 题，top_k={s.eval_top_k}"
    )
    if failures:
        print("失败类型", dict(failures))
    print("  " + pad("阶段（毫秒）", 16) + f"{'P50':>9}{'P95':>9}{'P99':>9}")
    for k, values in [*stages.items(), ("合计", totals)]:
        if values:
            print(
                "  " + pad(k, 16) + "".join(f"{percentile(values, p):>9.1f}" for p in (50, 95, 99))
            )
    if n:
        print(f"超过 {BUDGET_MS} 毫秒的请求 {sum(t > BUDGET_MS for t in totals)}/{n}")
        if percentile(totals, 95) > BUDGET_MS:
            print(f"⚠️ P95 超过 {BUDGET_MS} 毫秒的预算")
    if not args.no_rerank and reranked != n:
        print("注意：部分请求未实际重排，需检查服务回退或空召回。")
    return int(bool(failures) or not n)


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--collection", default="travel-guide")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--requests", type=int, default=60)
    ap.add_argument("--no-rerank", action="store_true")
    ap.add_argument("--no-facts", action="store_true")
    args = ap.parse_args()
    if min(args.requests, args.concurrency) < 1:
        ap.error("并发和请求数必须为正整数")
    await init_pool()
    try:
        return await benchmark(args, await load_queries(args.collection))
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    finally:
        await close_reranker()
        await close_pool()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
