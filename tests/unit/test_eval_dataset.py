"""评测标注集的读取与校验，使用内存 CSV，不连接数据库。"""

import io
from unittest.mock import Mock

import pytest

from strataseek.eval.dataset import load_csv, qid_of

HEADER = "query,kind,gold_chunks,note\n"


def parse(body):
    path = Mock()
    path.open.return_value = io.StringIO(body)
    return load_csv(path)


def test_eval_stable_id_and_multiple_gold_chunks():
    rows, errors = parse(
        HEADER + '  莫高窟门票多少？ ,answerable, a | b ,"敦煌,景区"\n'
        "明天西安下雨吗,unanswerable,,\n"
    )
    assert not errors
    assert rows[0]["qid"] == qid_of(" 莫高窟门票多少？") == qid_of("莫高窟门票多少？")
    assert len(rows[0]["qid"]) == 16
    assert rows[0]["gold_chunks"] == ["a", "b"]
    assert rows[0]["note"] == "敦煌,景区"
    assert rows[1]["gold_chunks"] == [] and rows[1]["note"] is None


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("query,kind\n", "表头"),
        (HEADER, "没有问题"),
        (HEADER + "西安,answerable,a,", "问题太短"),
        (HEADER + "西安如何游玩,bad,a,", "kind"),
        (HEADER + "西安如何游玩,answerable,,", "必须写"),
        (HEADER + "明天有雨吗,unanswerable,a,", "不能写"),
        (HEADER + "莫高窟有多远,answerable,a|a,", "金块重复"),
        (HEADER + "莫高窟有多远,answerable,a,额外,一列", "列数"),
        (HEADER + "莫高窟有多远,answerable,a,\n 莫高窟有多远 ,answerable,b,", "第 2 行"),
    ],
)
def test_invalid_eval_set(body, message):
    _, errors = parse(body)
    assert errors and message in errors[0]
