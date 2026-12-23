"""官方值导入规则和核验统计。使用内存 CSV，不触碰实际集合。"""

from datetime import date, timedelta
from io import StringIO
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from strataseek.facts.official import COLUMNS, coverage, load_csv, replace_facts

HEADER = ",".join(COLUMNS)
ROW = "甲馆,Ａ 馆|甲馆,ticket_price,,￥120.00,2026-09-01,"


def read_text_csv(data):
    path = MagicMock()
    path.open.return_value = StringIO(data)
    return load_csv(path)


def test_csv_normalizes_aliases_and_values():
    rows, errors = read_text_csv(f"{HEADER}\n{ROW}\n")
    assert not errors
    assert rows == [
        {
            "entity": "甲馆",
            "match_keys": ["a馆", "甲馆"],
            "attribute": "ticket_price",
            "qualifier": "全年",
            "value": "120",
            "verified_at": date(2026, 9, 1),
            "source_url": None,
        }
    ]


@pytest.mark.parametrize(
    "data",
    [
        "entity,attribute\n甲馆,ticket_price",
        HEADER,
        f"{HEADER}\n{ROW}\n{ROW}",
        f"{HEADER}\n{ROW}\n乙馆,a馆,ticket_price,旺季,70,2026-09-01,",
        f"{HEADER}\n{ROW},多余字段",
        f"{HEADER}\n{ROW.replace('09-01', '02-30')}",
        f"{HEADER}\n{ROW.replace('ticket_price', 'other')}",
        f"{HEADER}\n{ROW.replace('￥120.00', '不确定')}",
    ],
)
def test_invalid_csv_reports_errors(data):
    _, errors = read_text_csv(data)
    assert errors


async def test_empty_rows_cannot_clear_collection():
    conn = MagicMock()
    with pytest.raises(ValueError):
        await replace_facts(conn, uuid4(), [])
    conn.transaction.assert_not_called()


async def test_freshness_and_conflicts_are_independent():
    today = date(2026, 12, 20)
    row = {
        "official_name": "甲馆",
        "attribute": "ticket_price",
        "qualifier": "全年",
        "official": "60",
        "written": "50",
        "verified_at": today - timedelta(days=90),
    }
    expired = {**row, "verified_at": today - timedelta(days=91), "written": "60"}
    missing = {**row, "verified_at": None, "official": None}
    conn = AsyncMock()
    conn.fetch.side_effect = [[row, row, expired, missing], [expired]]
    report = await coverage(conn, uuid4(), 90, today)
    assert report["counts"] == {"verified": 2, "expired": 1, "unverified": 1}
    assert report["conflicts"] == {("甲馆", "ticket_price", "全年", "50", "60"): 2}
    assert report["expired"] == [expired]
