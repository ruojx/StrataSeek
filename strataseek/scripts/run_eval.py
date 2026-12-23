"""跑一次评测，把配置和指标存进 eval_runs。

用法：
    uv run python -m strataseek.scripts.run_eval --label baseline --no-rerank --no-facts
    uv run python -m strataseek.scripts.run_eval --label full --judge
"""

from __future__ import annotations

import argparse
import asyncio

from strataseek.eval.metrics import render
from strataseek.eval.runner import run_eval
from strataseek.infra.db import acquire, close_pool, init_pool
from strataseek.infra.settings import get_settings
from strataseek.rerank import close_reranker


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--collection", default="travel-guide")
    ap.add_argument("--label", required=True, help="这次跑的名字，比如 baseline、rerank-on")
    ap.add_argument("--top-k", type=int)
    ap.add_argument("--no-rerank", action="store_true")
    ap.add_argument("--no-facts", action="store_true")
    ap.add_argument("--judge", action="store_true", help="调裁判模型评证据够不够，会花钱")
    args = ap.parse_args()

    if args.top_k is not None and not 1 <= args.top_k <= 20:
        ap.error("--top-k 必须在 1 至 20 之间")
    if not args.label.strip():
        ap.error("运行标签不能为空")
    s = get_settings()
    await init_pool()
    try:
        async with acquire() as conn:
            matches = await conn.fetch(
                "SELECT id FROM collections WHERE slug = $1 AND status = 'active'", args.collection
            )
        if len(matches) != 1:
            raise SystemExit(f"活跃集合 {args.collection} 不存在或不唯一")
        coll_id = matches[0]["id"]
        run_id, metrics, _ = await run_eval(
            s,
            args.collection,
            coll_id,
            args.label,
            top_k=args.top_k or s.eval_top_k,
            use_rerank=not args.no_rerank,
            use_facts=not args.no_facts,
            use_judge=args.judge,
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    finally:
        await close_reranker()
        await close_pool()

    print(f"\n运行 {run_id}")
    print(render(metrics))


if __name__ == "__main__":
    asyncio.run(main())
