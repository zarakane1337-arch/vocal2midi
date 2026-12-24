"""按规格固定预算评估记录，并做同口径对比。"""

from __future__ import annotations

import statistics
from typing import Any

from . import budgets
from .stats import summarize_ms


def _check(
    checks: list[dict],
    name: str,
    passed: bool,
    actual: Any,
    limit: Any,
    comparison: str,
) -> None:
    checks.append(
        {
            "name": name,
            "passed": bool(passed),
            "actual": actual,
            "limit": limit,
            "comparison": comparison,
        }
    )


def _result(checks: list[dict]) -> dict:
    failed = [c for c in checks if not c["passed"]]
    return {"passed": not failed, "checks": checks, "failed_checks": failed}


def _tier_summary(tier: dict) -> dict:
    samples = tier.get("samples_ms")
    if isinstance(samples, list) and samples:
        return summarize_ms(samples)
    summary = tier.get("summary")
    if isinstance(summary, dict):
        return summary
    return {"n": 0, "median_ms": None, "p95_ms": None, "max_ms": None}


def evaluate_deterministic(record: dict) -> dict:
    """按 SPEC_BUDGETS 逐项评估确定性记录；缺失项按失败处理。"""
    spec = budgets.SPEC_BUDGETS
    checks: list[dict] = []
    _check(
        checks,
        "record.kind",
        record.get("kind") == "deterministic",
        record.get("kind"),
        "deterministic",
        "eq",
    )
    _check(
        checks,
        "budgets.fixed",
        record.get("budgets") == spec,
        "matches fixed spec budgets" if record.get("budgets") == spec else "differs",
        "fixed SPEC_BUDGETS",
        "eq",
    )
    scenarios = record.get("scenarios") or {}

    # ---- 状态切换 --------------------------------------------------------
    switch = scenarios.get("state_switch") or {}
    tiers = {int(t.get("tracks", -1)): t for t in switch.get("tiers") or [] if isinstance(t, dict)}
    block = spec["ui_thread_block"]
    for count in spec["state_switch_tiers"]:
        tier = tiers.get(count)
        if tier is None:
            _check(checks, f"state_switch[{count}].present", False, None, "tier present", "exists")
            continue
        summary = _tier_summary(tier)
        samples = tier.get("samples_ms") or []
        _check(
            checks,
            f"state_switch[{count}].sample_count",
            len(samples) >= block["min_samples"],
            len(samples),
            f">= {block['min_samples']}",
            "ge",
        )
        _check(
            checks,
            f"state_switch[{count}].p95_ms",
            summary.get("p95_ms") is not None and summary["p95_ms"] <= block["p95_ms"],
            summary.get("p95_ms"),
            block["p95_ms"],
            "le",
        )
        _check(
            checks,
            f"state_switch[{count}].max_ms",
            summary.get("max_ms") is not None and summary["max_ms"] <= block["max_ms"],
            summary.get("max_ms"),
            block["max_ms"],
            "le",
        )
        _check(
            checks,
            f"state_switch[{count}].row_text_mismatches",
            tier.get("row_text_mismatches") == 0,
            tier.get("row_text_mismatches"),
            0,
            "eq",
        )
        _check(
            checks,
            f"state_switch[{count}].count_label_mismatches",
            tier.get("count_label_mismatches") == 0,
            tier.get("count_label_mismatches"),
            0,
            "eq",
        )
        _check(
            checks,
            f"state_switch[{count}].final_queue_persisted",
            tier.get("final_queue_persisted") is True,
            tier.get("final_queue_persisted"),
            True,
            "true",
        )

    # ---- 批量加歌 --------------------------------------------------------
    bulk = scenarios.get("bulk_add") or {}
    bulk_tiers = {int(t.get("tracks", -1)): t for t in bulk.get("tiers") or [] if isinstance(t, dict)}
    for count in spec["bulk_add_tiers"]:
        tier = bulk_tiers.get(count)
        if tier is None:
            _check(checks, f"bulk_add[{count}].present", False, None, "tier present", "exists")
            continue
        runs = tier.get("runs") or []
        if not runs:
            _check(checks, f"bulk_add[{count}].runs", False, 0, ">= 1 run", "ge")
            continue
        first = [float(r.get("first_feedback_ms", float("inf"))) for r in runs]
        gap_p95 = [float(r.get("gap_p95_ms", float("inf"))) for r in runs]
        gap_max = [float(r.get("gap_max_ms", float("inf"))) for r in runs]
        progress = [int(r.get("progress_feedback_count", 0)) for r in runs]
        gap_samples = [int(r.get("gap_sample_count", len(r.get("event_loop_gaps_ms") or []))) for r in runs]
        _check(
            checks,
            f"bulk_add[{count}].first_feedback_ms",
            max(first) <= spec["interaction_feedback_ms"],
            round(max(first), 3),
            spec["interaction_feedback_ms"],
            "le",
        )
        _check(
            checks,
            f"bulk_add[{count}].gap_max_ms",
            max(gap_max) <= block["max_ms"],
            round(max(gap_max), 3),
            block["max_ms"],
            "le",
        )
        _check(
            checks,
            f"bulk_add[{count}].event_loop_samples",
            min(gap_samples) >= 1,
            min(gap_samples),
            1,
            "ge",
        )
        _check(
            checks,
            f"bulk_add[{count}].progress_feedback_count",
            min(progress) >= 1,
            min(progress),
            1,
            "ge",
        )
        _check(
            checks,
            f"bulk_add[{count}].accepted",
            all(r.get("accepted") == count for r in runs),
            [r.get("accepted") for r in runs],
            count,
            "eq",
        )
        _check(
            checks,
            f"bulk_add[{count}].rejected",
            all(r.get("rejected") == 0 for r in runs),
            [r.get("rejected") for r in runs],
            0,
            "eq",
        )
        _check(
            checks,
            f"bulk_add[{count}].order_matches",
            all(r.get("order_matches") is True for r in runs),
            all(r.get("order_matches") is True for r in runs),
            True,
            "true",
        )
        _check(
            checks,
            f"bulk_add[{count}].final_total",
            all(r.get("final_total") == count for r in runs),
            [r.get("final_total") for r in runs],
            count,
            "eq",
        )
        _check(
            checks,
            f"bulk_add[{count}].final_queue_persisted",
            all(r.get("final_queue_persisted") is True for r in runs),
            all(r.get("final_queue_persisted") is True for r in runs),
            True,
            "true",
        )

    # ---- 进度洪峰 --------------------------------------------------------
    storm = scenarios.get("progress_storm") or {}
    storm_runs = storm.get("runs") or []
    storm_spec = spec["progress_storm"]
    if not storm_runs:
        _check(checks, "progress_storm.present", False, 0, ">= 1 run", "ge")
    for index, run in enumerate(storm_runs):
        _check(
            checks,
            f"progress_storm[{index}].signals",
            run.get("signals") == storm_spec["signals"] and run.get("signals_emitted") == storm_spec["signals"],
            {"signals": run.get("signals"), "emitted": run.get("signals_emitted")},
            storm_spec["signals"],
            "eq",
        )
        _check(
            checks,
            f"progress_storm[{index}].gap_p95_ms",
            run.get("gap_p95_ms") is not None and run["gap_p95_ms"] <= storm_spec["p95_gap_ms"],
            run.get("gap_p95_ms"),
            storm_spec["p95_gap_ms"],
            "le",
        )
        _check(
            checks,
            f"progress_storm[{index}].gap_max_ms",
            run.get("gap_max_ms") is not None and run["gap_max_ms"] <= storm_spec["max_gap_ms"],
            run.get("gap_max_ms"),
            storm_spec["max_gap_ms"],
            "le",
        )
        _check(
            checks,
            f"progress_storm[{index}].timer_samples",
            (run.get("timer_samples") or 0) > 0,
            run.get("timer_samples"),
            "> 0",
            "gt",
        )

    # ---- 退出确认 --------------------------------------------------------
    exit_runs = (scenarios.get("exit_confirm") or {}).get("runs") or []
    exit_spec = spec["exit_confirm"]
    if not exit_runs:
        _check(checks, "exit_confirm.present", False, 0, ">= 1 run", "ge")
    for index, run in enumerate(exit_runs):
        _check(
            checks,
            f"exit_confirm[{index}].close_call_ms",
            run.get("close_call_ms") is not None
            and run["close_call_ms"] <= exit_spec["max_close_call_ms"],
            run.get("close_call_ms"),
            exit_spec["max_close_call_ms"],
            "le",
        )
        _check(
            checks,
            f"exit_confirm[{index}].worker_running_at_return",
            run.get("worker_running_at_return") is True,
            run.get("worker_running_at_return"),
            True,
            "true",
        )
        _check(
            checks,
            f"exit_confirm[{index}].visible_at_return",
            run.get("visible_at_return") is True,
            run.get("visible_at_return"),
            True,
            "true",
        )
        _check(
            checks,
            f"exit_confirm[{index}].worker_cancel_called",
            run.get("worker_cancel_called") is True,
            run.get("worker_cancel_called"),
            True,
            "true",
        )
        _check(
            checks,
            f"exit_confirm[{index}].blocking_notice_dialogs",
            run.get("blocking_notice_dialogs") == exit_spec["max_blocking_notice_dialogs"],
            run.get("blocking_notice_dialogs"),
            exit_spec["max_blocking_notice_dialogs"],
            "eq",
        )
        _check(
            checks,
            f"exit_confirm[{index}].post_return_ticks",
            (run.get("post_return_ticks") or 0) >= exit_spec["post_return_min_ticks"],
            run.get("post_return_ticks"),
            exit_spec["post_return_min_ticks"],
            "ge",
        )
        _check(
            checks,
            f"exit_confirm[{index}].post_return_max_gap_ms",
            run.get("post_return_max_gap_ms") is not None
            and run["post_return_max_gap_ms"] <= exit_spec["post_return_max_gap_ms"],
            run.get("post_return_max_gap_ms"),
            exit_spec["post_return_max_gap_ms"],
            "le",
        )
        _check(
            checks,
            f"exit_confirm[{index}].auto_closed",
            run.get("auto_closed") is True,
            run.get("auto_closed"),
            True,
            "true",
        )
        _check(
            checks,
            f"exit_confirm[{index}].settings_persisted",
            run.get("settings_persisted") is True,
            run.get("settings_persisted"),
            True,
            "true",
        )

    # ---- 取消残留 --------------------------------------------------------
    cancellation = (scenarios.get("cancellation") or {}).get("result")
    if not isinstance(cancellation, dict):
        _check(checks, "cancellation.present", False, None, "result present", "exists")
    else:
        _check(
            checks,
            "cancellation.cancelled",
            cancellation.get("cancelled") is True,
            cancellation.get("cancelled"),
            True,
            "true",
        )
        _check(
            checks,
            "cancellation.item_status",
            cancellation.get("item_status") == "pending",
            cancellation.get("item_status"),
            "pending",
            "eq",
        )
        _check(
            checks,
            "cancellation.formal_products_left",
            cancellation.get("formal_products_left") == [],
            cancellation.get("formal_products_left"),
            [],
            "empty",
        )
        _check(
            checks,
            "cancellation.item_midi_path",
            cancellation.get("item_midi_path") == "",
            cancellation.get("item_midi_path"),
            "",
            "eq",
        )
        _check(
            checks,
            "cancellation.item_csv_path",
            cancellation.get("item_csv_path") == "",
            cancellation.get("item_csv_path"),
            "",
            "eq",
        )

    return _result(checks)


