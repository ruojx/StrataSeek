"""逐块核对已就绪 A 档文档的原文区间 [char_start, char_end)。"""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

from strataseek.infra.db import acquire, close_pool, init_pool

CORPUS_ROOT = Path("corpus")


async def load_rows():
    await init_pool()
    try:
        async with acquire() as conn:
            return await conn.fetch(
                """SELECT c.chunk_id, c.content, c.char_start, c.char_end,
                          d.source_uri, d.sha256
                   FROM chunks c
                   JOIN documents d ON d.id = c.document_id
                   WHERE d.status = 'ready' AND d.parser_tier = 'A'"""
            )
    finally:
        await close_pool()


def load_source(uri: str, expected_sha: str) -> str | None:
    """文件缺失或版本与入库时不同，就跳过这份原文。"""
    path = (CORPUS_ROOT / uri).resolve()
    if not path.is_relative_to(CORPUS_ROOT.resolve()) or not path.is_file():
        return None
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected_sha:
        return None
    # 与 MarkdownParser 的 read_text 一致，统一换行。用同一份字节做校验和解码。
    return data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")


def main() -> None:
    rows = asyncio.run(load_rows())
    if not rows:
        print("没有已就绪的 A 档文档块，未执行校验。")
        return

    # 同一来源可能有多个版本，每个版本都要核对自己的 SHA256。
    sources: dict[tuple[str, str], str | None] = {}
    ok, bad, stale = 0, [], set()
    for r in rows:
        uri = r["source_uri"]
        key = (uri, r["sha256"])
        if key not in sources:
            sources[key] = load_source(*key)
        raw = sources[key]
        if raw is None:
            stale.add(uri)
            continue

        start, end = r["char_start"], r["char_end"]
        if 0 <= start < end <= len(raw) and raw[start:end] == r["content"]:
            ok += 1
        else:
            bad.append(f"  {uri}  [{start}, {end})  {r['chunk_id'][:8]}")

    print(f"逐字相符              {ok}")
    print(f"对不上                {len(bad)}")
    print(f"文件缺失或版本不符    {len(stale)} 份")
    for line in bad[:10]:
        print(line)
    if stale:
        for uri in sorted(stale)[:10]:
            print(f"  {uri}")
        print("请检查原文路径和版本，必要时重新接入后再校验。")
    if not bad and not stale:
        print("\n✅ 引用区间全部对得上原文")


if __name__ == "__main__":
    main()
