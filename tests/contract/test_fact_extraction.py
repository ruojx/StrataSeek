"""事实抽取契约和离线抽取流程，全程使用本地样本。"""

from contextlib import asynccontextmanager
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from strataseek.facts import extract
from strataseek.facts.contract import check_item, norm_entity, normalize_value, status_of

PRICE = {"entity": "花园", "attribute": "ticket_price", "value": "10", "quote": "￥10"}


@pytest.mark.parametrize(
    ("kind", "raw", "expected"),
    [
        ("ticket_price", "￥１２０.００元", "120"),
        ("ticket_price", "免费", "0"),
        ("ticket_price", "10001", None),
        ("open_hours", "8:30 至 18:00", "08:30-18:00"),
        ("open_hours", "9:00—24:00", "09:00-24:00"),
        ("open_hours", "9:00—24:30", None),
        ("open_hours", "18:30-08:30", None),
    ],
)
def test_normalize(kind, raw, expected):
    assert normalize_value(kind, raw) == expected


def test_traditional_free_entry():
    assert extract.CANDIDATE.search("大三巴牌坊。💰 免費。")
    item, reason = check_item({**PRICE, "value": "免費", "quote": "免費"})
    assert reason is None and item["value"] == "0"


def test_check_item():
    assert norm_entity(" ＡＢＣ 博物馆") == "abc博物馆"
    assert check_item(PRICE) == ({**PRICE, "qualifier": "全年"}, None)
    for change in (
        {"attribute": []},
        {"qualifier": "周末"},
        {"quote": "一" * 30 + "0"},
        {"entity": ""},
        {"quote": "￥20"},
        {"quote": "未定"},
    ):
        assert check_item({**PRICE, **change})[0] is None


def test_status_ttl_boundary():
    today = date(2026, 12, 20)
    assert status_of(None, today, 90, today) == "unverified"
    assert status_of("10", None, 90, today) == "unverified"
    assert status_of("10", today - timedelta(days=90), 90, today) == "verified"
    assert status_of("10", today - timedelta(days=91), 90, today) == "expired"


def test_quotes_match_the_right_line_without_overlapping():
    text = "甲馆免费\n乙馆免费\n花园￥10，另有120元套票"
    free = {**PRICE, "quote": "免费", "value": "0"}
    stats = extract.Stats()
    items = [
        {**free, "entity": "乙馆"},
        {**free, "entity": "甲馆"},
        PRICE,
        PRICE,
        {**PRICE, "value": "20", "quote": "20元"},
        {**PRICE, "quote": "10 元"},
    ]
    rows = extract.to_mentions(items, text, stats)
    assert [m["span_start"] for m in rows] == [
        text.rindex("免费"),
        text.index("免费"),
        text.index("￥10"),
    ]
    assert all(text[m["span_start"] : m["span_end"]] == m["quote"] for m in rows)
    assert stats.dropped == {"原文里找不到": 3}


async def test_incomplete_response_is_retryable():
    choice = SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content='{"other": []}'))
    client = MagicMock()
    client.chat.completions.create = AsyncMock(return_value=SimpleNamespace(choices=[choice]))
    with pytest.raises(ValueError):
        await extract.call_model(client, "fake", [], "花园￥10")


async def test_dry_run_limit_and_failed_block(monkeypatch):
    conn = AsyncMock()
    conn.fetch.return_value = [
        {"chunk_id": str(i), "heading_path": ["景点"], "content": text}
        for i, text in enumerate(["历史简介", "花园￥10", "售票20元"])
    ]

    @asynccontextmanager
    async def acquire():
        yield conn

    settings = SimpleNamespace(fact_concurrency=1, fact_model="fake")
    monkeypatch.setattr(extract, "acquire", acquire)
    monkeypatch.setattr(extract, "make_client", lambda _: MagicMock())
    monkeypatch.setattr(
        extract, "call_model", AsyncMock(side_effect=[[PRICE], [PRICE], ValueError()])
    )
    save = AsyncMock()
    monkeypatch.setattr(extract, "save", save)
    cid = uuid4()
    trial = await extract.extract_collection(settings, cid, limit=1, dry_run=True)
    assert (trial.todo, trial.skipped, trial.called, trial.mentions) == (3, 1, 1, 1)
    conn.executemany.assert_not_called()
    save.assert_not_called()

    result = await extract.extract_collection(settings, cid)
    assert (result.called, result.failed, result.mentions) == (2, 1, 1)
    conn.executemany.assert_awaited_once_with(extract._RECORD_SQL, [(cid, "0", "prefilter", 0)])
    save.assert_awaited_once()
    assert save.await_args.args[:3] == (cid, "1", "fake")
