"""按检索阶段记录耗时，每次请求独立计时。"""

from collections.abc import Iterator
from contextlib import contextmanager
from time import perf_counter


class StageTimer:
    def __init__(self) -> None:
        self._start = perf_counter()
        self._times: dict[str, float] = {}

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        start = perf_counter()
        try:
            yield
        finally:
            self._times[f"{name}_ms"] = round((perf_counter() - start) * 1000, 1)

    def mark_total(self) -> None:
        self._times["total_ms"] = round((perf_counter() - self._start) * 1000, 1)

    def as_dict(self) -> dict[str, float]:
        return self._times.copy()