def _delta_pct(base: float | None, candidate: float | None) -> float | None:
    if base is None or candidate is None or base == 0:
        return None
    return round((candidate - base) / base * 100.0, 3)


def _metric(base: float | None, candidate: float | None) -> dict:
    return {"baseline": base, "candidate": candidate, "delta_pct": _delta_pct(base, candidate)}


def compare_deterministic(baseline: dict, candidate: dict) -> dict:
    base_sc = baseline.get("scenarios") or {}
    cand_sc = candidate.get("scenarios") or {}
    metrics: dict[str, dict] = {}

    # ---- state_switch ----------------------------------------------------
    base_tiers = {int(t.get("tracks")): _tier_summary(t) for t in (base_sc.get("state_switch") or {}).get("tiers") or []}
    cand_tiers = {int(t.get("tracks")): _tier_summary(t) for t in (cand_sc.get("state_switch") or {}).get("tiers") or []}
    switch_rows = []
    all_tracks = list(budgets.SPEC_BUDGETS["state_switch_tiers"]) + sorted(
        (set(base_tiers) | set(cand_tiers)) - set(budgets.SPEC_BUDGETS["state_switch_tiers"])
    )
    for count in all_tracks:
        b = base_tiers.get(count) or {}
        c = cand_tiers.get(count) or {}
        row_metrics = {}
        for key in ("median_ms", "p95_ms", "max_ms"):
            name = f"state_switch[{count}].{key}"
            row_metrics[name] = _metric(b.get(key), c.get(key))
            metrics[name] = row_metrics[name]
        switch_rows.append(
            {
                "tracks": count,
                "baseline_median_ms": b.get("median_ms"),
                "candidate_median_ms": c.get("median_ms"),
                "median_delta_pct": row_metrics[f"state_switch[{count}].median_ms"]["delta_pct"],
                "metrics": row_metrics,
            }
        )

    # ---- bulk_add --------------------------------------------------------
    def bulk_by_tracks(record_sc: dict) -> dict[int, list[dict]]:
        return {
            int(t.get("tracks")): list(t.get("runs") or [])
            for t in (record_sc.get("bulk_add") or {}).get("tiers") or []
        }

    base_bulk = bulk_by_tracks(base_sc)
    cand_bulk = bulk_by_tracks(cand_sc)
    bulk_rows = []
    all_bulk = list(budgets.SPEC_BUDGETS["bulk_add_tiers"]) + sorted(
        (set(base_bulk) | set(cand_bulk)) - set(budgets.SPEC_BUDGETS["bulk_add_tiers"])
    )
    for count in all_bulk:
        b_runs = base_bulk.get(count) or []
        c_runs = cand_bulk.get(count) or []

        def worst(runs: list[dict], key: str) -> float | None:
            values = [r.get(key) for r in runs if r.get(key) is not None]
            return max(values) if values else None

        def med(runs: list[dict], key: str) -> float | None:
            values = [r.get(key) for r in runs if r.get(key) is not None]
            return round(statistics.median(values), 3) if values else None

        def least(runs: list[dict], key: str) -> int | None:
            values = [r.get(key) for r in runs if r.get(key) is not None]
            return min(values) if values else None

        row_metrics = {
            f"bulk_add[{count}].first_feedback_ms": _metric(
                worst(b_runs, "first_feedback_ms"), worst(c_runs, "first_feedback_ms")
            ),
            f"bulk_add[{count}].total_median_ms": _metric(med(b_runs, "total_ms"), med(c_runs, "total_ms")),
            f"bulk_add[{count}].gap_p95_ms": _metric(worst(b_runs, "gap_p95_ms"), worst(c_runs, "gap_p95_ms")),
            f"bulk_add[{count}].gap_max_ms": _metric(worst(b_runs, "gap_max_ms"), worst(c_runs, "gap_max_ms")),
            f"bulk_add[{count}].progress_feedback_count": _metric(
                least(b_runs, "progress_feedback_count"), least(c_runs, "progress_feedback_count")
            ),
        }
        metrics.update(row_metrics)
        bulk_rows.append({"tracks": count, "metrics": row_metrics})

    # ---- progress_storm --------------------------------------------------
    base_storm = (base_sc.get("progress_storm") or {}).get("runs") or []
    cand_storm = (cand_sc.get("progress_storm") or {}).get("runs") or []

    def storm_value(runs: list[dict], key: str, mode: str) -> float | None:
        values = [r.get(key) for r in runs if r.get(key) is not None]
        if not values:
            return None
        return round(max(values) if mode == "max" else statistics.median(values), 3)

    storm_metrics = {
        "progress_storm.gap_p95_ms_worst": _metric(
            storm_value(base_storm, "gap_p95_ms", "max"), storm_value(cand_storm, "gap_p95_ms", "max")
        ),
        "progress_storm.gap_max_ms_worst": _metric(
            storm_value(base_storm, "gap_max_ms", "max"), storm_value(cand_storm, "gap_max_ms", "max")
        ),
        "progress_storm.elapsed_median_ms": _metric(
            storm_value(base_storm, "elapsed_ms", "median"), storm_value(cand_storm, "elapsed_ms", "median")
        ),
    }
    metrics.update(storm_metrics)

    # ---- exit_confirm ----------------------------------------------------
    base_exit = (base_sc.get("exit_confirm") or {}).get("runs") or []
    cand_exit = (cand_sc.get("exit_confirm") or {}).get("runs") or []
    exit_metrics = {
        "exit_confirm.close_call_ms_max": _metric(
            max((r.get("close_call_ms") for r in base_exit if r.get("close_call_ms") is not None), default=None),
            max((r.get("close_call_ms") for r in cand_exit if r.get("close_call_ms") is not None), default=None),
        ),
        "exit_confirm.auto_close_ms_max": _metric(
            max((r.get("auto_close_ms") for r in base_exit if r.get("auto_close_ms") is not None), default=None),
            max((r.get("auto_close_ms") for r in cand_exit if r.get("auto_close_ms") is not None), default=None),
        ),
    }
    metrics.update(exit_metrics)

    # ---- cancellation ----------------------------------------------------
    base_cancel = ((base_sc.get("cancellation") or {}).get("result") or {})
    cand_cancel = ((cand_sc.get("cancellation") or {}).get("result") or {})
    cancel_metric = _metric(
        len(base_cancel.get("formal_products_left") or []) if base_cancel else None,
        len(cand_cancel.get("formal_products_left") or []) if cand_cancel else None,
    )
    metrics["cancellation.formal_products_left_count"] = cancel_metric

    return {
        "kind": "deterministic",
        "baseline_label": baseline.get("label"),
        "candidate_label": candidate.get("label"),
        "scenarios": {
            "state_switch": {"tiers": switch_rows},
            "bulk_add": {"tiers": bulk_rows},
            "progress_storm": {"metrics": storm_metrics},
            "exit_confirm": {
                "baseline_close_call_ms": [r.get("close_call_ms") for r in base_exit],
                "candidate_close_call_ms": [r.get("close_call_ms") for r in cand_exit],
                "baseline_auto_closed": [r.get("auto_closed") for r in base_exit],
                "candidate_auto_closed": [r.get("auto_closed") for r in cand_exit],
                "metrics": exit_metrics,
            },
            "cancellation": {
                "baseline_formal_products_left": base_cancel.get("formal_products_left"),
                "candidate_formal_products_left": cand_cancel.get("formal_products_left"),
                "metrics": {"cancellation.formal_products_left_count": cancel_metric},
            },
        },
        "metrics": metrics,
        "baseline_evaluation": evaluate_deterministic(baseline),
        "candidate_evaluation": evaluate_deterministic(candidate),
    }


