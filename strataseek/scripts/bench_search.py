"""压测混合检索。默认只在预热时计算 6 个问题的向量。

--compare-serial 用同一份缓存对比串行预处理和线程池预处理。
--no-cache 把向量化计入每次检索；使用 API 时会产生额外请求和费用。
"""

import argparse
import asyncio
import math
import statistics
import sys
import time
from contextlib import nullcontext
from unittest.mock import patch

from strataseek.infra.db import acquire, close_pool, init_pool
from strataseek.infra.embed import get_embedder
from strataseek.retrieval.pg import searcher
from strataseek.retrieval.query import build_tsquery

QUERIES = [
    "兵马俑的门票多少钱",
    "从机场到市区怎么走",
    "有什么本地小吃",
    "开放时间是几点",
    "需要提前预约吗",
    "住宿大概什么价位",
]


class EmbedCache:
    """仅在当前压测进程中复用向量。顺序预热完全部问题后才开始并发。"""

    def __init__(self, embed):
        self.embed = embed
        self.cache = {}
        self.hits = 0

    async def __call__(self, texts: list[str]) -> list[list[float]]:
        key = tuple(texts)
        if key in self.cache:
            self.hits += 1
        else:
            self.cache[key] = await self.embed(texts)
        return self.cache[key]


async def serial_prepare(query: str) -> tuple[list[list[float]], str]:
    """实验对照组：先等向量化完成，再在事件循环线程直接分词。"""
    qvec_list = await get_embedder().embed([query])
    return qvec_list, build_tsquery(query)


def pct(sorted_vals: list[float], p: float) -> float:
    """在已排序的成功请求耗时中，取向上取整的百分位。"""
    return sorted_vals[max(0, math.ceil(len(sorted_vals) * p) - 1)]


async def search(coll_id, query):
    return await searcher.hybrid_search(
        collection_id=coll_id, query=query, caller_labels=["public"], top_k=10
    )


async def bench(coll_id, concurrency: int, total: int) -> int:
    sem = asyncio.Semaphore(concurrency)

    async def one(i: int) -> float:
        async with sem:
            # 单次延迟不计等待信号量的时间，包含等待数据库连接的时间。
            start = time.perf_counter()
            await search(coll_id, QUERIES[i % len(QUERIES)])
            return (time.perf_counter() - start) * 1000

    start = time.perf_counter()
    results = await asyncio.gather(*(one(i) for i in range(total)), return_exceptions=True)
    elapsed = time.perf_counter() - start
    latencies = [r for r in results if isinstance(r, float)]
    errors = total - len(latencies)
    if errors:
        first = next(r for r in results if isinstance(r, BaseException))
        print(f"首个错误：{type(first).__name__}", file=sys.stderr)
    ok = len(latencies)
    if ok:
        latencies.sort()
        print(
            f"并发 {concurrency:<3} 成功 {ok:<4} 失败 {errors:<3} 耗时 {elapsed:6.2f}s  "
            f"QPS {ok / elapsed:7.1f}  p50 {statistics.median(latencies):7.1f}ms  "
            f"p95 {pct(latencies, 0.95):7.1f}ms  p99 {pct(latencies, 0.99):7.1f}ms",
            flush=True,
        )
    else:
        print(f"并发 {concurrency} 全部失败（{errors} 个）", file=sys.stderr)
    return errors


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--total", type=int, default=300, help="每档请求数")
    parser.add_argument("--levels", default="1,5,10,20,50", help="并发档位，逗号分隔")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--no-cache", action="store_true", help="每次请求均调用向量化后端")
    mode.add_argument("--compare-serial", action="store_true", help="附加串行预处理对照组")
    args = parser.parse_args()
    try:
        levels = [int(x) for x in args.levels.split(",")]
    except ValueError:
        parser.error("--levels 请传入逗号分隔的正整数")
    if args.total < 1 or min(levels) < 1:
        parser.error("--total 和并发档位都必须大于 0")

    await init_pool()
    try:
        async with acquire() as conn:
            coll_id = await conn.fetchval(
                """SELECT c.id FROM collections c JOIN tenants t ON t.id = c.tenant_id
                   WHERE t.slug = 'demo' AND c.slug = 'travel-guide' AND c.status = 'active'"""
            )
        if coll_id is None:
            raise SystemExit("找不到 demo 租户的活跃集合 travel-guide")

        embedder = get_embedder()
        cache = EmbedCache(embedder.embed)
        cache_scope = nullcontext() if args.no_cache else patch.object(embedder, "embed", cache)
        label = "端到端（含向量化）" if args.no_cache else "已缓存 embedding"
        print(f"模式：{label}，后端：{embedder.name}，正在预热...", flush=True)
        failures = 0
        with cache_scope:
            for q in QUERIES:
                if not await search(coll_id, q):
                    raise SystemExit(f"预热查询没有命中，请检查集合或权限：{q}")
            print("预热完成，以下统计不包含预热时间。")
            for serial in [False, True] if args.compare_serial else [False]:
                print("串行预处理" if serial else "并发预处理（线程池分词）")
                before = cache.hits
                scope = (
                    patch.object(searcher, "_prepare_query", serial_prepare)
                    if serial
                    else nullcontext()
                )
                with scope:
                    for c in levels:
                        failures += await bench(coll_id, c, args.total)
                if not args.no_cache:
                    print(f"本组向量缓存命中 {cache.hits - before} 次")
        if not args.no_cache:
            print(f"向量化后端调用 {len(cache.cache)} 次，累计缓存命中 {cache.hits} 次")
        if failures:
            raise SystemExit(f"共 {failures} 次检索失败")
    finally:
        await close_pool()


if __name__ == "__main__":
    asyncio.run(main())
