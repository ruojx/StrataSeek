"""按集合导入 CSV 标注集。--check 只校验，文件名对应活跃集合短名。"""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from strataseek.eval.dataset import load_csv
from strataseek.infra.db import acquire, close_pool, init_pool

_UPSERT = """
INSERT INTO eval_queries (collection_id, qid, query, kind, gold_chunks, note)
VALUES ($1, $2, $3, $4, $5, $6)
ON CONFLICT (collection_id, qid) DO UPDATE SET
    query = EXCLUDED.query, kind = EXCLUDED.kind,
    gold_chunks = EXCLUDED.gold_chunks, note = EXCLUDED.note
WHERE (eval_queries.query, eval_queries.kind, eval_queries.gold_chunks, eval_queries.note)
   IS DISTINCT FROM (EXCLUDED.query, EXCLUDED.kind, EXCLUDED.gold_chunks, EXCLUDED.note)
"""


async def import_rows(conn, slug: str, rows: list[dict], *, check: bool = False) -> int:
    """校验全部金块，按 qid 同步当前集合的题库，保留历史运行及逐题结果。"""
    if not rows:
        raise ValueError("标注集不能为空")
    async with conn.transaction():
        matches = await conn.fetch(
            "SELECT id FROM collections WHERE slug = $1 AND status = 'active' FOR UPDATE", slug
        )
        if len(matches) != 1:
            raise ValueError(f"活跃集合 {slug} 不存在或不唯一，请检查文件名和集合短名")
        cid = matches[0]["id"]
        gold = sorted({g for r in rows for g in r["gold_chunks"]})
        found = await conn.fetch(
            """SELECT c.chunk_id FROM chunks c
               JOIN documents d ON d.id=c.document_id AND d.collection_id=c.collection_id
               WHERE c.collection_id=$1 AND c.chunk_id=ANY($2::text[])
                 AND c.level=0 AND d.status='ready'
               FOR SHARE OF c, d""",
            cid,
            gold,
        )
        alive = {r["chunk_id"] for r in found}
        missing = [(r["query"], g) for r in rows for g in r["gold_chunks"] if g not in alive]
        if missing:
            details = "\n".join(f"{g[:12]}…  {q}" for q, g in missing[:10])
            raise ValueError(
                f"{len(missing)} 个金块不属于本集合的就绪父块，请核对原文和 ID\n{details}"
            )
        if check:
            return len(gold)

        # 首次导入只新增。重复导入同一份 CSV 不改动记录，换题时只移除本集合已撤下的题。
        existing = await conn.fetch("SELECT qid FROM eval_queries WHERE collection_id=$1", cid)
        obsolete = {rec["qid"] for rec in existing} - {r["qid"] for r in rows}
        await conn.executemany(
            _UPSERT,
            [(cid, r["qid"], r["query"], r["kind"], r["gold_chunks"], r["note"]) for r in rows],
        )
        if obsolete:
            await conn.execute(
                "DELETE FROM eval_queries WHERE collection_id=$1 AND qid=ANY($2::text[])",
                cid,
                sorted(obsolete),
            )
        return len(gold)


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--file", type=Path, default=Path("eval/travel-guide.csv"))
    ap.add_argument("--check", action="store_true", help="只验证 CSV 和金块，不写入")
    args = ap.parse_args()
    path = args.file
    rows, errors = load_csv(path)
    if errors:
        raise SystemExit(f"{path} 有 {len(errors)} 处错误，未导入\n" + "\n".join(errors))
    await init_pool()
    try:
        async with acquire() as conn:
            count = await import_rows(conn, path.stem, rows, check=args.check)
    except ValueError as exc:
        raise SystemExit(f"未导入：{exc}") from exc
    finally:
        await close_pool()

    yes = sum(r["kind"] == "answerable" for r in rows)
    no = len(rows) - yes
    action = "校验通过，未写入" if args.check else "已导入"
    print(f"{action} {len(rows)} 条：有答案 {yes}，无答案 {no}，金块 {count} 个")
    if yes < 20 or no < 5:
        print("建议至少 20 条有答案、5 条无答案，指标才有参考价值")


if __name__ == "__main__":
    asyncio.run(main())
