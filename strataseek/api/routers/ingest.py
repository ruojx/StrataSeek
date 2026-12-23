"""文档上传与状态查询。"""

from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from redis.exceptions import RedisError

from strataseek.api.security import Caller, require_caller
from strataseek.infra.db import acquire
from strataseek.ingest.queue import enqueue_document

router = APIRouter(prefix="/v1/documents", tags=["ingest"])

CORPUS_ROOT = Path("corpus")
SUPPORTED = {".md", ".markdown", ".txt", ".docx"}


@router.post("")
async def upload(
    file: UploadFile, collection_slug: str, caller: Annotated[Caller, Depends(require_caller)]
):
    if collection_slug not in caller.collections:
        raise HTTPException(403, "无权访问该集合")
    # 只取文件名，挡住 ../../etc/passwd 这类路径
    name = Path((file.filename or "").replace("\\", "/")).name
    if collection_slug in {"", ".", ".."} or "/" in collection_slug or "\\" in collection_slug:
        raise HTTPException(400, "非法集合名")
    if not name or Path(name).suffix.lower() not in SUPPORTED:
        raise HTTPException(400, f"文件名非法，或格式不支持（支持 {', '.join(sorted(SUPPORTED))}）")

    data = await file.read()
    if not data:
        raise HTTPException(400, "文件为空")
    async with acquire() as conn, conn.transaction():
        coll_id = await conn.fetchval(
            """SELECT c.id FROM collections c JOIN tenants t ON t.id = c.tenant_id
               WHERE t.slug = 'demo' AND c.slug = $1 AND c.status = 'active'
                 AND c.default_acl_labels && $2::text[] FOR UPDATE OF c""",
            collection_slug,
            caller.labels,
        )
        if coll_id is None:
            raise HTTPException(404, f"集合不存在或未激活 {collection_slug}")

        # 存到 corpus/<集合>/ 下：source_uri 的规则和接入脚本一致，worker 才找得到文件
        folder = CORPUS_ROOT / collection_slug
        target = folder / name
        if folder.is_symlink() or target.is_symlink():
            raise HTTPException(400, "不接受符号链接")
        source_uri = f"{collection_slug}/{name}"

        # 版本号规则和接入脚本一致：ready 开新版，失败允许重传，处理中不重复覆盖
        latest = await conn.fetchrow(
            """SELECT version, status FROM documents
               WHERE collection_id = $1 AND source_uri = $2
               ORDER BY version DESC LIMIT 1""",
            coll_id,
            source_uri,
        )
        if latest is None:
            if target.exists():
                raise HTTPException(409, "存在未接入的同名文件，请改名")
            version = 1
        elif latest["status"] in {"retired", "uploaded", "parsing", "chunking", "embedding"}:
            raise HTTPException(409, "文档已撤回或仍在处理中")
        elif latest["status"] == "ready":
            version = latest["version"] + 1
        else:
            version = latest["version"]

        doc_id = await conn.fetchval(
            """INSERT INTO documents (collection_id, source_uri, sha256, version, status)
               VALUES ($1, $2, 'pending', $3, 'uploaded')
               ON CONFLICT (collection_id, source_uri, version)
               DO UPDATE SET status = 'uploaded', stage_error = NULL
               RETURNING id""",
            coll_id,
            source_uri,
            version,
        )

        folder.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    # 先提交文档行，再发消息，避免 worker 先读到尚未提交的 ID。
    try:
        await enqueue_document(doc_id, stage="parsing")
    except RedisError as exc:
        async with acquire() as conn:
            await conn.execute(
                """UPDATE documents SET status='failed', stage_error='入队失败'
                   WHERE id=$1 AND status='uploaded'""",
                doc_id,
            )
        raise HTTPException(503, "入队失败，请重传") from exc
    return {"document_id": str(doc_id), "status": "uploaded"}


@router.get("/{doc_id}")
async def status(doc_id: str, caller: Annotated[Caller, Depends(require_caller)]):
    try:
        uid = UUID(doc_id)
    except ValueError:
        raise HTTPException(404, "文档不存在")
    async with acquire() as conn:
        row = await conn.fetchrow(
            """SELECT d.status, d.stage_error, d.indexed_at FROM documents d
               JOIN collections c ON c.id=d.collection_id JOIN tenants t ON t.id=c.tenant_id
               WHERE d.id = $1 AND t.slug='demo' AND c.slug = ANY($2::text[])
                 AND (CASE WHEN cardinality(d.acl_labels)>0 THEN d.acl_labels
                           ELSE c.default_acl_labels END) && $3::text[]""",
            uid,
            caller.collections,
            caller.labels,
        )
    if row is None:
        raise HTTPException(404, "文档不存在")
    return dict(row)
