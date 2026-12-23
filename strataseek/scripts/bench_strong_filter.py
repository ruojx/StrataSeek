"""4.5 在临时表上比较强权限过滤下的 HNSW 召回，运行时无需模型 API。"""

import asyncio
import math
import random
from uuid import uuid4

from strataseek.common.vectors import to_halfvec_literal
from strataseek.infra.db import acquire, close_pool, init_pool

N_TOTAL = 5000
DIM = 1024
BATCH = 500
TOP_K = 10
RARE_POSITIONS = [50, 120, 180, 250, 350, 450, 550, 650, 750, 850]  # 从 0 起算
EF_LIST = [40, 100, 150, 200, 300, 400, 500, 600, 700, 800, 900, 1000]
SIM_TOP = 0.95
SIM_SPAN = 0.90


def unit(vec):
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / norm for x in vec]


def make_vec(q, sim, rng):
    """把随机向量中沿 q 的分量去掉，再按指定的余弦相似度组合两个方向。"""
    u = [rng.gauss(0, 1) for _ in range(DIM)]
    dot = sum(a * b for a, b in zip(u, q))
    u = unit([a - dot * b for a, b in zip(u, q)])
    ortho = math.sqrt(max(0.0, 1 - sim * sim))
    return unit([sim * a + ortho * b for a, b in zip(q, u)])


async def setup(conn):
    """只模拟向量路需要的列。使用项目中相同的半精度、距离和建图参数。"""
    await conn.execute("""
        CREATE TEMP TABLE bench_strong_chunks (
            chunk_id text PRIMARY KEY, collection_id uuid NOT NULL, level smallint NOT NULL,
            acl_labels text[] NOT NULL, embedding halfvec(1024) NOT NULL
        ) ON COMMIT DROP;
        CREATE INDEX bench_strong_hnsw ON pg_temp.bench_strong_chunks
            USING hnsw (embedding halfvec_cosine_ops)
            WITH (m = 16, ef_construction = 64) WHERE level = 1;
    """)
    coll_id = uuid4()
    rng = random.Random(42)
    q = unit([rng.gauss(0, 1) for _ in range(DIM)])
    order = list(range(N_TOTAL))
    rng.shuffle(order)  # 避免按距离顺序建图
    rare_set = set(RARE_POSITIONS)
    sql = """INSERT INTO pg_temp.bench_strong_chunks
                 (chunk_id, collection_id, level, acl_labels, embedding)
             VALUES ($1, $2, 1, $3, $4::halfvec(1024))"""
    for start in range(0, N_TOTAL, BATCH):
        batch = []
        for pos in order[start : start + BATCH]:
            sim = SIM_TOP - SIM_SPAN * pos / (N_TOTAL - 1)
            vec = make_vec(q, sim, rng)
            labels = ["org:tiny-team"] if pos in rare_set else ["public"]
            batch.append((f"stress-{pos:06d}", coll_id, labels, to_halfvec_literal(vec)))
        await conn.executemany(sql, batch, timeout=120)
        print(f"  已写入 {start + len(batch)} / {N_TOTAL}")
    await conn.execute("ANALYZE pg_temp.bench_strong_chunks")
    return coll_id, to_halfvec_literal(q)


async def exact_rare_ranks(conn, coll_id, qvec):
    """全量算距离并排序，再看有权限的块排第几。+ 0 避免使用近似索引排序。"""
    rows = await conn.fetch(
        """WITH ranked AS (
               SELECT chunk_id, acl_labels,
                      row_number() OVER (
                          ORDER BY (embedding <=> $2::halfvec(1024)) + 0, chunk_id
                      ) AS rn
               FROM pg_temp.bench_strong_chunks WHERE collection_id = $1 AND level = 1
           )
           SELECT chunk_id, rn FROM ranked
           WHERE acl_labels && ARRAY['org:tiny-team']::text[]
           ORDER BY rn""",
        coll_id,
        qvec,
    )
    return {row["chunk_id"]: row["rn"] for row in rows}


PROBE_SQL = """
SELECT chunk_id FROM pg_temp.bench_strong_chunks
WHERE collection_id = $1 AND level = 1
  AND acl_labels && ARRAY['org:tiny-team']::text[]
ORDER BY embedding <=> $2::halfvec(1024)
LIMIT $3
"""


async def probe(conn, coll_id, qvec, scan_mode, ef_search):
    """只在本次实验事务中调整参数。核对计划，避免把全表排序当成 HNSW。"""
    await conn.execute("SELECT set_config('hnsw.iterative_scan', $1, true)", scan_mode)
    await conn.execute("SELECT set_config('hnsw.ef_search', $1, true)", str(ef_search))
    args = (coll_id, qvec, TOP_K)
    plan = await conn.fetch("EXPLAIN (COSTS OFF) " + PROBE_SQL, *args)
    if not any("Index Scan using bench_strong_hnsw" in row[0] for row in plan):
        raise RuntimeError("未走 HNSW，停止比较。请检查执行计划。")
    rows = await conn.fetch(PROBE_SQL, *args)
    return [row["chunk_id"] for row in rows]


async def benchmark(conn):
    print("正在临时表中构造数据...")
    coll_id, qvec = await setup(conn)
    ranks = await exact_rare_ranks(conn, coll_id, qvec)
    if len(ranks) != TOP_K:
        raise RuntimeError(f"期望 {TOP_K} 个稀有块，实际有 {len(ranks)} 个")
    print(f"稀有块 {len(ranks)}/{N_TOTAL}，全局精确名次 {list(ranks.values())}")
    # 只在压测里限制执行计划，真实业务让 PostgreSQL 自己选。
    await conn.execute("""
        SET LOCAL hnsw.max_scan_tuples = 20000;
        SET LOCAL enable_seqscan = off;
        SET LOCAL enable_bitmapscan = off;
        SET LOCAL enable_sort = off;
    """)
    print("iterative_scan   ef_search  索引   参考  实际  召回率")
    cases = [("off", ef) for ef in EF_LIST] + [("relaxed_order", 40), ("strict_order", 40)]
    for mode, ef in cases:
        hits = await probe(conn, coll_id, qvec, mode, ef)
        if len(set(hits)) != len(hits) or not set(hits).issubset(ranks):
            raise RuntimeError("返回了重复或不在授权集合内的块")
        # 参考值是假设能取到全局精确前 ef 名时的命中数，HNSW 不保证这一点。
        ref = sum(rank <= ef for rank in ranks.values()) if mode == "off" else TOP_K
        n = len(hits)
        bar = "█" * n + "·" * (TOP_K - n)
        print(f"{mode:<16} {ef:>8}   HNSW   {ref:>2}    {n:>2}   {n / TOP_K:>4.0%}  {bar}")


async def main():
    await init_pool()
    try:
        async with acquire() as conn:
            async with conn.transaction():
                await benchmark(conn)
            print("实验事务已结束，临时表和索引已自动释放。")
    finally:
        await close_pool()


if __name__ == "__main__":
    asyncio.run(main())
