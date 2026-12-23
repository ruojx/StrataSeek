"""按集合对照两次评测，支持最近的标签或完整 run_id。

uv run python -m strataseek.scripts.compare_eval --base baseline --new rerank-on [--gate]
退出码 0 表示正常，1 表示超出回归阈值，2 表示输入有误或两次题目无法对齐。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from math import inf

from strataseek.eval.metrics import LABELS, gate_check, pad
from strataseek.infra.db import acquire, close_pool, init_pool

_RUN_SQL = """
SELECT run_id, label, config, metrics, created_at
FROM eval_runs
WHERE collection_id = $1 AND (run_id = $2 OR label = $2)
ORDER BY (run_id = $2) DESC, created_at DESC, run_id DESC
LIMIT 1
"""

_RESULTS_SQL = """
SELECT r.qid, r.hit_rank, q.query, q.kind, r.abstained, r.judge
FROM eval_results r
LEFT JOIN eval_queries q ON q.qid = r.qid AND q.collection_id = $2
WHERE r.run_id = $1
ORDER BY r.qid
"""


async def load_run(conn, collection_id, ref: str):
    run = await conn.fetchrow(_RUN_SQL, collection_id, ref)
    if run is None:
        raise ValueError(f"找不到运行记录：{ref}")
    rows = await conn.fetch(_RESULTS_SQL, run["run_id"], collection_id)
    items = {row["qid"]: row for row in rows}
    if len(items) != run["metrics"]["queries"] or not items:
        raise ValueError(f"{ref} 逐题记录不完整")
    return run, items


def _conf(row) -> str:
    c = row["config"]
    return (
        f"rerank={c.get('use_rerank')} candidates={c.get('rerank_candidates', '-')} "
        f"facts={c.get('facts_enabled', c.get('use_facts'))} "
        f"top_k={c.get('top_k')} judge={c.get('judge_model') or '-'}"
    )


def _delta(base, new) -> str:
    if base is None or new is None:
        return "-"
    d = new - base
    return f"{d:+.4f}" if abs(d) < 100 else f"{d:+.1f}"


def _rank(rank):
    return "未命中" if rank is None else f"第 {rank}"


def changes(base_items, new_items):
    """先按题号对齐。排名、拒答建议和证据判定分别比较。"""
    if base_items.keys() != new_items.keys():
        raise ValueError("两次运行的题号集合不同，不能作为同题对照")
    better, worse, abstain, verdict = [], [], [], []
    for qid, nrow in new_items.items():
        brow = base_items[qid]
        query = nrow["query"]
        if query is None or nrow["kind"] != brow["kind"]:
            raise ValueError(f"题目 {qid} 已缺失或类型不同，无法复核")
        if brow["abstained"] != nrow["abstained"]:
            abstain.append(
                (
                    query,
                    "拒答" if brow["abstained"] else "继续",
                    "拒答" if nrow["abstained"] else "继续",
                )
            )
        if nrow["kind"] != "answerable":
            continue
        b, n = brow["hit_rank"], nrow["hit_rank"]
        if b != n:
            group = better if (n or inf) < (b or inf) else worse
            group.append((query, _rank(b), _rank(n)))
        old, new = brow["judge"], nrow["judge"]
        if old and new and old != new:
            verdict.append((query, old, new))
    return better, worse, abstain, verdict


def compare(base, new, base_items, new_items, *, gate=False) -> int:
    better, worse, abstain, verdict = changes(base_items, new_items)
    print(f"基线  {base['run_id']}  {_conf(base)}")
    print(f"新跑  {new['run_id']}  {_conf(new)}\n")
    print("  " + pad("指标", 32) + pad("基线", 12) + pad("新跑", 12) + "变化")
    bm, nm = base["metrics"], new["metrics"]
    for key, label in LABELS.items():
        b, n = bm.get(key), nm.get(key)
        print(
            "  "
            + pad(label, 32)
            + pad("-" if b is None else str(b), 12)
            + pad("-" if n is None else str(n), 12)
            + _delta(b, n)
        )
    for status in sorted(set(bm.get("facts", {})) | set(nm.get("facts", {}))):
        b, n = bm.get("facts", {}).get(status, 0), nm.get("facts", {}).get(status, 0)
        print(
            "  " + pad(f"事实次数 {status}", 32) + pad(str(b), 12) + pad(str(n), 12) + f"{n - b:+d}"
        )

    groups = [("变好的问题", better), ("变坏的问题", worse), ("拒答建议变化", abstain)]
    if bm.get("judged") and nm.get("judged"):
        paired = sum(
            bool(row["judge"] and new_items[qid]["judge"]) for qid, row in base_items.items()
        )
        print(f"\n两轮均获裁判判定的题目共 {paired} 条")
        if paired != bm["judged"] or paired != nm["judged"]:
            print("注意：两轮有效判定的题目不同，支撑率按各自分母计算。")
        groups.append(("裁判判定变化", verdict))
    for title, group in groups:
        print(f"\n{title}（{len(group)} 条，最多显示 10 条）：")
        for query, before, after in group[:10]:
            print("  " + pad(query[:28], 44) + f"{before} → {after}")

    if gate:
        problems = gate_check(bm, nm)
        if problems:
            print("\n回归闸门：❌ 不通过")
            for problem in problems:
                print("  " + problem)
            return 1
        print("\n回归闸门：✅ 通过（仅比较双方都有的受检指标）")
    return 0


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--collection", default="travel-guide")
    ap.add_argument("--base", required=True)
    ap.add_argument("--new", required=True)
    ap.add_argument("--gate", action="store_true")
    args = ap.parse_args()
    await init_pool()
    try:
        async with acquire() as conn, conn.transaction(isolation="repeatable_read", readonly=True):
            matches = await conn.fetch(
                "SELECT id FROM collections WHERE slug = $1 AND status = 'active'", args.collection
            )
            if len(matches) != 1:
                raise ValueError(f"活跃集合 {args.collection} 不存在或不唯一")
            cid = matches[0]["id"]
            base, before = await load_run(conn, cid, args.base)
            new, after = await load_run(conn, cid, args.new)
        return compare(base, new, before, after, gate=args.gate)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        await close_pool()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
