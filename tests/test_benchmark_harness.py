"""基准夹具与记录的行为测试。

这些测试只验证夹具本身的口径（原始样本摘要、固定预算、同口径对比、
记录文件结构），不把机器相关的毫秒阈值写进普通回归测试。
"""

from __future__ import annotations

import copy
import json

import pytest


# ---------------------------------------------------------------------------
# 预算来源、统计口径、对比评估（纯逻辑）
# ---------------------------------------------------------------------------


def test_spec_budgets_are_fixed_from_the_spec_not_from_measurements():
    from benchmarks import budgets

    spec = budgets.SPEC_BUDGETS
    assert spec["interaction_feedback_ms"] == 100.0
    assert spec["ui_thread_block"]["p95_ms"] == 50.0
    assert spec["ui_thread_block"]["max_ms"] == 100.0
    assert spec["ui_thread_block"]["min_samples"] == 30
    assert spec["state_switch_tiers"] == [20, 200, 1000, 5000]
    assert spec["bulk_add_tiers"] == [200, 1000, 5000]
    assert spec["progress_storm"] == {
        "signals": 40000,
        "timer_interval_ms": 10,
        "p95_gap_ms": 50.0,
        "max_gap_ms": 100.0,
    }
    assert spec["exit_confirm"]["max_close_call_ms"] == 100.0
    assert spec["real_e2e"]["max_median_regression_pct"] == 5.0
    assert "spec.md" in spec["source"]


def test_summarize_ms_reports_median_p95_max_and_n():
    from benchmarks.stats import nearest_rank_p95, summarize_ms

    samples = [float(i) for i in range(1, 31)]  # 1..30
    summary = summarize_ms(samples)
    assert summary["n"] == 30
    assert summary["median_ms"] == 15.5
    # 最近秩法：ceil(0.95 * 30) = 29 -> 排序后第 29 个（1 基）= 29.0
    assert summary["p95_ms"] == 29.0
    assert summary["max_ms"] == 30.0
    assert nearest_rank_p95([5.0, 1.0, 3.0, 2.0, 4.0]) == 5.0
    assert summarize_ms([7.0]) == {"n": 1, "median_ms": 7.0, "p95_ms": 7.0, "max_ms": 7.0}


def _tier(tracks: int, value_ms: float, *, samples: int = 30) -> dict:
    from benchmarks.stats import summarize_ms

    raw = [value_ms] * samples
    return {
        "tracks": tracks,
        "warmup": 5,
        "samples_ms": raw,
        "sample_count": len(raw),
        "summary": summarize_ms(raw),
        "row_text_mismatches": 0,
        "count_label_mismatches": 0,
        "final_queue_persisted": True,
        "persist_wait_ms": 1.0,
    }


def _bulk_run(
    index: int, *, first: float, total: float, p95: float, worst: float, accepted: int = 200
) -> dict:
    return {
        "index": index,
        "first_feedback_ms": first,
        "total_ms": total,
        "call_ms": total,
        "event_loop_gaps_ms": [p95, worst],
        "gap_sample_count": 2,
        "gap_p95_ms": p95,
        "gap_max_ms": worst,
        "progress_feedback_count": 3,
        "accepted": accepted,
        "rejected": 0,
        "order_matches": True,
        "final_total": accepted,
        "final_queue_persisted": True,
        "persist_wait_ms": 2.0,
    }


def _progress_run(index: int, *, p95: float, worst: float, signals: int = 40000) -> dict:
    return {
        "index": index,
        "signals": signals,
        "signals_emitted": signals,
        "elapsed_ms": 800.0,
        "timer_interval_ms": 10,
        "timer_samples": 50,
        "gaps_ms": [16.0] * 49 + [worst],
        "gap_p95_ms": p95,
        "gap_max_ms": worst,
    }


def _exit_run(**overrides) -> dict:
    run = {
        "index": 0,
        "close_call_ms": 1.0,
        "visible_at_return": True,
        "worker_running_at_return": True,
        "status_at_return": "正在安全退出…",
        "dialogs": [{"kind": "question", "title": "正在转换"}],
        "blocking_notice_dialogs": 0,
        "worker_cancel_called": True,
        "post_return_wait_ms": 200,
        "post_return_ticks": 18,
        "post_return_max_gap_ms": 15.0,
        "worker_released": True,
        "auto_closed": True,
        "auto_close_ms": 25.0,
        "settings_persisted": True,
    }
    run.update(overrides)
    return run


