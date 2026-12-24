"""基准命令行入口：采集确定性/真实端到端记录，并按固定预算对比候选版本。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import budgets
from .compare import compare_records, evaluate_deterministic, evaluate_e2e, format_comparison
from .record import (
    build_deterministic_record,
    build_e2e_record,
    load_record,
    write_record,
)

ROOT = Path(__file__).resolve().parent.parent


def _prepare_app_src(explicit: str | None) -> Path | None:
    """在导入产品前把目标应用源码放到 sys.path 最前。"""
    if explicit:
        path = Path(explicit).resolve()
    else:
        candidate = ROOT / "src"
        path = candidate if (candidate / "vocal2midi").is_dir() else None
    if path is not None:
        text = str(path)
        if text in sys.path:
            sys.path.remove(text)
        sys.path.insert(0, text)
    return path


def _loaded_source_path() -> Path:
    import vocal2midi  # type: ignore

    return Path(vocal2midi.__file__).resolve().parent.parent


def _default_installer() -> Path | None:
    candidates = sorted(ROOT.glob("vocal2midi-V*.exe"))
    return candidates[-1] if candidates else None


def _cmd_record_deterministic(args) -> int:
    _prepare_app_src(args.app_src)
    from .deterministic import run_deterministic_suite

    scenarios = run_deterministic_suite(
        state_warmup=args.state_warmup,
        state_samples=args.state_samples,
        bulk_repeats=args.bulk_repeats,
        storm_repeats=args.storm_repeats,
        exit_repeats=args.exit_repeats,
        timer_interval_ms=args.timer_interval_ms,
    )
    app_src = _loaded_source_path()
    installer = args.installer if args.installer else _default_installer()
    notes = (
        "确定性夹具：离屏 Qt；状态切换/批量加歌/进度洪峰/退出确认不依赖真实模型、网络或 GPU；"
        "取消场景使用真实 run_batch 与真实 PipelineDeps，仅替换模型转写调用。"
        "预算门槛来自规格，不从测量值回改。"
    )
    record = build_deterministic_record(
        label=args.label,
        scenarios=scenarios,
        app_src=app_src,
        installer_path=installer,
        runtime_note=args.runtime_note,
        notes=notes,
    )
    out = write_record(record, args.out)
    evaluation = evaluate_deterministic(record)
    print(f"写入确定性基准记录：{out}")
    print(f"产品版本 {record['product']['version']} · Python {record['environment']['python']['version']} · "
          f"PySide6 {record['environment']['pyside6']['version']} · Qt {record['environment']['qt']['version']}")
    print(f"预算评估：{'PASS' if evaluation['passed'] else 'FAIL'} "
          f"（{len(evaluation['checks'])} 项检查，{len(evaluation['failed_checks'])} 项未达标；"
          "v3.1.1 已知缺陷按规格如实显示失败）")
    for check in evaluation["failed_checks"]:
        print(f"  FAIL {check['name']}: 实测 {check.get('actual')}，要求 {check.get('comparison')} {check.get('limit')}")
    return 0


def _cmd_record_e2e(args) -> int:
    _prepare_app_src(args.app_src)
    from .e2e import run_e2e_scenario

    def progress(run: dict) -> None:
        print(
            f"  第 {run['index'] + 1} 次：{run['elapsed_ms']:.1f} ms · ok={run['ok']} · 状态={run['item_status']}"
            + (f" · {run['error']}" if run.get("error") else ""),
            flush=True,
        )

    print("开始真实端到端基线（真实短音频 + 真实 htdemucs_ft + 真实 SwiftF0 + 真实写出）…", flush=True)
    scenario = run_e2e_scenario(
        audio_path=args.audio,
        runs=args.runs,
        model=args.model,
        device=args.device,
        work_root=args.work_root,
        progress=progress,
    )
    app_src = _loaded_source_path()
    installer = args.installer if args.installer else _default_installer()
    notes = (
        "真实模型端到端基线单独记录，不混入确定性夹具。每次重复都新建输出根目录与 PipelineDeps，"
        "完整执行 htdemucs_ft 分离、SwiftF0 转写与 MIDI/CSV 写出；保存原始样本摘要与每次耗时。"
        "因 v3.1.1 默认 quantize='off' 存在既有 NameError 缺陷（见 known_defects），"
        "经 lead 同意显式采用 quantize='1/16' 使完整链路成功并可测量；该缺陷不在工单 01 修复。"
    )
    record = build_e2e_record(
        label=args.label,
        app_src=app_src,
        installer_path=installer,
        runtime_note=args.runtime_note,
        fixture=scenario["fixture"],
        conversion=scenario["conversion"],
        runs=scenario["runs"],
        summary=scenario["summary"],
        known_defects=scenario["known_defects"],
        notes=notes,
    )
    out = write_record(record, args.out)
    evaluation = evaluate_e2e(record, None)
    print(f"写入端到端基准记录：{out}")
    print(f"样本 SHA-256 {record['fixture']['sha256']} · 时长 {record['fixture']['format']['duration_s']} s · "
          f"设备 {record['conversion']['device_resolved']} · 参数 quantize={record['conversion']['params']['quantize']}")
    print(f"每次耗时(ms)：{[run['elapsed_ms'] for run in record['runs']]}")
    print(f"中位 {record['summary']['median_ms']} ms · 成功 {sum(1 for r in record['runs'] if r['ok'])}/{len(record['runs'])} · "
          f"结构评估 {'PASS' if evaluation['passed'] else 'FAIL'}")
    defect = record["known_defects"][0]
    probe = defect["reproduction_result"]
    print(
        f"既有缺陷探针：{defect['id']} → reproduced={probe['reproduced']} "
        f"({probe['exception_type']}: {probe['exception_message']})"
    )
    return 0


def _cmd_compare(args) -> int:
    baseline = load_record(args.baseline)
    candidate = load_record(args.candidate)
    result = compare_records(baseline, candidate)
    print(format_comparison(result))
    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"对比结果 JSON：{target}")
    if args.strict:
        passed = result.get("passed") if result.get("kind") == "real-e2e" else (
            result.get("candidate_evaluation") or {}
        ).get("passed")
        return 0 if passed else 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="benchmarks",
        description="vocal2midi v3.1.2 基准夹具：采集确定性/真实端到端记录并按规格预算对比候选版本。",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    det = sub.add_parser("record-deterministic", help="采集确定性夹具基线记录")
    det.add_argument("--out", required=True)
    det.add_argument("--label", default="vocal2midi-deterministic")
    det.add_argument("--app-src", default=None, help="应用源码目录（含 vocal2midi 包，如 src 或 payload/app）")
    det.add_argument("--installer", default=None)
    det.add_argument("--runtime-note", default="")
    det.add_argument("--state-warmup", type=int, default=5)
    det.add_argument("--state-samples", type=int, default=30)
    det.add_argument("--bulk-repeats", type=int, default=3)
    det.add_argument("--storm-repeats", type=int, default=3)
    det.add_argument("--exit-repeats", type=int, default=1)
    det.add_argument("--timer-interval-ms", type=int, default=10)
    det.set_defaults(func=_cmd_record_deterministic)

    e2e = sub.add_parser("record-e2e", help="采集真实模型端到端基线记录")
    e2e.add_argument("--out", required=True)
    e2e.add_argument("--label", default="vocal2midi-e2e")
    e2e.add_argument("--app-src", default=None)
    e2e.add_argument("--installer", default=None)
    e2e.add_argument("--runtime-note", default="")
    e2e.add_argument("--audio", default=None, help="提供有权使用的本地音频；默认查找未随发行分发的本地 benchmarks/fixtures/e2e_short_speech.wav")
    e2e.add_argument("--runs", type=int, default=5)
    e2e.add_argument("--model", default="htdemucs_ft")
    e2e.add_argument("--device", default="auto")
    e2e.add_argument("--work-root", default=None)
    e2e.set_defaults(func=_cmd_record_e2e)

    comp = sub.add_parser("compare", help="按固定预算与同口径对比候选记录")
    comp.add_argument("baseline")
    comp.add_argument("candidate")
    comp.add_argument("--json", default=None, help="把对比结果另存为 JSON")
    comp.add_argument("--strict", action="store_true", help="候选未达全部预算时返回非零退出码")
    comp.set_defaults(func=_cmd_compare)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))
