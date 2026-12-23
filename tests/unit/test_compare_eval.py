"""同题对照和回归闸门。"""

from unittest.mock import AsyncMock

import pytest

from strataseek.scripts.compare_eval import _delta, changes, compare, load_run


def item(rank=None, *, kind="answerable", abstained=False, judge=None):
    return {
        "query": "门票多少",
        "kind": kind,
        "hit_rank": rank,
        "abstained": abstained,
        "judge": judge,
    }


@pytest.mark.parametrize(
    "before,after,counts",
    [
        (None, 1, (1, 0)),
        (3, 2, (1, 0)),
        (2, 3, (0, 1)),
        (1, None, (0, 1)),
        (1, 1, (0, 0)),
        (None, None, (0, 0)),
    ],
)
def test_rank(before, after, counts):
    up, down, _, _ = changes({"a": item(before)}, {"a": item(after)})
    assert (len(up), len(down)) == counts


def test_pair_by_id_and_separate_verdict_from_abstention():
    old = {"a": item(1, judge="partial"), "b": item(kind="unanswerable"), "c": item(1)}
    new = {
        "b": item(kind="unanswerable", abstained=True),
        "c": item(1, judge="partial"),
        "a": item(1, judge="supported"),
    }
    assert changes(old, new) == (
        [],
        [],
        [("门票多少", "继续", "拒答")],
        [("门票多少", "partial", "supported")],
    )


def test_different_questions():
    with pytest.raises(ValueError, match="题号"):
        changes({"a": item()}, {"b": item()})


async def test_incomplete_run():
    db = AsyncMock()
    db.fetchrow.return_value = {"run_id": "r", "metrics": {"queries": 2}}
    db.fetch.return_value = [{"qid": "a"}]
    with pytest.raises(ValueError, match="不完整"):
        await load_run(db, "cid", "baseline")


def test_deltas():
    assert _delta(None, 0.8) == "-"
    assert _delta(1, 0.9375) == "-0.0625"
    assert _delta(300, 500) == "+200.0"


@pytest.mark.parametrize(
    "recall,gate,expected", [(0.95, True, 0), (0.9375, True, 1), (0.9375, False, 0)]
)
def test_gate_and_missing_judgment(recall, gate, expected, capsys):
    old = {"config": {}, "run_id": "old", "metrics": {"recall": 1, "supported": None}}
    new = {
        "config": {},
        "run_id": "new",
        "metrics": {"recall": recall, "supported": 0.5, "facts": {"expired": 1}},
    }
    assert compare(old, new, {"a": item(1)}, {"a": item(1)}, gate=gate) == expected
    output = capsys.readouterr().out
    assert "expired" in output
    assert ("回归闸门" in output) == gate
