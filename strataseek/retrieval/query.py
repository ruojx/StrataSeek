"""查询侧的文本处理。写入侧在 strataseek/ingest/indexer.py，两边共用 normalize。"""

from __future__ import annotations

import jieba

from strataseek.common.text import normalize

# simple 不会过滤这些中文常用词。OR 查询中保留它们会召回大量无关子块。
_STOP = {
    "的", "了", "吗", "呢", "啊", "吧", "是", "在", "和", "与", "或",
    "有", "我", "你", "他", "它", "这", "那", "什么", "多少", "怎么",
    "怎样", "如何", "可以", "能不能", "需要", "一个", "一下", "请问",
    "大概", "左右", "以及", "还有", "然后", "就是",
}

# 沿用课件的空查询标记。调用方可在没有有效词时直接跳过全文检索。
_NO_MATCH = "'__strataseek_no_match__'"


def tokenize_for_index(text: str) -> str:
    """写入侧用。空格分隔的词串，交给 to_tsvector。"""
    return " ".join(jieba.cut(normalize(text)))


def build_tsquery(query: str) -> str:
    """过滤停用词、标点并去重，生成传给 to_tsquery('simple', $1) 的 OR 表达式。

    例如，兵马俑的门票多少钱 → '兵马俑' | '门票' | '钱'。
    """
    terms: list[str] = []
    for raw in jieba.cut(normalize(query)):
        t = raw.strip()
        if not t or t in _STOP:
            continue
        if not any(ch.isalnum() for ch in t):
            continue
        terms.append("'" + t.replace("'", "''") + "'")

    # dict.fromkeys 去重并保留首次出现的顺序。
    uniq = list(dict.fromkeys(terms))
    return " | ".join(uniq) if uniq else _NO_MATCH
