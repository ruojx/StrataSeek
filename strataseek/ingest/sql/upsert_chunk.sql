-- 复合主键只在集合内判重。ID 使用归一化文本，原文空白和标题仍可能变化。
-- 同步原文字段以保持区间准确；复用已有的分词和向量。
INSERT INTO chunks (
  chunk_id, document_id, collection_id, doc_version,
  level, parent_id, ord, heading_path,
  content, char_start, char_end,
  tokens, embedding,
  acl_labels, meta, updated_at
)
VALUES (
  $1, $2, $3, $4,
  $5, $6, $7, $8,
  $9, $10, $11,
  to_tsvector('simple', $12::text), $13::halfvec(1024),
  $14, $15, now()
)
ON CONFLICT (collection_id, chunk_id) DO UPDATE SET
  document_id = EXCLUDED.document_id,
  doc_version = EXCLUDED.doc_version,
  parent_id   = EXCLUDED.parent_id,
  ord         = EXCLUDED.ord,
  heading_path = EXCLUDED.heading_path,
  content      = EXCLUDED.content,
  char_start  = EXCLUDED.char_start,
  char_end    = EXCLUDED.char_end,
  acl_labels  = EXCLUDED.acl_labels,
  meta        = EXCLUDED.meta,
  updated_at  = now();
