"""查询时的事实层：把上下文里的易变数值换成占位符，并附上数值及核验状态。"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date
from pathlib import Path
from uuid import UUID

from strataseek.context.models import FactRef
from strataseek.facts.contract import ATTRIBUTES, status_of

_SQL = (Path(__file__).parent / "sql" / "fetch_mentions.sql").read_text(encoding="utf-8")
_PLACEHOLDER = re.compile(r"〔F(\d+) ")


async def fetch_mentions(
    conn, collection_id: UUID, block_ids: list[str], caller_labels: list[str]
) -> list[dict]:
    """取一批父块里的提及，连同匹配到的官方值。"""
    ids = list(dict.fromkeys(b for b in block_ids if b))
    if not ids or not caller_labels:
        return []
    return [dict(r) for r in await conn.fetch(_SQL, collection_id, ids, caller_labels)]


class FactMasker:
    """一次查询用一个：mask() 替换数值，finalize() 给最终用到的事实编号。"""

    def __init__(self, rows: list[dict], ttl_days: int, today: date | None = None):
        self._ttl = ttl_days
        self._today = today or date.today()
        self._by_chunk: dict[str, list[dict]] = {}
        for r in rows:  # SQL 已按 span_start 排好序
            self._by_chunk.setdefault(r["chunk_id"], []).append(r)
        self._refs: dict[tuple, FactRef] = {}

    def mask(self, chunk_id: str, text: str, offset: int = 0) -> str:
        """text 是父块 chunk_id 的 content[offset : offset+len(text)]，把其中的提及换成占位符。"""
        # PostgreSQL text 不能含 NUL。暂时保护原文里形似占位符的字样，不计入事实。
        text = text.replace("〔F", "\0F")
        parts: list[str] = []
        pos = 0
        for r in self._by_chunk.get(chunk_id, []):
            start, end = r["span_start"] - offset, r["span_end"] - offset
            if start < pos or end <= start or end > len(text):  # 不在这段文字里，或者和前一个重叠
                continue
            ref = self._ref_for(r)
            parts += [text[pos:start], f"〔{ref.ref} {ref.label}〕"]
            pos = end
        return "".join(parts) + text[pos:]

    def finalize(self, contexts: list[str]) -> tuple[list[str], list[list[FactRef]]]:
        """按占位符在最终上下文里第一次出现的顺序重新编号，只留下真正用到的事实。

        预算可能挤掉了一些邻块，里面的占位符不在了，对应的事实也不该交给上游。
        """
        by_old = {ref.ref: (key, ref) for (key, _), ref in self._refs.items()}
        final: dict[tuple, FactRef] = {}
        out_contexts: list[str] = []
        out_facts: list[list[FactRef]] = []

        def swap(m: re.Match) -> str:
            old = f"F{m.group(1)}"
            if old not in by_old:
                return m.group(0)
            key, original = by_old[old]
            if key not in final:
                final[key] = replace(original, ref=f"F{len(final) + 1}", written_values=[])
            ref = final[key]
            value = original.written_values[0]
            if value not in ref.written_values:
                ref.written_values.append(value)
            used[ref.ref] = ref
            return f"〔{ref.ref} "

        for ctx in contexts:
            used: dict[str, FactRef] = {}
            out_contexts.append(_PLACEHOLDER.sub(swap, ctx).replace("\0F", "〔F"))
            out_facts.append(list(used.values()))
        return out_contexts, out_facts

    def _ref_for(self, r: dict) -> FactRef:
        official = r["official_value"] is not None
        # 有官方值：同一实体、属性、季节算一个事实；没有：正文写的值不同就是不同的事实
        key = (
            (r["official_name"], r["attribute"], r["qualifier"])
            if official
            else (r["entity_name"], r["attribute"], r["qualifier"], r["written_value"])
        )
        # 预算选定后再合并正文值，避免把被舍弃邻块的旧价格带入结果。
        key = (key, r["written_value"])
        ref = self._refs.get(key)
        if ref is None:
            ref = FactRef(
                ref=f"F{len(self._refs) + 1}",
                entity=r["official_name"] if official else r["entity_name"],
                attribute=r["attribute"],
                label=ATTRIBUTES[r["attribute"]],
                qualifier=r["qualifier"],
                value=r["official_value"] if official else r["written_value"],
                status=status_of(r["official_value"], r["verified_at"], self._ttl, self._today),
                verified_at=r["verified_at"] if official else None,
                source_url=r["source_url"] if official else None,
                written_values=[r["written_value"]],
            )
            self._refs[key] = ref
        return ref


def verified_date(facts: list[FactRef]) -> date | None:
    """来源卡片上的核实日期：取最旧的那个；有未核实的数值就不显示。"""
    if not facts or any(f.verified_at is None for f in facts):
        return None
    return min(f.verified_at for f in facts)
