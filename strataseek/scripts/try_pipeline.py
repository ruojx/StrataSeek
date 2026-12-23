"""运行检索链路，打印拒答信号、证据、引用、事实和分段耗时。

用法：uv run python -m strataseek.scripts.try_pipeline "问题" [集合短名] [--no-facts] [--json]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from contextlib import redirect_stdout
from dataclasses import asdict

from strataseek.infra.db import close_pool, init_pool


def _f(x: float | None, digits: int = 3) -> str:
    return "-" if x is None else f"{x:.{digits}f}"


async def run(query: str, slug: str, use_facts: bool = True, *, as_json: bool = False) -> None:
    # 检索模块导入时会绑定控制台日志流，JSON 模式为标准输出单独留出数据通道。
    with redirect_stdout(sys.stderr if as_json else sys.stdout):
        from strataseek.pipeline import search_evidence
        from strataseek.rerank import close_reranker

    await init_pool()
    try:
        r = await search_evidence(
            slug, query, caller_labels=["public"], top_k=3, use_facts=use_facts
        )
    finally:
        await close_pool()
        await close_reranker()

    if as_json:
        # 展示上游拿到的完整检索结果。日期和 UUID 转成字符串，空日期保留为 null。
        print(json.dumps(asdict(r), ensure_ascii=False, indent=2, default=str))
        return

    a = r.abstain
    print(f"\n查询      {r.query}")
    print(
        f"拒答建议  {a.should_abstain}（原因 {a.reason}，"
        f"最高余弦分 {_f(a.top_dense_score, 4)}，阈值 {a.threshold}）"
    )
    print(f"重排      {r.debug['rerank_backend']}，实际重排 {r.debug['reranked']}")
    print(f"事实层    {'开' if r.debug['facts_enabled'] else '关'}")
    print(
        f"候选      {r.debug['candidates']} 条，去重后 {r.debug['unique_sections']} 节，选中 {r.debug['picked']} 条"
    )
    print(f"证据      {len(r.evidences)} 条，上下文共 {r.debug['context_chars']} 字符\n")

    for i, e in enumerate(r.evidences, 1):
        c = e.citation
        print(f"[{i}] 融合 {e.score:.4f}  余弦 {_f(e.dense_score)}  重排 {_f(e.rerank_score)}")
        print(f"    来源    {c.source_uri}  {' > '.join(c.heading_path)}")
        verified = f"  核实日期 {c.verified_at}" if c.verified_at else ""
        print(f"    区间    [{c.char_start}, {c.char_end})  定位粒度 {c.locator_kind}{verified}")
        print(f"    链接    {c.url}")
        print(f"    上下文  {e.context_level}，{len(e.context)} 字符，同节合并 {e.sibling_hits} 条")
        for fact in e.facts:
            when = f"参考日期 {fact.verified_at}" if fact.verified_at else "未核实"
            old = [w for w in fact.written_values if w != fact.value]
            note = f"（正文写的是 {'、'.join(old)}）" if old else ""
            print(
                f"    事实    {fact.ref} {fact.entity} {fact.label}·{fact.qualifier} = "
                f"{fact.value}  {fact.status}，{when}{note}"
            )
        # 优先展示问题中点名的景点，避免总是打印相邻小节的第一个数值。
        focus = next((f for f in e.facts if f.entity and f.entity in query), None)
        mark = e.context.find(f"〔{focus.ref} " if focus else "〔F")
        if mark >= 0:
            snippet = e.context[max(0, mark - 20) : mark + 70].replace("\n", " ")
            print(f"    遮蔽后  …{snippet}…")
        preview = e.text[:110].replace("\n", " ")
        print(f"    正文    {preview}...\n")

    print("耗时（毫秒）")
    for k, v in r.timings.items():
        print(f"    {k:<12}{v}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="检索并查看原文、上下文和事实核验信息")
    parser.add_argument("query", nargs="?", default="兵马俑的门票多少钱")
    parser.add_argument("collection", nargs="?", default="travel-guide")
    parser.add_argument("--no-facts", action="store_true", help="仅本次查询关闭事实层")
    parser.add_argument(
        "--json", action="store_true", help="以 JSON 输出完整检索结果，便于检查上游字段"
    )
    args = parser.parse_args()
    asyncio.run(run(args.query, args.collection, use_facts=not args.no_facts, as_json=args.json))
