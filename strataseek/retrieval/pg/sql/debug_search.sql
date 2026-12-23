-- 与 hybrid_search.sql 共用同样的参数与候选排序。两路各保留 $6/$7 个候选，
-- 仅融合列截取 $11 条，便于追溯落选候选。按集合和块 ID 一起关联原文。
WITH dense AS (
  -- 让优化器可以选择 HNSW 取前 dense_k 名，再给这几十行编号。
  -- 编号放在外层，是为了让内层那个 ORDER BY ... LIMIT 能被索引直接满足。
  -- relaxed_order 可能略微乱序，外层用 dist + 0 对候选重新排序。
  SELECT chunk_id,
         row_number() OVER (ORDER BY dist + 0, chunk_id) AS rk,
         dist
  FROM (
    SELECT chunk_id,
           embedding <=> $4::halfvec(1024) AS dist
    FROM chunks
    WHERE collection_id = $1
      AND level         = 1
      AND acl_labels   && $2::text[]
      AND meta          @> $3::jsonb
    ORDER BY embedding <=> $4::halfvec(1024)
    LIMIT $6
  ) d
),
sparse AS (
  SELECT chunk_id,
         row_number() OVER (ORDER BY ts_score DESC, chunk_id) AS rk,
         ts_score
  FROM (
    SELECT chunk_id,
           ts_rank_cd(tokens, to_tsquery('simple', $5)) AS ts_score
    FROM chunks
    WHERE collection_id = $1
      AND level         = 1
      AND acl_labels   && $2::text[]
      AND meta          @> $3::jsonb
      AND tokens        @@ to_tsquery('simple', $5)
    ORDER BY ts_score DESC, chunk_id
    LIMIT $7
  ) s
),
merged AS (
  -- FULL OUTER JOIN 保证两路的并集都进入打分。
  -- USING 的连接列在 FULL JOIN 下自动取两边的非空值，不用再写 COALESCE。
  SELECT chunk_id,
         COALESCE($8::float8 / ($10::int + d.rk), 0)
       + COALESCE($9::float8 / ($10::int + s.rk), 0) AS score,
         d.rk       AS dense_rank,
         s.rk       AS sparse_rank,
         d.dist     AS dense_dist,
         s.ts_score AS sparse_score
  FROM dense d
  FULL OUTER JOIN sparse s USING (chunk_id)
),
dense_rows AS (
  SELECT d.rk, round((1 - d.dist)::numeric, 4) AS score,
         c.chunk_id, c.heading_path, left(c.content, 70) AS preview
  FROM dense d
  JOIN chunks c ON c.collection_id = $1 AND c.chunk_id = d.chunk_id
),
sparse_rows AS (
  SELECT s.rk, round(s.ts_score::numeric, 4) AS score,
         c.chunk_id, c.heading_path, left(c.content, 70) AS preview
  FROM sparse s
  JOIN chunks c ON c.collection_id = $1 AND c.chunk_id = s.chunk_id
),
merged_rows AS (
  SELECT row_number() OVER (ORDER BY m.score DESC, m.chunk_id) AS rk,
         round(m.score::numeric, 5) AS score,
         m.dense_rank, m.sparse_rank,
         c.chunk_id, c.heading_path, left(c.content, 70) AS preview
  FROM merged m
  JOIN chunks c ON c.collection_id = $1 AND c.chunk_id = m.chunk_id
  ORDER BY m.score DESC, m.chunk_id
  LIMIT $11
)
SELECT
  (SELECT jsonb_agg(to_jsonb(x) ORDER BY x.rk) FROM dense_rows  x) AS dense,
  (SELECT jsonb_agg(to_jsonb(x) ORDER BY x.rk) FROM sparse_rows x) AS sparse,
  (SELECT jsonb_agg(to_jsonb(x) ORDER BY x.rk) FROM merged_rows x) AS merged;