def _e2e_median(record: dict) -> float:
    durations = [float(r["elapsed_ms"]) for r in record.get("runs") or [] if r.get("elapsed_ms") is not None]
    if not durations:
        return float("nan")
    return round(statistics.median(durations), 3)


def evaluate_e2e(candidate: dict, baseline: dict | None = None) -> dict:
    """真实端到端记录：先查结构，再查同夹具/同参数与 5% 中位回退。"""
    spec = budgets.SPEC_BUDGETS["real_e2e"]
    checks: list[dict] = []
    _check(checks, "record.kind", candidate.get("kind") == "real-e2e", candidate.get("kind"), "real-e2e", "eq")
    runs = candidate.get("runs") or []
    all_ok = bool(runs) and all(r.get("ok") is True for r in runs)
    _check(checks, "all_runs_ok", all_ok, sum(1 for r in runs if r.get("ok") is True), len(runs), "eq")
    _check(checks, "budgets.fixed", candidate.get("budgets") == budgets.SPEC_BUDGETS, "checked", "fixed", "eq")
    median = _e2e_median(candidate) if runs else None
    _check(checks, "median_ms", median is not None and median > 0, median, "> 0", "gt")
    regression = None
    if baseline is not None:
        b_med = _e2e_median(baseline)
        c_med = _e2e_median(candidate)
        if b_med and b_med == b_med and c_med == c_med:
            regression = round((c_med - b_med) / b_med * 100.0, 3)
        _check(
            checks,
            "same_fixture",
            (baseline.get("fixture") or {}).get("sha256") == (candidate.get("fixture") or {}).get("sha256")
            and (baseline.get("fixture") or {}).get("bytes") == (candidate.get("fixture") or {}).get("bytes"),
            {"sha256": (candidate.get("fixture") or {}).get("sha256"),
             "bytes": (candidate.get("fixture") or {}).get("bytes")},
            {"sha256": (baseline.get("fixture") or {}).get("sha256"),
             "bytes": (baseline.get("fixture") or {}).get("bytes")},
            "eq",
        )
        keys = ("model", "device_requested", "device_resolved", "params", "write_csv", "vocals_only")
        b_conv = {k: (baseline.get("conversion") or {}).get(k) for k in keys}
        c_conv = {k: (candidate.get("conversion") or {}).get(k) for k in keys}
        _check(checks, "same_conversion", b_conv == c_conv, c_conv, b_conv, "eq")
        _check(
            checks,
            "median_regression_pct",
            regression is not None and regression <= spec["max_median_regression_pct"],
            regression,
            spec["max_median_regression_pct"],
            "le",
        )
    evaluation = _result(checks)
    if baseline is not None:
        evaluation.update(
            {
                "baseline_label": baseline.get("label"),
                "candidate_label": candidate.get("label"),
                "baseline_median_ms": _e2e_median(baseline),
                "candidate_median_ms": _e2e_median(candidate) if runs else None,
                "regression_pct": regression,
            }
        )
    return evaluation


