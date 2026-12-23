-- 1. 每个调用方最近一天的请求量、错误率和 P95（仅有耗时的记录参与分位数）
SELECT caller_id,
       count(*) AS requests,
       round(avg((status >= 400)::int) * 100, 1) AS error_pct,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY (timings->>'total_ms')::float) AS p95_ms
FROM query_logs
WHERE created_at > now() - interval '24 hours'
GROUP BY caller_id;

-- 2. 按日统计成功请求中的建议拒答比例
SELECT date_trunc('day', created_at)::date AS day,
       count(*) AS requests,
       round(avg(abstain::int) * 100, 1) AS abstain_pct
FROM query_logs
WHERE status = 200
GROUP BY 1
ORDER BY 1 DESC
LIMIT 14;

-- 3. 最慢的成功请求，展开耗时定位瓶颈
SELECT request_id, query, (timings->>'total_ms')::float AS total_ms, timings
FROM query_logs
WHERE status = 200
ORDER BY total_ms DESC NULLS LAST
LIMIT 10;

-- 4. 最近一周高频拒答问题
SELECT query, count(*) AS times
FROM query_logs
WHERE status = 200 AND abstain AND created_at > now() - interval '7 days'
GROUP BY query
ORDER BY times DESC
LIMIT 20;

-- 5. 按集合挑出未进入评测表的候选，等待人工脱敏和标注
SELECT l.collection, l.query, count(*) AS times
FROM query_logs l
JOIN collections c ON c.slug=l.collection AND c.status='active'
WHERE l.status=200 AND l.abstain AND l.created_at > now()-interval '7 days'
  AND NOT EXISTS (SELECT 1 FROM eval_queries e
                  WHERE e.collection_id=c.id AND e.query=l.query)
GROUP BY l.collection,l.query ORDER BY times DESC, l.collection,l.query LIMIT 20;

-- 6. 只统计到期行，不清理
SELECT count(*) AS older_than_30_days FROM query_logs
WHERE created_at < now()-interval '30 days';
