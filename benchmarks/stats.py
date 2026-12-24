"""计时样本的统计口径。"""

from __future__ import annotations

import math
import statistics
from typing import Iterable


def nearest_rank_p95(samples: Iterable[float]) -> float:
    """最近秩法 p95：排序后取第 ceil(0.95 * n) 个（1 基）。"""
    values = sorted(float(x) for x in samples)
    if not values:
        raise ValueError("没有样本无法计算 p95")
    rank = max(1, min(len(values), math.ceil(0.95 * len(values))))
    return values[rank - 1]


def summarize_ms(samples: Iterable[float]) -> dict:
    """返回原始样本数、中位数、p95 与最大值（毫秒）。"""
    values = [float(x) for x in samples]
    if not values:
        return {"n": 0, "median_ms": None, "p95_ms": None, "max_ms": None}
    return {
        "n": len(values),
        "median_ms": round(statistics.median(values), 3),
        "p95_ms": round(nearest_rank_p95(values), 3),
        "max_ms": round(max(values), 3),
    }


def median_or_none(samples: Iterable[float]) -> float | None:
    values = [float(x) for x in samples]
    if not values:
        return None
    return round(statistics.median(values), 3)
