"""7.4 裁判输入、异常结果和统计边界。所有调用均为本地模拟。"""

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from strataseek.eval import judge, runner
from strataseek.infra.settings import get_settings


@pytest.mark.parametrize("verdict", judge.VERDICTS)
async def test_json_contract_and_combined_limit(verdict):
    reason = "测" * 72
    reply = json.dumps({"verdict": verdict, "reason": reason})
    create = AsyncMock(return_value=NS(choices=[NS(message=NS(content=reply))]))
    client = NS(chat=NS(completions=NS(create=create)))
    contexts = ["旺季票价〔F1 门票价格〕", "文" * 4000, "已经截掉"]
    result = await judge.judge_one(client, "model", "门票？", contexts)
    assert result == (verdict, reason[:60])
    opts = create.await_args.kwargs
    assert opts["response_format"] == {"type": "json_object"}
    assert opts["temperature"] == 0 and not opts["extra_body"]["enable_thinking"]
    assert "已经给出" in opts["messages"][0]["content"]
    expected = "\n---\n".join(contexts)[:4000]
    assert opts["messages"][1]["content"] == "问题：门票？\n\n证据：\n" + expected


@pytest.mark.parametrize(
    "body", [None, "not-json", "[]", '{"judge":"supported"}', '{"verdict":"other"}']
)
async def test_bad_reply_is_unjudged(body):
    choices = [NS(message=NS(content=body))] if body else []
    create = AsyncMock(return_value=NS(choices=choices))
    client = NS(chat=NS(completions=NS(create=create)))
    assert await judge.judge_one(client, "model", "问题", []) == (None, "裁判输出不合规")


async def test_runner_uses_three_contexts_and_skips_empty_and_negative(monkeypatch):
    doc = uuid4()
    rows = [
        {
            "query": q,
            "kind": kind,
            "qid": str(n),
            "gold_chunks": ["p"] if kind == "answerable" else [],
        }
        for n, (q, kind) in enumerate(
            [("有证据", "answerable"), ("空结果", "answerable"), ("题库外", "unanswerable")]
        )
    ]
    conn = NS(
        fetchrow=AsyncMock(
            return_value={"slug": "guide", "abstain_config": {}, "facts_enabled": True}
        ),
        fetch=AsyncMock(
            side_effect=[
                rows,
                [{"chunk_id": "p", "document_id": doc, "char_start": 10, "char_end": 50}],
            ]
        ),
    )

    @asynccontextmanager
    async def pool():
        yield conn

    client = NS(
        chat=NS(
            completions=NS(
                create=AsyncMock(
                    return_value=NS(
                        choices=[
                            NS(message=NS(content='{"verdict":"supported","reason":"有依据"}'))
                        ]
                    )
                )
            )
        ),
        close=AsyncMock(),
    )
    ev = [
        NS(
            context="片段" + str(i),
            facts=[],
            chunk_id=str(i),
            context_level="chunk",
            citation=NS(
                source_uri="guide.md", document_id=doc, char_start=12, char_end=16, heading_path=[]
            ),
        )
        for i in range(4)
    ]
    signal = NS(should_abstain=True, top_dense_score=0.3)
    search = AsyncMock(
        side_effect=[NS(evidences=blocks, abstain=signal) for blocks in [ev, [], ev]]
    )
    monkeypatch.setattr(runner, "acquire", pool)
    monkeypatch.setattr(runner, "make_client", Mock(return_value=client))
    monkeypatch.setattr(runner, "search_evidence", search)
    monkeypatch.setattr(runner, "_save", AsyncMock())
    _, metrics, items = await runner.run_eval(
        get_settings(),
        "guide",
        uuid4(),
        "test",
        top_k=5,
        use_rerank=True,
        use_facts=True,
        use_judge=True,
    )
    assert metrics["judged"] == 1 and metrics["supported"] == 1
    assert items[1].judge is None and items[2].judge is None
    assert "judge_context" not in items[2].evidence[0]
    sent = client.chat.completions.create
    sent.assert_awaited_once()
    payload = items[0].evidence[0]["judge_context"]
    assert payload == "片段0\n---\n片段1\n---\n片段2"
    assert sent.await_args.kwargs["messages"][1]["content"] == "问题：有证据\n\n证据：\n" + payload
    client.close.assert_awaited_once()
