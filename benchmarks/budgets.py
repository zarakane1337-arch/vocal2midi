"""规格固定的预算门槛。

这些数值来自已确认的 v3.1.2 规格（`.scratch/v3.1.2/spec.md` 的
「数值预算」与工单 01），**不是**从任何一次基线测量反推出来的。
基线记录会原样抄录一份，对比与验收只读这里。
"""

from __future__ import annotations

from copy import deepcopy

SPEC_BUDGETS: dict = {
    "source": ".scratch/v3.1.2/spec.md#数值预算 + issues/01-packaged-baseline-and-harness.md",
    "interaction_feedback_ms": 100.0,
    "ui_thread_block": {
        "p95_ms": 50.0,
        "max_ms": 100.0,
        "min_samples": 30,
        "warmup_required": True,
    },
    "state_switch_tiers": [20, 200, 1000, 5000],
    "bulk_add_tiers": [200, 1000, 5000],
    "progress_storm": {
        "signals": 40000,
        "timer_interval_ms": 10,
        "p95_gap_ms": 50.0,
        "max_gap_ms": 100.0,
    },
    "exit_confirm": {
        "max_close_call_ms": 100.0,
        "post_return_min_ticks": 3,
        "post_return_max_gap_ms": 100.0,
        "max_blocking_notice_dialogs": 0,
    },
    "real_e2e": {
        "max_median_regression_pct": 5.0,
    },
}


def fixed_budgets() -> dict:
    """返回深拷贝，调用方改不动模块里的门槛。"""
    return deepcopy(SPEC_BUDGETS)