def _cancel_result(**overrides) -> dict:
    result = {
        "cancelled": True,
        "item_status": "pending",
        "item_midi_path": "",
        "item_csv_path": "",
        "ok_count": 0,
        "failed_count": 0,
        "formal_products_left": [],
        "formal_midi_left": False,
        "formal_csv_left": False,
        "all_files_left": [],
        "leftover_contents": [],
    }
    result.update(overrides)
    return result


def _deterministic_record(**overrides) -> dict:
    from benchmarks import budgets

    record = {
        "schema": 1,
        "kind": "deterministic",
        "label": "synthetic-candidate",
        "recorded_at": "2026-12-17T08:00:00Z",
        "product": {"name": "vocal2midi", "version": "3.1.2"},
        "environment": {"qt_platform": "offscreen"},
        "budgets": copy.deepcopy(budgets.SPEC_BUDGETS),
        "scenarios": {
            "state_switch": {
                "tiers": [
                    _tier(20, 1.0),
                    _tier(200, 6.0),
                    _tier(1000, 22.0),
                    _tier(5000, 30.0),
                ]
            },
            "bulk_add": {
                "tiers": [
                    {
                        "tracks": n,
                        "runs": [
                            _bulk_run(
                                i, first=5.0, total=60.0, p95=12.0, worst=20.0, accepted=n
                            )
                            for i in range(3)
                        ],
                    }
                    for n in (200, 1000, 5000)
                ]
            },
            "progress_storm": {"runs": [_progress_run(0, p95=16.5, worst=17.2)]},
            "exit_confirm": {"runs": [_exit_run()]},
            "cancellation": {"result": _cancel_result()},
        },
    }
    record.update(overrides)
    return record


def test_candidate_meeting_all_fixed_budgets_passes_evaluation():
    from benchmarks.compare import evaluate_deterministic

    evaluation = evaluate_deterministic(_deterministic_record())
    assert evaluation["passed"] is True
    assert evaluation["failed_checks"] == []
    # 每条检查都带预算值，预算来自规格而不是基线测量。
    flat = json.dumps(evaluation)
    assert '"limit"' in flat and "50.0" in flat and "100.0" in flat


def test_budget_violations_are_reported_per_check_not_clamped():
    from benchmarks.compare import evaluate_deterministic

    record = _deterministic_record()
    # 5000 首档超出 100ms 最大阻塞与 50ms p95
    record["scenarios"]["state_switch"]["tiers"][3] = _tier(5000, 138.0)
    # 1000 首加歌首反馈超过 100ms
    record["scenarios"]["bulk_add"]["tiers"][1]["runs"][0] = _bulk_run(
        0, first=243.0, total=243.0, p95=60.0, worst=243.0
    )
    # 进度洪峰最大间隔超 100ms
    record["scenarios"]["progress_storm"]["runs"] = [_progress_run(0, p95=51.0, worst=101.0)]
    # 退出确认同步阻塞 5000ms、无自动关闭、无保存
    record["scenarios"]["exit_confirm"]["runs"] = [
        _exit_run(
            close_call_ms=5000.0,
            blocking_notice_dialogs=1,
            auto_closed=False,
            auto_close_ms=None,
            settings_persisted=False,
        )
    ]
    # 取消仍残留正式 MIDI
    record["scenarios"]["cancellation"]["result"] = _cancel_result(
        formal_products_left=["batch/song_vocals.mid"], formal_midi_left=True
    )
    evaluation = evaluate_deterministic(record)
    assert evaluation["passed"] is False
    failed_names = {check["name"] for check in evaluation["failed_checks"]}
    assert "state_switch[5000].p95_ms" in failed_names
    assert "state_switch[5000].max_ms" in failed_names
    assert "bulk_add[1000].first_feedback_ms" in failed_names
    assert "bulk_add[1000].gap_max_ms" in failed_names
    assert "progress_storm[0].gap_p95_ms" in failed_names
    assert "progress_storm[0].gap_max_ms" in failed_names
    assert "exit_confirm[0].close_call_ms" in failed_names
    assert "exit_confirm[0].blocking_notice_dialogs" in failed_names
    assert "exit_confirm[0].auto_closed" in failed_names
    assert "exit_confirm[0].settings_persisted" in failed_names
    assert "cancellation.formal_products_left" in failed_names
    assert evaluation["failed_checks"][0]["actual"] is not None


