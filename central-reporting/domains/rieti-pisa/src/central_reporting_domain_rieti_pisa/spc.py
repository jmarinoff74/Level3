"""Individuals / moving-range control-chart rules, ported from takOS ``control-chart.util.ts``.

Sigma is MR-bar / d2 (n = 2), limits are mean +/- 3 sigma per stage, and Tests 1-3
follow Minitab: beyond the limits, nine in a row on one side of the mean, six in a
row rising or falling. Runs restart at every stage boundary and after a missing lot.
A stage without two consecutive lots has no spread estimate, so no limits (NaN).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

D2 = 1.128
D4 = 3.267
_TEST_2_RUN = 9
_TEST_3_RUN = 6


@dataclass(frozen=True)
class StageStatistics:
    start: int
    end: int
    mean: float
    moving_range_mean: float
    sigma: float
    ucl: float
    lcl: float
    moving_range_ucl: float


@dataclass(frozen=True)
class Point:
    value: float | None
    moving_range: float | None
    stage_index: int
    tests: tuple[int, ...]
    # False when the lot has no value or its stage has no control limits, so no test could run.
    assessed: bool


@dataclass(frozen=True)
class Analysis:
    stages: tuple[StageStatistics, ...]
    points: tuple[Point, ...]


@dataclass
class _RunState:
    side: int = 0
    side_run: int = 0
    direction: int = 0
    trend_run: int = 1
    previous: float | None = field(default=None)


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else math.nan


def _sign(value: float) -> int:
    return 1 if value > 0 else -1 if value < 0 else 0


def stage_ranges(starts: Sequence[int], count: int) -> list[tuple[int, int]]:
    if not starts:
        return [(0, count)]
    return [(0 if i == 0 else start, starts[i + 1] if i + 1 < len(starts) else count) for i, start in enumerate(starts)]


def _moving_ranges(values: Sequence[float | None]) -> list[float | None]:
    out: list[float | None] = []
    previous: float | None = None
    for offset, value in enumerate(values):
        out.append(None if offset == 0 or value is None or previous is None else abs(value - previous))
        previous = value
    return out


def _statistics(values: Sequence[float | None], start: int, end: int) -> StageStatistics:
    stage_values = values[start:end]
    stage_mean = _mean([v for v in stage_values if v is not None])
    moving_range_mean = _mean([r for r in _moving_ranges(stage_values) if r is not None])
    sigma = moving_range_mean / D2
    return StageStatistics(
        start=start,
        end=end,
        mean=stage_mean,
        moving_range_mean=moving_range_mean,
        sigma=sigma,
        ucl=stage_mean + 3 * sigma,
        lcl=stage_mean - 3 * sigma,
        moving_range_ucl=D4 * moving_range_mean,
    )


def _advance_side(state: _RunState, value: float, stage_mean: float) -> bool:
    side = _sign(value - stage_mean)
    state.side_run = state.side_run + 1 if side != 0 and side == state.side else 1
    state.side = side
    return side != 0 and state.side_run >= _TEST_2_RUN


def _advance_trend(state: _RunState, value: float) -> bool:
    previous = state.previous
    state.previous = value
    if previous is None:
        return False
    step = _sign(value - previous)
    state.trend_run = state.trend_run + 1 if step != 0 and step == state.direction else 2
    state.direction = step
    return step != 0 and state.trend_run >= _TEST_3_RUN


def _stage_tests(values: Sequence[float | None], stage: StageStatistics) -> list[tuple[int, ...]]:
    state = _RunState()
    out: list[tuple[int, ...]] = []
    for value in values:
        if value is None:
            state = _RunState()
            out.append(())
            continue
        tests: list[int] = []
        if value > stage.ucl or value < stage.lcl:
            tests.append(1)
        if _advance_side(state, value, stage.mean):
            tests.append(2)
        if _advance_trend(state, value):
            tests.append(3)
        out.append(tuple(tests))
    return out


def analyze(values: Sequence[float | None], starts: Sequence[int]) -> Analysis:
    ranges = stage_ranges(starts, len(values))
    stages = tuple(_statistics(values, start, end) for start, end in ranges)
    points: list[Point] = []
    for stage_index, stage in enumerate(stages):
        stage_values = values[stage.start : stage.end]
        ranges_in_stage = _moving_ranges(stage_values)
        limited = math.isfinite(stage.ucl) and math.isfinite(stage.lcl)
        for value, moving_range, tests in zip(
            stage_values, ranges_in_stage, _stage_tests(stage_values, stage), strict=True
        ):
            points.append(
                Point(
                    value=value,
                    moving_range=moving_range,
                    stage_index=stage_index,
                    tests=tests,
                    assessed=value is not None and limited,
                )
            )
    return Analysis(stages=stages, points=tuple(points))
