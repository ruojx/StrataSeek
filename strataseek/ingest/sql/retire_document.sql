-- 指定集合 $1 与文档 $2，在一个 SQL 语句内撤回，保留文档审计记录。
WITH retired AS (
    UPDATE documents SET status = 'retired'
    WHERE collection_id = $1 AND id = $2 AND status = 'ready'
    RETURNING collection_id, id
)
DELETE FROM chunks AS c USING retired AS d
WHERE c.collection_id = d.collection_id AND c.document_id = d.id
RETURNING c.chunk_id;