def test_missing_samples_or_scenario_is_a_failure_not_a_pass():
    from benchmarks.compare import evaluate_deterministic

    record = _deterministic_record()
    record["scenarios"]["state_switch"]["tiers"][0] = _tier(20, 1.0, samples=29)
    del record["scenarios"]["cancellation"]
    evaluation = evaluate_deterministic(record)
    assert evaluation["passed"] is False
    names = {c["name"] for c in evaluation["failed_checks"]}
    assert "state_switch[20].sample_count" in names
    assert any(name.startswith("cancellation") for name in names)


def test_compare_deterministic_reports_deltas_and_fixed_budget_results():
    from benchmarks.compare import compare_records

    baseline = _deterministic_record(label="v3.1.1-baseline")
    candidate = _deterministic_record(label="v3.1.2-candidate")
    candidate["scenarios"]["state_switch"]["tiers"][0] = _tier(20, 2.5)  # +150%
    result = compare_records(baseline, candidate)
    assert result["kind"] == "deterministic"
    assert result["baseline_label"] == "v3.1.1-baseline"
    assert result["candidate_label"] == "v3.1.2-candidate"
    tier = result["scenarios"]["state_switch"]["tiers"][0]
    assert tier["tracks"] == 20
    assert tier["baseline_median_ms"] == 1.0
    assert tier["candidate_median_ms"] == 2.5
    assert tier["median_delta_pct"] == pytest.approx(150.0)
    assert result["baseline_evaluation"]["passed"] is True
    assert result["candidate_evaluation"]["passed"] is True
    assert "state_switch[20].median_ms" in result["scenarios"]["state_switch"]["tiers"][0]["metrics"]
    text = __import__("benchmarks.compare", fromlist=["format_comparison"]).format_comparison(result)
    assert "PASS" in text and "baseline" not in text.lower().splitlines()[0]


