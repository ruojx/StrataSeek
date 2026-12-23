"""3.4.7 四轮演练：仅在当前连接的临时表写入，不改语料，不用向量 API。"""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

from strataseek.infra import db
from strataseek.infra.embed import FakeEmbedder
from strataseek.infra.settings import get_settings
from strataseek.ingest import indexer
from strataseek.scripts import ingest_corpus as job

SAMPLE = job.CORPUS_ROOT / "corp-policy/travel.md"


async def replay(conn) -> None:
    # 复制表结构和索引，不复制正式数据。临时表在同一连接上遮住同名正式表。
    for name in ("tenants", "collections", "documents", "chunks"):
        await conn.execute(f"CREATE TEMP TABLE {name} (LIKE public.{name} INCLUDING ALL)")
        if not await conn.fetchval(f"SELECT '{name}'::regclass = 'pg_temp.{name}'::regclass"):
            raise RuntimeError("未能隔离临时表，停止演练")

    @asynccontextmanager
    async def borrow():
        yield conn

    original = SAMPLE.read_text(encoding="utf-8")
    changed = original.replace("450 元", "500 元", 1)
    before, transport, rest = changed.partition("## 交通报销")
    _, meals, tail = rest.partition("## 餐补标准")
    if not transport or not meals or changed == original:
        raise ValueError("样例结构和 3.4 不同，请核对标题与住宿金额")
    shortened = before + meals + tail
    read_text, read_bytes = Path.read_text, Path.read_bytes
    fake = FakeEmbedder(get_settings())

    async def run(label, text):
        # 仅替换样例文件的读取结果，让哈希与解析器看到同一份内存副本。
        def read_sample(p, *args, **kwargs):
            return text if p == SAMPLE else read_text(p, *args, **kwargs)

        def sample_bytes(p):
            return text.encode("utf-8") if p == SAMPLE else read_bytes(p)

        print(f"\n{label}")
        with patch.object(Path, "read_text", read_sample), patch.object(Path, "read_bytes", sample_bytes):
            await job.main()

    # 给正式导入入口借同一条连接，避免池里其他连接读写正式表。
    with (
        patch.object(job, "init_pool", AsyncMock()),
        patch.object(job, "close_pool", AsyncMock()),
        patch.object(job, "acquire", borrow),
        patch.object(indexer, "acquire", borrow),
        patch.object(indexer, "get_embedder", return_value=fake),
    ):
        await run("1. 首次导入", original)
        await run("2. 原样重跑", original)
        await run("3. 住宿金额 450 改为 500", changed)
        await run("4. 移除交通报销小节", shortened)

    uri = SAMPLE.relative_to(job.CORPUS_ROOT).as_posix()
    count = await conn.fetchval(
        """SELECT count(*) FROM chunks c JOIN documents d ON d.id = c.document_id
           WHERE d.source_uri = $1 AND c.content LIKE '%公务舱%'""", uri)
    print("差旅制度中含公务舱的块数", count)
    rows = await conn.fetch(
        """SELECT version, status, left(sha256, 8) AS sha FROM documents
           WHERE source_uri = $1 ORDER BY version""", uri)
    for row in rows:
        print(row["version"], row["status"], row["sha"])
    if count or [r["status"] for r in rows] != ["superseded", "superseded", "ready"]:
        raise RuntimeError("文档版本或旧块清理结果不符合预期")


async def main() -> None:
    with patch.object(get_settings(), "embed_backend", "fake"):
        await db.init_pool()
        try:
            async with db.acquire() as conn:
                transaction = conn.transaction()
                await transaction.start()
                try:
                    await replay(conn)
                finally:
                    await transaction.rollback()
                    print("演练已回滚。")
        finally:
            await db.close_pool()


if __name__ == "__main__":
    asyncio.run(main())
