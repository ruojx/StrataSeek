"""接入 worker。从 Redis Stream 读消息，跑 3.4 的接入管道。

运行：uv run python -m strataseek.ingest.worker
"""

from __future__ import annotations

import asyncio
import os
import socket
import time
import uuid

from strataseek.infra.db import acquire, close_pool, init_pool
from strataseek.infra.logging import get_logger
from strataseek.infra.settings import get_settings
from strataseek.ingest.queue import (
    DEAD_KEY,
    GROUP_NAME,
    STREAM_KEY,
    close_redis,
    ensure_group,
    get_redis,
)

logger = get_logger()

# 名字要在整个集群里唯一：主机名 + 进程号 + 一段随机
CONSUMER_NAME = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"

CLAIM_INTERVAL = 60  # 每 60 秒扫一次 PEL
CLAIM_MIN_IDLE_MS = 5 * 60 * 1000  # 空闲 5 分钟以上的才认领
MAX_DELIVERIES = 3


async def run_worker() -> None:
    await init_pool()
    try:
        await ensure_group()
        r = get_redis()
        logger.info(f"worker {CONSUMER_NAME} 启动，监听 {STREAM_KEY}")
        last_claim = time.monotonic()
        while True:
            if time.monotonic() - last_claim > CLAIM_INTERVAL:
                await _claim_stale(r)
                last_claim = time.monotonic()

            resp = await r.xreadgroup(
                GROUP_NAME,
                CONSUMER_NAME,
                {STREAM_KEY: ">"},  # ">" 表示只要还没分给任何人的新消息
                count=1,
                block=5000,  # 最多阻塞 5 秒
            )
            if not resp:
                continue

            for _stream, messages in resp:
                for msg_id, fields in messages:
                    await _handle(r, msg_id, fields)
    finally:
        await close_pool()
        await close_redis()


async def _handle(r, msg_id: str, fields: dict) -> None:
    doc_id = fields.get("document_id")
    stage = fields.get("stage", "parsing")
    logger.info(f"[{msg_id}] 文档 {doc_id} 阶段 {stage}")
    try:
        await _do_work(doc_id, stage)
    except Exception as exc:  # noqa: BLE001 -- 隔离单条任务异常，留给 PEL 重试
        # 不确认，留给超时认领。避免把外部服务的敏感报错直接返回给用户。
        reason = f"{type(exc).__name__}: 文档接入失败"
        logger.error(f"[{msg_id}] {reason}")
        await _mark_failed(doc_id, reason)
        return
    # 业务成功后才确认；ACK 网络异常不应把已完成的文档改成失败。
    await r.xack(STREAM_KEY, GROUP_NAME, msg_id)
    logger.info(f"[{msg_id}] 完成")


async def _do_work(doc_id: str, stage: str) -> None:
    """按 document_id 找到文件，跑一遍 3.4 的接入管道。

    本章把整条管道放在一个阶段里做完（见 3.5.5）。
    worker 是一个入口程序，和 scripts 同一层，所以这里直接复用接入脚本的 ingest_file。
    放在函数里 import，是为了不让 strataseek.ingest 包在被导入时就依赖 scripts。
    """
    from strataseek.scripts.ingest_corpus import CORPUS_ROOT, ingest_file, load_manifest

    if stage != "parsing":
        raise ValueError("本章仅支持 parsing 一次跑完整条管道")
    uid = uuid.UUID(doc_id or "")
    async with acquire() as conn:
        row = await conn.fetchrow(
            """SELECT d.source_uri, d.collection_id, c.slug,
                      c.default_acl_labels, c.chunk_policy, c.embed_model, d.status,
                      c.status AS collection_status,
                      EXISTS (SELECT 1 FROM documents newer
                              WHERE newer.collection_id = d.collection_id
                                AND newer.source_uri = d.source_uri
                                AND newer.version > d.version) AS outdated
               FROM documents d JOIN collections c ON c.id = d.collection_id
               WHERE d.id = $1""",
            uid,
        )
    if row is None:
        raise ValueError(f"文档不存在 {doc_id}")

    if row["outdated"] or row["status"] in ("retired", "superseded"):
        return
    if row["collection_status"] != "active":
        raise ValueError("目标集合未激活")
    settings = get_settings()
    model = settings.model_embed if settings.embed_backend == "api" else "fake:sha256"
    if row["embed_model"] != model:
        raise ValueError("向量模型与目标集合不一致")
    path = CORPUS_ROOT / row["source_uri"]
    if not path.resolve().is_relative_to(CORPUS_ROOT.resolve()) or not path.is_file():
        raise FileNotFoundError(str(path))

    await ingest_file(
        path,
        row["collection_id"],
        row["slug"],
        list(row["default_acl_labels"]),
        load_manifest(),
        row["chunk_policy"] or None,
    )


async def _mark_failed(doc_id: str | None, err: str) -> None:
    try:
        uid = uuid.UUID(doc_id or "")
    except ValueError:
        return
    async with acquire() as conn:
        await conn.execute(
            """UPDATE documents SET status = 'failed', stage_error = $1
               WHERE id = $2 AND status NOT IN ('ready', 'superseded', 'retired')""",
            err,
            uid,
        )


async def _claim_stale(r) -> None:
    """扫 PEL：长时间没销账的消息认领过来重做，超过上限的转死信。"""
    pending = await r.xpending_range(
        STREAM_KEY,
        GROUP_NAME,
        min="-",
        max="+",
        count=10,
        idle=CLAIM_MIN_IDLE_MS,  # 注意参数名是 idle，不是 idletime
    )
    for p in pending:
        msg_id = p["message_id"]
        delivered = p["times_delivered"]

        if delivered >= MAX_DELIVERIES:
            # 仅获认领权的 worker 能转死信，JUSTID 不增加投递次数。
            owned = await r.xclaim(
                STREAM_KEY, GROUP_NAME, CONSUMER_NAME, CLAIM_MIN_IDLE_MS, [msg_id], justid=True
            )
            if not owned:
                continue
            logger.error(f"[{msg_id}] 投递 {delivered} 次仍失败，转死信")
            fields = await r.xrange(STREAM_KEY, min=msg_id, max=msg_id)
            doc_id = fields[0][1].get("document_id") if fields else None
            await _mark_failed(doc_id, f"投递 {delivered} 次仍失败，达到重试上限")
            async with r.pipeline(transaction=True) as pipe:
                pipe.xadd(
                    DEAD_KEY,
                    {
                        "origin_id": msg_id,
                        "document_id": doc_id or "",
                        "times_delivered": str(delivered),
                    },
                )
                pipe.xack(STREAM_KEY, GROUP_NAME, msg_id)
                await pipe.execute()
            continue

        claimed = await r.xclaim(
            STREAM_KEY,
            GROUP_NAME,
            CONSUMER_NAME,
            min_idle_time=CLAIM_MIN_IDLE_MS,
            message_ids=[msg_id],
        )
        if claimed:
            logger.warning(f"[{msg_id}] 认领超时消息，这是第 {delivered + 1} 次投递")
            for cid, fields in claimed:
                await _handle(r, cid, fields)


if __name__ == "__main__":
    try:
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        logger.info("Worker 已停止")