def test_e2e_compare_enforces_five_percent_median_regression_and_same_fixture():
    from benchmarks.compare import compare_records
    from benchmarks.budgets import fixed_budgets

    def e2e(label: str, durations: list[float]) -> dict:
        summary = {
            "run_count": len(durations),
            "median_ms": sorted(durations)[len(durations) // 2],
            "min_ms": min(durations),
            "max_ms": max(durations),
        }
        return {
            "schema": 1,
            "kind": "real-e2e",
            "label": label,
            "recorded_at": "2026-12-17T08:00:00Z",
            "budgets": fixed_budgets(),
            "fixture": {"sha256": "abc", "bytes": 10},
            "conversion": {
                "model": "htdemucs_ft",
                "device_requested": "auto",
                "device_resolved": "cuda",
                "params": {"quantize": "1/16"},
            },
            "runs": [
                {"index": i, "elapsed_ms": d, "ok": True, "item_status": "done", "error": ""}
                for i, d in enumerate(durations)
            ],
            "summary": summary,
        }

    baseline = e2e("v3.1.1-e2e", [1000.0, 1010.0, 990.0])
    within = e2e("candidate-within", [1040.0, 1050.0, 1030.0])  # median +4%
    over = e2e("candidate-over", [1060.0, 1070.0, 1050.0])  # median +6%
    same = compare_records(baseline, within)
    assert same["regression_pct"] == pytest.approx(4.0)
    assert same["passed"] is True
    bad = compare_records(baseline, over)
    assert bad["regression_pct"] == pytest.approx(6.0)
    assert bad["passed"] is False
    assert any(c["name"] == "median_regression_pct" and not c["passed"] for c in bad["checks"])

    other_fixture = e2e("candidate-other-audio", [1000.0, 1010.0, 990.0])
    other_fixture["fixture"]["sha256"] = "different"
    mismatch = compare_records(baseline, other_fixture)
    assert mismatch["passed"] is False
    assert any(c["name"] == "same_fixture" and not c["passed"] for c in mismatch["checks"])

    other_params = e2e("candidate-other-params", [1000.0, 1010.0, 990.0])
    other_params["conversion"]["params"]["quantize"] = "off"
    mismatch = compare_records(baseline, other_params)
    assert mismatch["passed"] is False
    assert any(c["name"] == "same_conversion" and not c["passed"] for c in mismatch["checks"])


def test_record_roundtrip_is_readable_utf8_json(tmp_path):
    from benchmarks.record import load_record, write_record

    record = _deterministic_record(label="中文标签")
    path = tmp_path / "record.json"
    write_record(record, path)
    raw = path.read_text(encoding="utf-8")
    assert "中文标签" in raw  # ensure_ascii=False，记录可读
    assert json.loads(raw) == record
    assert load_record(path) == record


# ---------------------------------------------------------------------------
# 确定性夹具：真实产品接缝 + 可控替身，不依赖真实模型/网络/GPU
# ---------------------------------------------------------------------------


def test_cancellation_fixture_uses_real_pipeline_deps_and_reports_formal_leftovers():
    from benchmarks.deterministic import run_cancellation_scenario

    result = run_cancellation_scenario()
    assert result["cancelled"] is True
    assert result["item_status"] == "pending"
    assert result["item_midi_path"] == ""
    assert result["item_csv_path"] == ""
    assert result["ok_count"] == 0
    assert result["failed_count"] == 0
    assert isinstance(result["formal_products_left"], list)
    assert isinstance(result["all_files_left"], list)
    assert isinstance(result["formal_midi_left"], bool)
    assert isinstance(result["formal_csv_left"], bool)
    if result["formal_products_left"]:
        previews = [item["preview"] for item in result["leftover_contents"]]
        assert any("MThd-fixture-formal-midi" in text for text in previews)


def test_state_switch_fixture_records_raw_samples_and_row_content(tmp_path):
    import os

    from benchmarks.deterministic import run_state_switch_scenario

    before_env = os.environ.get("V2M_DATA_DIR")
    result = run_state_switch_scenario(tiers=[20], warmup=2, samples=6, work_root=tmp_path)
    tier = result["tiers"][0]
    assert tier["tracks"] == 20
    assert tier["warmup"] == 2
    assert tier["sample_count"] == 6
    assert len(tier["samples_ms"]) == 6
    assert all(value > 0 for value in tier["samples_ms"])
    assert tier["summary"]["n"] == 6
    assert tier["summary"]["max_ms"] >= tier["summary"]["p95_ms"] >= tier["summary"]["median_ms"]
    assert tier["row_text_mismatches"] == 0
    assert tier["count_label_mismatches"] == 0
    assert tier["final_queue_persisted"] is True
    assert os.environ.get("V2M_DATA_DIR") == before_env


def test_bulk_add_fixture_records_feedback_gaps_and_order(tmp_path):
    from benchmarks.deterministic import run_bulk_add_scenario

    result = run_bulk_add_scenario(
        tiers=[20], repeats=1, timer_interval_ms=10, work_root=tmp_path
    )
    tier = result["tiers"][0]
    assert tier["tracks"] == 20
    run = tier["runs"][0]
    for key in (
        "first_feedback_ms",
        "total_ms",
        "call_ms",
        "event_loop_gaps_ms",
        "gap_sample_count",
        "gap_p95_ms",
        "gap_max_ms",
        "progress_feedback_count",
        "accepted",
        "rejected",
        "order_matches",
        "final_total",
        "final_queue_persisted",
    ):
        assert key in run, key
    assert run["accepted"] == 20
    assert run["rejected"] == 0
    assert run["final_total"] == 20
    assert run["order_matches"] is True
    assert run["final_queue_persisted"] is True
    assert run["first_feedback_ms"] > 0
    assert run["total_ms"] >= run["first_feedback_ms"] - 0.01
    assert run["gap_sample_count"] == len(run["event_loop_gaps_ms"]) >= 1
    assert run["gap_max_ms"] >= run["gap_p95_ms"]
    assert run["progress_feedback_count"] >= 1
    assert tier["summary"]["first_feedback_ms"]["n"] == 1
    assert tier["summary"]["total_ms"]["n"] == 1


def test_progress_storm_fixture_sends_exact_signals_and_summarizes_gaps(tmp_path):
    from benchmarks.deterministic import run_progress_storm_scenario

    result = run_progress_storm_scenario(
        signals=4000, repeats=1, timer_interval_ms=10, work_root=tmp_path
    )
    run = result["runs"][0]
    assert run["signals"] == 4000
    assert run["signals_emitted"] == 4000
    assert run["timer_interval_ms"] == 10
    assert run["timer_samples"] > 0
    assert len(run["gaps_ms"]) == run["timer_samples"]
    assert run["gap_max_ms"] >= run["gap_p95_ms"] > 0
    assert run["elapsed_ms"] > 0
    assert result["summary"]["gap_max_ms"]["max"] == run["gap_max_ms"]


def test_exit_fixture_uses_stubborn_fake_worker_and_stub_dialogs(tmp_path):
    from benchmarks.deterministic import run_exit_confirm_scenario

    result = run_exit_confirm_scenario(
        repeats=1,
        post_return_wait_ms=120,
        auto_close_timeout_ms=180,
        work_root=tmp_path,
    )
    run = result["runs"][0]
    for key in (
        "close_call_ms",
        "visible_at_return",
        "worker_running_at_return",
        "status_at_return",
        "dialogs",
        "blocking_notice_dialogs",
        "worker_cancel_called",
        "post_return_wait_ms",
        "post_return_ticks",
        "post_return_max_gap_ms",
        "worker_released",
        "auto_closed",
        "auto_close_ms",
        "settings_persisted",
    ):
        assert key in run, key
    assert run["worker_released"] is True
    assert run["close_call_ms"] > 0
    assert run["post_return_wait_ms"] == 120
    assert isinstance(run["dialogs"], list)
    assert isinstance(run["blocking_notice_dialogs"], int)
    assert isinstance(run["auto_closed"], bool)
    assert isinstance(run["settings_persisted"], bool)


# ---------------------------------------------------------------------------
# 真实模型端到端：仅测试纯辅助逻辑与版本化记录；普通回归不加载真实模型
# ---------------------------------------------------------------------------


def test_e2e_fixture_info_and_summary_helpers():
    from benchmarks.e2e import DEFAULT_FIXTURE, audio_fixture_info, summarize_e2e_runs

    info = audio_fixture_info(DEFAULT_FIXTURE)
    assert info["bytes"] > 100_000
    assert len(info["sha256"]) == 64
    fmt = info["format"]
    assert fmt["channels"] >= 1
    assert fmt["sample_rate_hz"] > 0
    assert 1.0 <= fmt["duration_s"] <= 20.0
    summary = summarize_e2e_runs(
        [{"elapsed_ms": 1000.0}, {"elapsed_ms": 1030.0}, {"elapsed_ms": 990.0}]
    )
    assert summary == {"run_count": 3, "median_ms": 1000.0, "min_ms": 990.0, "max_ms": 1030.0}


RECORDS_DIR = __import__("pathlib").Path(__file__).resolve().parents[1] / "benchmarks" / "records"


def test_committed_v311_deterministic_baseline_record_is_complete_and_versioned():
    import statistics

    from benchmarks.budgets import SPEC_BUDGETS
    from benchmarks.compare import evaluate_deterministic
    from benchmarks.record import load_record

    record = load_record(RECORDS_DIR / "v3.1.1-installed-windows11.json")
    assert record["schema"] == 1
    assert record["kind"] == "deterministic"
    assert record["product"]["version"] == "3.1.1"
    assert len(record["product"]["source_digest_sha256"]) == 64
    assert record["environment"]["python"]["version"] == "3.12.10"
    assert record["environment"]["pyside6"]["version"] == "6.9.3"
    assert record["environment"]["qt"]["version"] == "6.9.3"
    assert record["environment"]["qt_platform"] == "offscreen"
    assert record["installer"]["bytes"] == 11390384
    assert (
        record["installer"]["sha256"]
        == "e921e08deae8ade831289b5a61c77a2e1a4e261a9d456592860c015ab1249f21"
    )
    assert record["budgets"] == SPEC_BUDGETS
    machine = record["environment"]["machine"]
    assert "Windows 11" in machine["os_caption"]
    assert machine["cpu_physical_cores"] == 16
    assert any("RTX 5060" in gpu["name"] for gpu in machine["gpus"])

    state = record["scenarios"]["state_switch"]["tiers"]
    assert [tier["tracks"] for tier in state] == [20, 200, 1000, 5000]
    for tier in state:
        assert tier["warmup"] > 0
        assert tier["sample_count"] == len(tier["samples_ms"]) >= 30
        assert tier["summary"]["median_ms"] == pytest.approx(statistics.median(tier["samples_ms"]), abs=0.01)
        assert tier["row_text_mismatches"] == 0
        assert tier["count_label_mismatches"] == 0
        assert tier["final_queue_persisted"] is True

    bulk = record["scenarios"]["bulk_add"]["tiers"]
    assert [tier["tracks"] for tier in bulk] == [200, 1000, 5000]
    for tier in bulk:
        assert len(tier["runs"]) >= 3
        for run in tier["runs"]:
            assert run["accepted"] == tier["tracks"] and run["rejected"] == 0
            assert run["order_matches"] is True and run["final_queue_persisted"] is True
            assert run["gap_sample_count"] == len(run["event_loop_gaps_ms"]) >= 1
            assert run["progress_feedback_count"] >= 1

    storm = record["scenarios"]["progress_storm"]
    assert storm["runs"]
    for run in storm["runs"]:
        assert run["signals"] == run["signals_emitted"] == 40000
        assert run["timer_interval_ms"] == 10
        assert run["timer_samples"] == len(run["gaps_ms"]) > 0
        assert run["gap_max_ms"] >= run["gap_p95_ms"] > 0

    exit_runs = record["scenarios"]["exit_confirm"]["runs"]
    assert exit_runs
    assert exit_runs[0]["worker_released"] is True
    assert isinstance(exit_runs[0]["dialogs"], list)

    cancellation = record["scenarios"]["cancellation"]["result"]
    assert cancellation["cancelled"] is True
    assert cancellation["item_status"] == "pending"
    assert isinstance(cancellation["formal_products_left"], list)

    # 预算固定；v3.1.1 的已知缺陷在基线评估里如实显示为失败，不被回改门槛。
    evaluation = evaluate_deterministic(record)
    assert evaluation["passed"] is False
    failed_names = {check["name"] for check in evaluation["failed_checks"]}
    assert "exit_confirm[0].close_call_ms" in failed_names
    assert "cancellation.formal_products_left" in failed_names
    assert "state_switch[5000].p95_ms" in failed_names or "state_switch[5000].max_ms" in failed_names


def test_committed_v311_e2e_baseline_record_has_raw_sample_summary_and_known_defect():
    from benchmarks.budgets import SPEC_BUDGETS
    from benchmarks.compare import evaluate_e2e
    from benchmarks.e2e import DEFAULT_FIXTURE, audio_fixture_info
    from benchmarks.record import load_record

    record = load_record(RECORDS_DIR / "v3.1.1-e2e-windows11.json")
    assert record["schema"] == 1
    assert record["kind"] == "real-e2e"
    assert record["product"]["version"] == "3.1.1"
    assert record["budgets"] == SPEC_BUDGETS
    assert record["fixture"]["sha256"] == "a6df8411ec0cbd072450ab90edf8f44209c5af6abad9baba2e96c93c86508475"
    assert record["fixture"]["bytes"] == 325438
    # The historical SAPI fixture is local-only as of v3.2.0. Check actual bytes when available.
    if DEFAULT_FIXTURE.is_file():
        fixture = audio_fixture_info(DEFAULT_FIXTURE)
        assert record["fixture"]["sha256"] == fixture["sha256"]
        assert record["fixture"]["bytes"] == fixture["bytes"]
    conversion = record["conversion"]
    assert conversion["model"] == "htdemucs_ft"
    assert conversion["device_requested"] == "auto"
    assert conversion["device_resolved"] in ("cuda", "cpu")
    assert conversion["write_csv"] is True
    assert conversion["params"]["quantize"] == "1/16"

    runs = record["runs"]
    assert len(runs) == record["summary"]["run_count"] >= 5
    assert all(run["ok"] is True and run["item_status"] == "done" for run in runs)
    assert all(run["elapsed_ms"] > 0 for run in runs)
    assert all(run["products"]["midi"]["bytes"] > 0 for run in runs)
    assert all(run["products"]["csv"]["bytes"] > 0 for run in runs)
    assert record["summary"]["median_ms"] == pytest.approx(
        sorted(run["elapsed_ms"] for run in runs)[len(runs) // 2], abs=0.01
    )

    # 默认定量的既有缺陷单独记录：可复现、有调用栈证据、说明为何显式选 1/16。
    defects = record["known_defects"]
    assert len(defects) == 1
    defect = defects[0]
    assert defect["id"] == "v3.1.1-default-quantize-postprocess-nameerror"
    assert "1/16" in defect["why_e2e_uses_quantize_1_16"]
    reproduction = defect["reproduction_result"]
    assert reproduction["reproduced"] is True
    assert reproduction["exception_type"] == "NameError"
    assert "b" in reproduction["exception_message"]
    assert "transcription.py" in reproduction["traceback"] and "line 279" in reproduction["traceback"]
    evaluation = evaluate_e2e(record, record)
    assert evaluation["passed"] is True and evaluation["regression_pct"] == 0.0
