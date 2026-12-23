-- 仅为虚构样例固定一处事实和一条核实记录。真实业务由抽取与导入脚本完成。
DO $$
DECLARE
  cid uuid;
  parent text;
  pos int;
BEGIN
  SELECT c.id, b.chunk_id, strpos(b.content, '80 元')-1 INTO STRICT cid, parent, pos
  FROM collections c JOIN tenants t ON t.id=c.tenant_id
  JOIN documents d ON d.collection_id=c.id
  JOIN chunks b ON b.document_id=d.id AND b.collection_id=c.id
  WHERE t.slug='demo' AND c.slug='travel-guide' AND c.status='active'
    AND c.embed_model='fake:sha256' AND d.status='ready'
    AND d.source_uri='travel-guide/observatory.md' AND b.level=0
    AND b.content LIKE '%星港观测站成人门票为 80 元%';

  INSERT INTO fact_mentions(collection_id, chunk_id, span_start, span_end,
        entity_name, entity_norm, attribute, qualifier, value, quote)
  VALUES (cid,parent,pos,pos+4,'星港观测站','星港观测站','ticket_price','全年','80','80 元')
  ON CONFLICT DO NOTHING;

  INSERT INTO facts(collection_id,entity_name,match_keys,attribute,qualifier,value,verified_at)
  VALUES (cid,'星港观测站',ARRAY['星港观测站'],'ticket_price','全年','60',CURRENT_DATE)
  ON CONFLICT DO NOTHING;

  -- 哈希向量没有语义相似度，演示集合不使用余弦阈值。
  UPDATE collections SET facts_enabled=true, abstain_config='{"enabled":false}' WHERE id=cid;
END $$;
