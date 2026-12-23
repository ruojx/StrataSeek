"""挑一份已经在库里的文档，扔进队列。"""

import asyncio
from pathlib import Path

from strataseek.infra.db import acquire, close_pool, init_pool
from strataseek.ingest.queue import close_redis, enqueue_document, ensure_group


async def main() -> None:
    await init_pool()
    try:
        await ensure_group()
        async with acquire() as conn:
            rows = await conn.fetch(
                """SELECT d.id, d.source_uri FROM documents d
                   JOIN collections c ON d.collection_id = c.id
                   JOIN tenants t ON c.tenant_id = t.id
                   WHERE d.status = 'ready' AND c.status = 'active' AND t.slug = 'demo'
                   ORDER BY d.source_uri = 'travel-guide/丽江.md' DESC, d.source_uri"""
            )
        doc_id = next((r["id"] for r in rows if (Path("corpus") / r["source_uri"]).is_file()), None)
        if doc_id is None:
            print("库里没有对应本地文件的 ready 文档，先跑 ingest_corpus")
            return
        msg_id = await enqueue_document(doc_id)
        print(f"入队 {msg_id}，文档 {doc_id}")
    finally:
        await close_pool()
        await close_redis()


if __name__ == "__main__":
    asyncio.run(main())
