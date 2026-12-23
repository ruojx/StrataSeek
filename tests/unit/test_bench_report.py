"""压测和报告的离线检查。"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from strataseek.eval import report
from strataseek.scripts import bench


async def test_workers_share_requests_and_count_failures(monkeypatch, capsys):
    calls = []
    active = peak = 0

    async def search(slug, query, **kw):
        nonlocal active, peak
        assert slug == "travel-guide" and kw["caller_labels"] == ["public"]
        assert not kw["use_rerank"] and not kw["use_facts"]
        calls.append(query)
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1
        if query == "bad":
            raise TimeoutError
        return SimpleNamespace(
            timings={"recall_ms": 3.0}, debug={"reranked": False, "facts_enabled": False}
        )

    monkeypatch.setattr(bench, "search_evidence", search)
    monkeypatch.setattr(bench, "get_settings", lambda: SimpleNamespace(eval_top_k=5))
    args = SimpleNamespace(
        collection="travel-guide", requests=5, concurrency=2, no_rerank=True, no_facts=True
    )
    assert await bench.benchmark(args, ["ok", "bad"]) == 1
    output = capsys.readouterr().out
    assert calls == ["ok", "bad", "ok", "bad", "ok"] and peak == 2
    assert "3 成功 / 2 失败" in output and "TimeoutError" in output
    assert "recall_ms" in output and "facts_ms" not in output


def test_report_embeds_text_safely(tmp_path):
    data = {"message": "<b>测试</b></ScRiPt><script>示例</script>"}
    html = report.render(data, tmp_path / "out.html").read_text(encoding="utf-8")
    payload = html.split('type="application/json">', 1)[1].split("</script>", 1)[0]
    assert "<" not in payload
    assert json.loads(payload) == data


def test_gate_and_latency_direction():
    rows = report._metric_rows({"p95_ms": 1300, "recall": 0.9}, {"p95_ms": 1100, "recall": 0.8})
    assert rows[-1]["dir"] == "up" and rows[-1]["bar_new"] < rows[-1]["bar_base"]
    assert rows[0]["dir"] == "down"
    assert report._direction("answerable", None, 2) == "up"
    assert report._direction("answerable", 1, None) == "down"
    assert report._direction("unanswerable", None, None) == "neg"


async def test_mismatched_queries_rejected():
    run = {"run_id": "test", "metrics": {"queries": 1}}
    db = SimpleNamespace(
        fetchrow=AsyncMock(return_value=run),
        fetch=AsyncMock(side_effect=[[{"qid": "a"}], [{"qid": "b"}]]),
    )
    with pytest.raises(ValueError, match="题号"):
        await report.build(db, uuid4(), "travel-guide", "base", "new")