def compare_e2e(baseline: dict, candidate: dict) -> dict:
    result = evaluate_e2e(candidate, baseline)
    result["kind"] = "real-e2e"
    result["budget_source"] = budgets.SPEC_BUDGETS["source"]
    return result


def compare_records(baseline: dict, candidate: dict) -> dict:
    kinds = {baseline.get("kind"), candidate.get("kind")}
    if kinds == {"deterministic"}:
        return compare_deterministic(baseline, candidate)
    if kinds == {"real-e2e"}:
        return compare_e2e(baseline, candidate)
    raise ValueError(f"无法对比不同类型的记录：{baseline.get('kind')} vs {candidate.get('kind')}")


def _fmt(value: Any, digits: int = 2) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    if value is None:
        return "—"
    return str(value)


def _fmt_delta(value: float | None) -> str:
    return "—" if value is None else f"{value:+.1f}%"


def format_comparison(result: dict, *, max_failed_lines: int = 40) -> str:
    kind = result.get("kind")
    lines = [f"vocal2midi 基准对比（{kind}）"]
    lines.append(f"基线：{result.get('baseline_label')}  →  候选：{result.get('candidate_label')}")
    if kind == "deterministic":
        for row in result["scenarios"]["state_switch"]["tiers"]:
            tracks = row["tracks"]
            p95 = row["metrics"][f"state_switch[{tracks}].p95_ms"]
            lines.append(
                f"状态切换 {tracks:>4} 首：中位 {_fmt(row['baseline_median_ms'])} → "
                f"{_fmt(row['candidate_median_ms'])} ms（{_fmt_delta(row['median_delta_pct'])}），"
                f"p95 {_fmt(p95['baseline'])} → {_fmt(p95['candidate'])} ms"
            )
        for row in result["scenarios"]["bulk_add"]["tiers"]:
            m = row["metrics"]
            n = row["tracks"]
            lines.append(
                f"跑批中加歌 {n:>4} 首：首反馈 {_fmt(m[f'bulk_add[{n}].first_feedback_ms']['baseline'])} → "
                f"{_fmt(m[f'bulk_add[{n}].first_feedback_ms']['candidate'])} ms，"
                f"总耗时中位 {_fmt(m[f'bulk_add[{n}].total_median_ms']['baseline'])} → "
                f"{_fmt(m[f'bulk_add[{n}].total_median_ms']['candidate'])} ms，"
                f"最大间隔 {_fmt(m[f'bulk_add[{n}].gap_max_ms']['baseline'])} → "
                f"{_fmt(m[f'bulk_add[{n}].gap_max_ms']['candidate'])} ms"
            )
        sm = result["scenarios"]["progress_storm"]["metrics"]
        lines.append(
            "进度洪峰 40,000 信号：p95 间隔 "
            f"{_fmt(sm['progress_storm.gap_p95_ms_worst']['baseline'])} → "
            f"{_fmt(sm['progress_storm.gap_p95_ms_worst']['candidate'])} ms，最大间隔 "
            f"{_fmt(sm['progress_storm.gap_max_ms_worst']['baseline'])} → "
            f"{_fmt(sm['progress_storm.gap_max_ms_worst']['candidate'])} ms"
        )
        ex = result["scenarios"]["exit_confirm"]
        lines.append(
            f"退出确认阻塞：{ex['baseline_close_call_ms']} → {ex['candidate_close_call_ms']} ms；"
            f"自动关闭：{ex['baseline_auto_closed']} → {ex['candidate_auto_closed']}"
        )
        ca = result["scenarios"]["cancellation"]
        lines.append(
            f"取消后正式产物残留：{ca['baseline_formal_products_left']} → {ca['candidate_formal_products_left']}"
        )
        for title, evaluation in (
            ("基线预算评估", result.get("baseline_evaluation") or {}),
            ("候选预算评估", result.get("candidate_evaluation") or {}),
        ):
            status = "PASS" if evaluation.get("passed") else "FAIL"
            failed = evaluation.get("failed_checks") or []
            lines.append(f"{title}：{status}（{len(evaluation.get('checks') or [])} 项检查，{len(failed)} 项未达标）")
            for check in failed[:max_failed_lines]:
                lines.append(
                    f"  FAIL {check['name']}: 实测 {_fmt(check.get('actual'))}，"
                    f"要求 {check.get('comparison')} {check.get('limit')}"
                )
            if len(failed) > max_failed_lines:
                lines.append(f"  … 另有 {len(failed) - max_failed_lines} 项未达标")
    elif kind == "real-e2e":
        status = "PASS" if result.get("passed") else "FAIL"
        lines.append(
            f"真实端到端中位耗时：{_fmt(result.get('baseline_median_ms'))} → "
            f"{_fmt(result.get('candidate_median_ms'))} ms，回退 {_fmt_delta(result.get('regression_pct'))}"
        )
        lines.append(f"候选评估：{status}")
        for check in result.get("failed_checks") or []:
            lines.append(
                f"  FAIL {check['name']}: 实测 {_fmt(check.get('actual'))}，"
                f"要求 {check.get('comparison')} {_fmt(check.get('limit'))}"
            )
    return "\n".join(lines)
