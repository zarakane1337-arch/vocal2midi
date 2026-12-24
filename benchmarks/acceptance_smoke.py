"""v3.1.2 收口验收的真实模型冒烟（单独进程完成首次转换、重试与重开）。

在受控的 ``--work-root`` 内使用隔离的 ``V2M_DATA_DIR``、真实 Qt 主窗口、真实
BatchWorker/PipelineDeps、真实 htdemucs_ft 与 SwiftF0 运行：

1. ``initial``：坏 WAV + 有效短音频，坏曲失败后其余曲目继续，成功曲退出并保存。
2. ``retry``：把同一坏 WAV 路径替换成有效音频，重开应用，确认只重试失败曲并成功。
3. ``reopen``：再次关闭重开，确认队列顺序、状态与产物记录恢复且产物文件可核验。

每一阶段独立运行一个 Python 进程；结果写到 ``--out`` JSON，便于人工复核。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file_info(path_text: str) -> dict:
    path = Path(path_text)
    exists = path.is_file()
    return {
        "path": str(path),
        "exists": exists,
        "bytes": path.stat().st_size if exists else None,
        "sha256": _sha256(path) if exists else None,
    }


def _spin(app, duration_s: float) -> None:
    deadline = time.perf_counter() + duration_s
    while time.perf_counter() < deadline:
        app.processEvents()
        time.sleep(0.005)


def _wait_until(predicate, timeout_s: float, app, step_s: float = 0.005) -> bool:
    deadline = time.perf_counter() + timeout_s
    while time.perf_counter() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(step_s)
    return False


def _configure_paths(app_src: Path, work_root: Path) -> None:
    repo = Path(__file__).resolve().parent.parent
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["V2M_DATA_DIR"] = str(work_root / "data")
    os.environ["PYTHONIOENCODING"] = "utf-8"
    for path in (str(app_src), str(repo)):
        if path in sys.path:
            sys.path.remove(path)
        sys.path.insert(0, path)


def _queue_view(window) -> list[dict]:
    """只读取真实窗口当前队列、行文本与产物文件事实。"""
    rows: list[dict] = []
    panel = window.queue_panel
    for index, item in enumerate(window.queue.items):
        entry = panel.list.item(index)
        products = [str(path) for path in item.products]
        rows.append(
            {
                "index": index,
                "path": item.path,
                "status": item.status,
                "stem": item.stem,
                "batch_dir": item.batch_dir,
                "vocals_path": item.vocals_path,
                "midi_path": item.midi_path,
                "csv_path": item.csv_path,
                "error": item.error,
                "stage": item.stage,
                "elapsed_s": item.elapsed_s,
                "row_text": entry.text() if entry is not None else None,
                "row_tooltip": entry.toolTip() if entry is not None else None,
                "product_files": [_file_info(path) for path in products],
            }
        )
    return rows


def _settings_file_state(work_root: Path) -> dict:
    path = work_root / "data" / "settings.json"
    info = _file_info(str(path))
    if info["exists"]:
        info["parsed"] = json.loads(path.read_text(encoding="utf-8"))
    return info


def _start_window(app, app_src: Path, work_root: Path):
    from vocal2midi import __version__, paths
    from vocal2midi.core import settings as settings_mod
    from vocal2midi.ui.main_window import MainWindow

    paths.apply_runtime_env()
    settings = settings_mod.Settings.load()
    window = MainWindow(settings)
    window.show()
    app.processEvents()
    if not _wait_until(lambda: window.report is not None, 90.0, app):
        raise TimeoutError("真实环境自检没有在 90 秒内完成")
    app.processEvents()
    return window, __version__, paths


def _environment_view(window) -> dict:
    report = window.report
    return {
        "app_version": report.app_version,
        "python_version": report.python_version,
        "deps_ready": report.deps_ready,
        "missing": [label for _mod, label in report.missing],
        "ffmpeg": str(report.ffmpeg) if report.ffmpeg else None,
        "torch_version": report.torch_version,
        "cuda_version": report.cuda_version,
        "gpu_available": report.gpu_available,
        "gpu_name": report.gpu_name,
        "weights_ready": report.weights_ready,
        "weights_bytes": report.weights_bytes,
        "env_badge": window.env_badge.text(),
    }


def _click_and_wait_for_batch(app, window, timeout_s: float = 300.0) -> dict:
    from vocal2midi.core import separation

    options = window._make_options()
    worker_seen = {"value": False}
    started_at = _now()
    t0 = time.perf_counter()
    window.convert_button.click()
    app.processEvents()
    worker_seen["value"] = getattr(window, "worker", None) is not None
    deadline = time.perf_counter() + timeout_s
    finished = False
    while time.perf_counter() < deadline:
        app.processEvents()
        if window._last_result is not None and not window._worker_is_running():
            finished = True
            break
        time.sleep(0.02)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    if not finished:
        raise TimeoutError(f"真实批次在 {timeout_s} 秒内没有完成")
    _spin(app, 0.15)
    worker = getattr(window, "worker", None)
    if worker is not None:
        worker.wait(2000)
    ticket = window.flush_settings()
    if not _wait_until(ticket.done, 10.0, app):
        raise TimeoutError("批次结束后设置保存没有在 10 秒内追平")
    saved_ok = bool(ticket.result())
    _spin(app, 0.05)
    result = window._last_result
    return {
        "button_text": window.convert_button.text(),
        "button_was_enabled_before_click": True,
        "worker_created": worker_seen["value"],
        "started_at": started_at,
        "elapsed_ms": round(elapsed_ms, 3),
        "finished": finished,
        "ok_count": result.ok_count,
        "failed_count": result.failed_count,
        "attempted": result.attempted,
        "cancelled": bool(result.cancelled),
        "result_elapsed_ms": round(result.elapsed_s * 1000.0, 3),
        "status_label": window.status_label.text(),
        "result_label": window.result_label.text(),
        "count_label": window.queue_panel.count_label.text(),
        "progress_value": window.progress.value(),
        "settings_future_ok": saved_ok,
        "log_tail": window.log_view.toPlainText()[-4000:],
        "model": options.model,
        "device_requested": options.device,
        "device_resolved": separation.resolve_device(options.device),
        "write_csv": options.write_csv,
        "vocals_only": options.vocals_only,
        "overwrite": options.overwrite,
        "params": options.params.as_mapping(),
    }


def _close_cleanly(app, window) -> dict:
    """走真实 closeEvent 的异步退出、自动保存与关闭；再等待保存线程退出。"""
    phase_before = window._exit_phase
    worker = getattr(window, "worker", None)
    worker_running_before = window._worker_is_running()
    window.close()
    app.processEvents()
    closed = _wait_until(
        lambda: window._exit_phase == "closing" and not window.isVisible(),
        15.0,
        app,
    )
    ticket = window.flush_settings()
    flushed = _wait_until(ticket.done, 10.0, app)
    writer = getattr(window, "_settings_writer", None)
    writer_stopped = True
    if writer is not None and hasattr(writer, "shutdown"):
        writer_stopped = bool(writer.shutdown(timeout=5.0))
    if worker is not None:
        worker.wait(2000)
    result = {
        "phase_before": phase_before,
        "worker_running_before": worker_running_before,
        "auto_closed_via_async_exit": closed,
        "exit_phase_after": window._exit_phase,
        "visible_after": window.isVisible(),
        "flush_done": flushed,
        "settings_future_ok": bool(ticket.result()) if ticket.done() else False,
        "writer_thread_stopped": writer_stopped,
    }
    window.deleteLater()
    app.processEvents()
    return result


def _base_record(stage: str, app_src: Path, work_root: Path) -> dict:
    return {
        "stage": stage,
        "recorded_at": _now(),
        "work_root": str(work_root),
        "app_src": str(app_src),
        "python_executable": sys.executable,
        "python_version": sys.version.split()[0],
        "pid": os.getpid(),
    }


def run_initial(app_src: Path, work_root: Path, fixture: Path) -> dict:
    from PySide6 import __version__ as pyside_version
    from PySide6.QtCore import qVersion

    from benchmarks.qt_fixture import ensure_app

    if work_root.exists() and any(work_root.iterdir()):
        raise FileExistsError(f"initial 阶段要求全新的空目录：{work_root}")
    inputs = work_root / "inputs"
    output = work_root / "output"
    data = work_root / "data"
    for directory in (inputs, output, data):
        directory.mkdir(parents=True, exist_ok=True)

    good = inputs / "good_track.wav"
    bad = inputs / "bad_track.wav"
    shutil.copyfile(fixture, good)
    bad_payload = (
        b"NOT_A_VALID_RIFF_WAVE! Deliberately corrupt WAV for the failure-isolation smoke.\n"
    )
    bad.write_bytes(bad_payload)

    app = ensure_app()
    from vocal2midi import __version__, paths
    from vocal2midi.core import settings as settings_mod
    from vocal2midi.core.queue import Queue

    data_dir_before = os.environ.get("V2M_DATA_DIR")
    os.environ["V2M_DATA_DIR"] = str(data)
    try:
        settings = settings_mod.Settings(
            output_dir=str(output),
            model="htdemucs_ft",
            device="auto",
            vocals_only=False,
            overwrite=False,
            write_csv=True,
            params={"quantize": "1/16"},
            custom_params="",
        )
        queue = Queue()
        accepted, rejected = queue.add_paths([str(bad), str(good)])
        if len(accepted) != 2 or rejected:
            raise RuntimeError(f"测试输入入队失败：accepted={len(accepted)} rejected={rejected}")
        settings.queue = queue.to_dicts()
        settings.save()
        window, version, _paths = _start_window(app, app_src, work_root)
        env = _environment_view(window)
        if version != "3.1.2" or not Path(sys.modules["vocal2midi"].__file__).resolve().is_relative_to(app_src):
            raise RuntimeError("加载到的不是候选 3.1.2 源码")
        if not window.convert_button.isEnabled():
            raise RuntimeError("开始转换按钮不可用")
        batch = _click_and_wait_for_batch(app, window)
        queue_rows = _queue_view(window)
        exit_info = _close_cleanly(app, window)
        persisted = _settings_file_state(work_root)

        if batch["ok_count"] != 1 or batch["failed_count"] != 1 or batch["attempted"] != 2:
            raise RuntimeError(f"首次批次数量不符：{batch}")
        if queue_rows[0]["status"] != "failed" or queue_rows[1]["status"] != "done":
            raise RuntimeError("首次批次状态不符")
        if not queue_rows[0]["error"] or queue_rows[0]["product_files"]:
            raise RuntimeError("失败曲目应带失败原因且没有登记正式产物")
        if len(queue_rows[1]["product_files"]) != 3 or not all(
            info["exists"] for info in queue_rows[1]["product_files"]
        ):
            raise RuntimeError("成功曲目应有三份存在的人声轨/MIDI/CSV")
        if not exit_info["auto_closed_via_async_exit"]:
            raise RuntimeError("空闲窗口未通过异步收尾自动关闭")
        leftover = sorted(
            str(path.relative_to(output))
            for path in output.rglob("bad_track*")
            if path.is_file()
        )
        if leftover:
            raise RuntimeError(f"坏曲目不应留下正式产物：{leftover}")

        return {
            **_base_record("initial", app_src, work_root),
            "pyside6_version": pyside_version,
            "qt_version": qVersion(),
            "app_version": version,
            "app_module": str(Path(sys.modules["vocal2midi"].__file__).resolve()),
            "settings_path": str(paths.settings_file()),
            "inputs": {
                "valid_fixture_source": str(fixture),
                "good_track": {"path": str(good), "bytes": good.stat().st_size, "sha256": _sha256(good)},
                "bad_track": {
                    "path": str(bad),
                    "bytes": len(bad_payload),
                    "sha256": _sha256(bad),
                    "content": bad_payload.decode("ascii").strip(),
                },
                "initial_queue_order": [str(bad), str(good)],
                "accepted": len(accepted),
                "rejected": rejected,
            },
            "environment": env,
            "batch": batch,
            "queue_after_batch": queue_rows,
            "bad_track_output_leftovers": leftover,
            "exit": exit_info,
            "persisted_settings": persisted,
        }
    finally:
        if data_dir_before is None:
            os.environ.pop("V2M_DATA_DIR", None)
        else:
            os.environ["V2M_DATA_DIR"] = data_dir_before


def run_retry(app_src: Path, work_root: Path, fixture: Path) -> dict:
    from benchmarks.qt_fixture import ensure_app
    from vocal2midi.core.settings import Settings
    from vocal2midi.core import settings as settings_mod

    data = work_root / "data"
    inputs = work_root / "inputs"
    bad = inputs / "bad_track.wav"
    good = inputs / "good_track.wav"
    if not bad.is_file() or not good.is_file():
        raise FileNotFoundError("retry 阶段需要先完成 initial")
    before_replace = _file_info(str(bad))
    valid_bytes = fixture.read_bytes()
    shutil.copyfile(fixture, bad)
    replacement = {
        "path": str(bad),
        "replaced_bad_file": before_replace,
        "new_file": _file_info(str(bad)),
        "valid_fixture_source": str(fixture),
        "valid_fixture_sha256": hashlib.sha256(valid_bytes).hexdigest(),
    }
    if replacement["new_file"]["sha256"] != replacement["valid_fixture_sha256"]:
        raise RuntimeError("替换失败：bad_track.wav 与有效样本字节不一致")

    data_dir_before = os.environ.get("V2M_DATA_DIR")
    os.environ["V2M_DATA_DIR"] = str(data)
    try:
        app = ensure_app()
        window, version, paths = _start_window(app, app_src, work_root)
        env = _environment_view(window)
        restored_before = _queue_view(window)
        count_before_retry = window.queue_panel.count_label.text()
        persisted_before = _settings_file_state(work_root)
        pending_before = [str(item.path) for item in window.queue.pending_items()]
        if [row["status"] for row in restored_before] != ["failed", "done"]:
            raise RuntimeError("重开后未恢复失败/完成状态")
        if pending_before != [str(bad)]:
            raise RuntimeError(f"重开后待重试集合应只有坏曲：{pending_before}")
        if not window.convert_button.isEnabled():
            raise RuntimeError("重试按钮不可用")
        batch = _click_and_wait_for_batch(app, window)
        after = _queue_view(window)
        exit_info = _close_cleanly(app, window)
        persisted_after = _settings_file_state(work_root)
        if batch["ok_count"] != 1 or batch["failed_count"] != 0 or batch["attempted"] != 1:
            raise RuntimeError(f"重试批次数量不符：{batch}")
        if [row["status"] for row in after] != ["done", "done"]:
            raise RuntimeError("重试后应两曲均完成")
        for row in after:
            if len(row["product_files"]) != 3 or not all(p["exists"] for p in row["product_files"]):
                raise RuntimeError("重试后曲目产物记录不完整")
        if after[1]["product_files"] != restored_before[1]["product_files"]:
            raise RuntimeError("重试失败曲不应改动已完成曲的产物")
        return {
            **_base_record("retry", app_src, work_root),
            "app_version": version,
            "app_module": str(Path(sys.modules["vocal2midi"].__file__).resolve()),
            "settings_path": str(paths.settings_file()),
            "replacement": replacement,
            "environment": env,
            "restored_before_retry": {
                "queue": restored_before,
                "count_label": count_before_retry,
                "pending_paths": pending_before,
                "persisted_settings": persisted_before,
            },
            "batch": batch,
            "queue_after_retry": after,
            "exit": exit_info,
            "persisted_settings": persisted_after,
        }
    finally:
        if data_dir_before is None:
            os.environ.pop("V2M_DATA_DIR", None)
        else:
            os.environ["V2M_DATA_DIR"] = data_dir_before


def run_reopen(app_src: Path, work_root: Path, fixture: Path) -> dict:  # noqa: ARG001
    from benchmarks.qt_fixture import ensure_app

    data = work_root / "data"
    data_dir_before = os.environ.get("V2M_DATA_DIR")
    os.environ["V2M_DATA_DIR"] = str(data)
    try:
        app = ensure_app()
        window, version, paths = _start_window(app, app_src, work_root)
        # 让 QTimer.singleShot(0, _verify_products_on_start) 在真实启动路径执行。
        _spin(app, 0.3)
        env = _environment_view(window)
        restored = _queue_view(window)
        count_label = window.queue_panel.count_label.text()
        persisted_before = _settings_file_state(work_root)
        persisted_queue = [
            {
                "path": entry.get("path"),
                "status": entry.get("status"),
                "vocals_path": entry.get("vocals_path"),
                "midi_path": entry.get("midi_path"),
                "csv_path": entry.get("csv_path"),
                "error": entry.get("error"),
            }
            for entry in (persisted_before.get("parsed") or {}).get("queue", [])
        ]
        exit_info = _close_cleanly(app, window)
        if [row["status"] for row in restored] != ["done", "done"]:
            raise RuntimeError("再次重开后应恢复两首均完成")
        if [row["path"] for row in restored] != [str(work_root / "inputs" / "bad_track.wav"), str(work_root / "inputs" / "good_track.wav")]:
            raise RuntimeError("再次重开后队列顺序不符")
        for row in restored:
            if not row["product_files"] or not all(p["exists"] for p in row["product_files"]):
                raise RuntimeError("再次重开后产物文件缺失")
            if not row["vocals_path"] or not row["midi_path"] or not row["csv_path"]:
                raise RuntimeError("再次重开后产物记录缺失")
        if "完成 2" not in count_label:
            raise RuntimeError(f"重开后汇总计数不符：{count_label}")
        return {
            **_base_record("reopen", app_src, work_root),
            "app_version": version,
            "app_module": str(Path(sys.modules["vocal2midi"].__file__).resolve()),
            "settings_path": str(paths.settings_file()),
            "environment": env,
            "restored_queue": restored,
            "count_label": count_label,
            "persisted_queue_summary": persisted_queue,
            "exit": exit_info,
        }
    finally:
        if data_dir_before is None:
            os.environ.pop("V2M_DATA_DIR", None)
        else:
            os.environ["V2M_DATA_DIR"] = data_dir_before


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("initial", "retry", "reopen"))
    parser.add_argument("--app-src", required=True)
    parser.add_argument("--work-root", required=True)
    parser.add_argument("--fixture", default=None, help="有权使用的本地样本（历史默认样本不随 v3.2.0 分发）")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    repo = Path(__file__).resolve().parent.parent
    fixture = Path(args.fixture).resolve() if args.fixture else repo / "benchmarks" / "fixtures" / "e2e_short_speech.wav"
    if not fixture.is_file():
        parser.error("历史音频夹具不随 v3.2.0 分发；请通过 --fixture 指定有权使用的本地样本")
    app_src = Path(args.app_src).resolve()
    work_root = Path(args.work_root).resolve()
    _configure_paths(app_src, work_root)

    actions = {"initial": run_initial, "retry": run_retry, "reopen": run_reopen}
    result = actions[args.stage](app_src, work_root, fixture)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"WROTE {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
