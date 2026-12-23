-- 同一份文档的块在蓝绿集合或不同租户的同名集合中可能共用 chunk_id。
-- 联合主键允许跨集合复用同一标识，同时阻止集合内部的重复写入。
ALTER TABLE chunks DROP CONSTRAINT chunks_pkey;
ALTER TABLE chunks ADD CONSTRAINT chunks_pkey PRIMARY KEY (collection_id, chunk_id);
