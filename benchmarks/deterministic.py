"""确定性基准场景：真实产品接缝 + 可控替身，不依赖真实模型/网络/GPU。"""

from __future__ import annotations

import contextlib
import gc
import json
import shutil
import tempfile
import threading
import time
from pathlib import Path

from . import budgets
from .qt_fixture import (
    RunningWorkerStub,
    ensure_app,
    finish_window_persistence,
    isolated_data_dir,
    product_window_boundaries,
    stub_message_box,
    wait_for_persisted_queue,
    wait_until,
)
from .record import sha256_file
from .stats import summarize_ms


@contextlib.contextmanager
def _work_dir(work_root, label: str):
    base = Path(work_root) if work_root is not None else Path(tempfile.gettempdir())
    base.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix=f"v2m-bench-{label}-", dir=str(base)))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


# ---------------------------------------------------------------------------
# 取消残留：真实 run_batch + 真实 PipelineDeps + 可控模型替身
# ---------------------------------------------------------------------------


CANCELLATION_DESCRIPTION = (
    "真实 run_batch 与真实 PipelineDeps（不替换批次、命名、写出与提交逻辑）；"
    "仅把 transcription.transcribe_file 替换为写出目标 .mid 后立即置取消事件并返回的假模型，"
    "用真实临时文件系统观察取消生效后是否留下正式命名的 MIDI/CSV。"
)


def run_cancellation_scenario(*, work_root=None) -> dict:
    from unittest.mock import patch

    from vocal2midi.core import names, transcription
    from vocal2midi.core.batch import BatchOptions, PipelineDeps, run_batch
    from vocal2midi.core.queue import QueueItem

    with _work_dir(work_root, "cancel") as root:
        audio = root / "song.wav"
        audio.write_bytes(b"fixture-audio-input-not-decoded")
        out = root / "out"
        out.mkdir(parents=True, exist_ok=True)
        cancel = threading.Event()
        fake_midi = b"MThd-fixture-formal-midi"
        calls: list[str] = []

        def fake_transcribe(vocals_path, out_mid, params=None):  # noqa: ARG001
            target = Path(out_mid)
            calls.append(str(target))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(fake_midi)
            # 模型已把内容写到交给它的目标，随后用户取消在回调返回前生效。
            cancel.set()
            return target, [(0.0, 0.5, 60.0, 0.8, [])]

        item = QueueItem(path=str(audio))
        options = BatchOptions(out_dir=out, vocals_only=True, write_csv=True)
        with patch.object(transcription, "transcribe_file", fake_transcribe):
            result = run_batch([item], options, deps=PipelineDeps(), cancel_event=cancel)

        # 正式产物：批次为这首曲目钉下的最终 MIDI/CSV 路径；兼容未保留 batch_dir 的实现，
        # 还扫描输出目录里正式命名的 *_vocals.mid / *_vocals_notes.csv。
        formal_paths: set[Path] = set()
        if item.batch_dir and item.stem:
            batch_dir = Path(item.batch_dir)
            formal_paths.add(names.midi_file(batch_dir, item.stem))
            formal_paths.add(names.csv_file(batch_dir, item.stem))
        for candidate in out.rglob("*"):
            if not candidate.is_file():
                continue
            if candidate.name.endswith(names.MIDI_SUFFIX) or candidate.name.endswith(names.CSV_SUFFIX):
                formal_paths.add(candidate)
        formal_existing = sorted(p for p in formal_paths if p.is_file())
        all_existing = sorted(p for p in out.rglob("*") if p.is_file())

        def rel(path: Path) -> str:
            try:
                return path.relative_to(out).as_posix()
            except ValueError:
                return str(path)

        leftover_contents = []
        for path in formal_existing:
            leftover_contents.append(
                {
                    "path": rel(path),
                    "bytes": path.stat().st_size,
                    "sha256": sha256_file(path),
                    "preview": path.read_bytes()[:200].decode("utf-8", "replace"),
                }
            )

        formal_products_left = [rel(p) for p in formal_existing]
        return {
            "description": CANCELLATION_DESCRIPTION,
            "cancelled": bool(result.cancelled),
            "item_status": item.track_status.value,
            "item_midi_path": item.midi_path,
            "item_csv_path": item.csv_path,
            "item_batch_dir": (
                Path(item.batch_dir).relative_to(out).as_posix()
                if item.batch_dir and str(Path(item.batch_dir)).startswith(str(out))
                else item.batch_dir
            ),
            "item_stem": item.stem,
            "ok_count": result.ok_count,
            "failed_count": result.failed_count,
            "duration_ms": round(result.elapsed_s * 1000.0, 3),
            "model_call_count": len(calls),
            "model_call_targets": [rel(Path(p)) if str(p).startswith(str(out)) else str(p) for p in calls],
            "formal_products_left": formal_products_left,
            "formal_midi_left": any(p.suffix.lower() == ".mid" for p in formal_existing),
            "formal_csv_left": any(p.suffix.lower() == ".csv" for p in formal_existing),
            "all_files_left": [rel(p) for p in all_existing],
            "leftover_contents": leftover_contents,
        }


# ---------------------------------------------------------------------------
# 状态切换：真实 MainWindow + QueuePanel，离屏 Qt
# ---------------------------------------------------------------------------


STATE_SWITCH_DESCRIPTION = (
    "真实 MainWindow 与 QueuePanel，离屏 Qt；每档队列规模 N 从空队列设置构造窗口。"
    "预热后逐个样本用 QueueItem 的公开状态迁移改一首曲目（运行中/完成带用时/失败带阶段与原因/待转换），"
    "调用产品的曲目变更处理并推进事件循环；计时包含界面刷新与同步/触发的保存工作。"
    "行文本、计数标签在计时区外核对；最后等待最新队列落入设置文件。"
)


def _state_row_expected(TrackStatus, item, kind: int, root: Path, idx: int) -> tuple[str, ...]:
    if kind == 0:
        item.mark_running()
        return (TrackStatus.RUNNING.marker, item.display_name)
    if kind == 1:
        item.mark_done(
            vocals_path=str(root / f"state-{idx}_vocals.wav"),
            midi_path=str(root / f"state-{idx}_vocals.mid"),
            csv_path=str(root / f"state-{idx}_vocals_notes.csv"),
            elapsed_s=75.4,
        )
        return (TrackStatus.DONE.marker, item.display_name, "用时 1:15")
    if kind == 2:
        item.mark_failed("转写失败：确定性夹具")
        item.stage = "transcribe"
        return (
            TrackStatus.FAILED.marker,
            item.display_name,
            "停在转写",
            "转写失败：确定性夹具",
        )
    item.mark_pending()
    return (TrackStatus.PENDING.marker, item.display_name)


def run_state_switch_scenario(
    *,
    tiers: list[int] | None = None,
    warmup: int = 5,
    samples: int = 30,
    work_root=None,
) -> dict:
    tiers = list(tiers) if tiers is not None else list(budgets.SPEC_BUDGETS["state_switch_tiers"])
    app = ensure_app()
    from vocal2midi.core.pacing import format_duration
    from vocal2midi.core.queue import QueueItem, TrackStatus
    from vocal2midi.core.settings import Settings

    assert format_duration(75.4) == "1:15"
    rows = []
    with _work_dir(work_root, "state") as root, product_window_boundaries() as MainWindow:
        for count in tiers:
            gc.collect()
            with isolated_data_dir(root / f"data-{count}") as data_dir:
                entries = [
                    QueueItem(path=str(root / f"track-{count}-{i:05d}.mp3")).to_dict()
                    for i in range(count)
                ]
                window = MainWindow(Settings(queue=entries))
                app.processEvents()
                panel = window.queue_panel
                samples_ms: list[float] = []
                row_mismatches = 0
                count_mismatches = 0

                def verify(idx: int, expected: tuple[str, ...]) -> None:
                    nonlocal row_mismatches, count_mismatches
                    entry = panel.list.item(idx)
                    text = entry.text() if entry is not None else ""
                    if not all(token in text for token in expected):
                        row_mismatches += 1
                    label = panel.count_label.text()
                    counts = window.queue.counts()
                    ok = label.startswith(f"共 {count} 首")
                    for status in TrackStatus:
                        tally = counts[status.value]
                        if tally and f"{status.label} {tally}" not in label:
                            ok = False
                    if not ok:
                        count_mismatches += 1

                total_steps = warmup + samples
                for step in range(total_steps):
                    if step == warmup:
                        # 预热结束、正式记录前清掉夹具对象垃圾，避免上一轮临时对象左右首样本。
                        gc.collect()
                    idx = step % count
                    kind = idx % 4
                    item = window.queue.items[idx]
                    expected = _state_row_expected(TrackStatus, item, kind, root, idx)
                    t0 = time.perf_counter()
                    window._on_track_changed(item)
                    app.processEvents()
                    elapsed = (time.perf_counter() - t0) * 1000.0
                    if step >= warmup:
                        samples_ms.append(round(elapsed, 3))
                        verify(idx, expected)

                settings_path = data_dir / "settings.json"
                persisted, wait_ms = wait_for_persisted_queue(
                    settings_path, window.queue.to_dicts(), timeout_ms=3000.0
                )
                rows.append(
                    {
                        "tracks": count,
                        "warmup": warmup,
                        "samples_ms": samples_ms,
                        "sample_count": len(samples_ms),
                        "summary": summarize_ms(samples_ms),
                        "row_text_mismatches": row_mismatches,
                        "count_label_mismatches": count_mismatches,
                        "final_queue_persisted": bool(persisted),
                        "persist_wait_ms": round(wait_ms, 3),
                    }
                )
                window.worker = None
                window.close()
                finish_window_persistence(window, app)
                window.deleteLater()
                app.processEvents()
    return {"description": STATE_SWITCH_DESCRIPTION, "tiers": rows}


# ---------------------------------------------------------------------------
# 批量加歌：跑批锁定状态下一次加入 N 首
# ---------------------------------------------------------------------------


BULK_ADD_DESCRIPTION = (
    "真实 MainWindow 处于跑批状态（_set_running(True) 且注入可控假 worker），"
    "对空队列调用一次 QueuePanel.add_paths 加入 N 个真实存在的音频路径；"
    "10ms PreciseTimer 观察事件循环间隔与可见反馈（状态行/计数标签/列表行数/队列总数/进度条变化）。"
    "首反馈为触发后首次观察到可见反馈的时间；总耗时到全部路径被接受并反映到列表为止。"
)


def _measure_bulk_add(window, paths: list[str], interval_ms: int, timeout_ms: float, settings_path: Path) -> dict:
    from PySide6.QtCore import QEventLoop, QTimer, Qt

    app = ensure_app()
    panel = window.queue_panel
    expected = len(paths)
    rejected: list[list] = []
    state: dict = {
        "t0": None,
        "call_ms": None,
        "done": False,
        "timed_out": False,
        "completed_at": None,
        "error": None,
        "gaps": [],
        "last_gap": None,
        "first_feedback_ms": None,
        "progress_updates": 0,
        "last_sig": None,
    }

    def signature():
        return (
            panel.count_label.text(),
            window.status_label.text(),
            panel.list.count(),
            window.queue.total,
            window.progress.value(),
        )

    loop = QEventLoop()
    timer = QTimer()
    timer.setTimerType(Qt.TimerType.PreciseTimer)
    timer.setInterval(int(interval_ms))

    def on_tick() -> None:
        now = time.perf_counter()
        if state["last_gap"] is not None:
            state["gaps"].append((now - state["last_gap"]) * 1000.0)
        state["last_gap"] = now
        sig = signature()
        if sig != state["last_sig"]:
            state["progress_updates"] += 1
            state["last_sig"] = sig
            if state["first_feedback_ms"] is None and state["t0"] is not None:
                state["first_feedback_ms"] = (now - state["t0"]) * 1000.0

    timer.timeout.connect(on_tick)

    def check_complete() -> bool:
        if state["error"] is not None:
            return True
        accounted = window.queue.total + sum(len(batch) for batch in rejected)
        return accounted == expected and panel.list.count() == window.queue.total

    def finish() -> None:
        if state["done"]:
            return
        state["done"] = True
        state["completed_at"] = time.perf_counter()
        if not state["gaps"] and state["t0"] is not None:
            # 操作在第一次定时器滴答之前完成/阻塞：整段就是一次事件循环间隔。
            state["gaps"].append(max(0.0, (state["completed_at"] - state["t0"]) * 1000.0))
        timer.stop()
        loop.quit()

    def on_rejected(batch) -> None:
        rejected.append(list(batch))

    def trigger() -> None:
        state["t0"] = time.perf_counter()
        state["last_gap"] = state["t0"]
        state["last_sig"] = signature()
        timer.start()
        try:
            panel.add_paths(list(paths))
        except Exception as exc:  # noqa: BLE001 - 场景要把产品异常记成结果而不是崩掉
            state["error"] = f"{type(exc).__name__}: {exc}"
        state["call_ms"] = (time.perf_counter() - state["t0"]) * 1000.0
        sig = signature()
        if sig != state["last_sig"]:
            state["progress_updates"] += 1
            state["last_sig"] = sig
            if state["first_feedback_ms"] is None:
                state["first_feedback_ms"] = state["call_ms"]
        if check_complete():
            finish()

    def on_timeout() -> None:
        state["timed_out"] = True
        if check_complete():
            finish()
            return
        state["error"] = state["error"] or "bulk add timeout"
        finish()

    def poll() -> None:
        if check_complete():
            finish()

    panel.rejected.connect(on_rejected)
    poll_timer = QTimer()
    poll_timer.setInterval(1)
    poll_timer.timeout.connect(poll)
    poll_timer.start()
    QTimer.singleShot(0, trigger)
    QTimer.singleShot(int(timeout_ms), on_timeout)
    loop.exec()
    poll_timer.stop()
    timer.stop()
    if not state["done"]:
        finish()
    panel.rejected.disconnect(on_rejected)

    completed_at = state["completed_at"] or time.perf_counter()
    t0 = state["t0"] or completed_at
    total_ms = (completed_at - t0) * 1000.0
    gaps_ms = [round(value, 3) for value in state["gaps"]]
    gap_summary = summarize_ms(gaps_ms)
    first_feedback = state["first_feedback_ms"]
    if first_feedback is None:
        first_feedback = total_ms
    accepted = window.queue.total
    rejected_count = sum(len(batch) for batch in rejected)
    expected_order = [str(Path(p).resolve()) for p in paths]
    order_matches = [item.path for item in window.queue.items] == expected_order
    persisted, wait_ms = wait_for_persisted_queue(
        settings_path, window.queue.to_dicts(), timeout_ms=3000.0
    )
    return {
        "first_feedback_ms": round(first_feedback, 3),
        "total_ms": round(total_ms, 3),
        "call_ms": round(state["call_ms"] if state["call_ms"] is not None else total_ms, 3),
        "event_loop_gaps_ms": gaps_ms,
        "gap_sample_count": len(gaps_ms),
        "gap_p95_ms": gap_summary["p95_ms"],
        "gap_max_ms": gap_summary["max_ms"],
        "progress_feedback_count": state["progress_updates"],
        "accepted": accepted,
        "rejected": rejected_count,
        "rejected_reasons": [reason for batch in rejected for _path, reason in batch],
        "order_matches": order_matches,
        "final_total": window.queue.total,
        "final_queue_persisted": bool(persisted),
        "persist_wait_ms": round(wait_ms, 3),
        "timed_out": state["timed_out"],
        "error": state["error"],
    }


def run_bulk_add_scenario(
    *,
    tiers: list[int] | None = None,
    repeats: int = 3,
    timer_interval_ms: int = 10,
    timeout_ms: float = 60000.0,
    work_root=None,
) -> dict:
    tiers = list(tiers) if tiers is not None else list(budgets.SPEC_BUDGETS["bulk_add_tiers"])
    app = ensure_app()
    from vocal2midi.core.settings import Settings

    rows = []
    with _work_dir(work_root, "bulk") as root, product_window_boundaries() as MainWindow:
        for count in tiers:
            input_dir = root / f"inputs-{count}"
            input_dir.mkdir(parents=True, exist_ok=True)
            paths: list[str] = []
            for i in range(count):
                path = input_dir / f"import-{count}-{i:05d}.mp3"
                path.write_bytes(b"x")
                paths.append(str(path.resolve()))
            runs = []
            for repeat in range(repeats):
                gc.collect()
                with isolated_data_dir(root / f"data-{count}-{repeat}") as data_dir:
                    window = MainWindow(Settings())
                    window.worker = RunningWorkerStub()
                    window._set_running(True)
                    run = _measure_bulk_add(
                        window, paths, timer_interval_ms, timeout_ms, data_dir / "settings.json"
                    )
                    run["index"] = repeat
                    runs.append(run)
                    window.worker = None
                    window._set_running(False)
                    window.close()
                    finish_window_persistence(window, app)
                    window.deleteLater()
                    app.processEvents()
            summary = {
                "first_feedback_ms": summarize_ms([r["first_feedback_ms"] for r in runs]),
                "total_ms": summarize_ms([r["total_ms"] for r in runs]),
                "gap_p95_ms": summarize_ms([r["gap_p95_ms"] for r in runs]),
                "gap_max_ms": summarize_ms([r["gap_max_ms"] for r in runs]),
                "progress_feedback_count": {
                    "n": len(runs),
                    "min": min(r["progress_feedback_count"] for r in runs),
                    "max": max(r["progress_feedback_count"] for r in runs),
                },
            }
            rows.append({"tracks": count, "runs": runs, "summary": summary})
    return {"description": BULK_ADD_DESCRIPTION, "tiers": rows}


# ---------------------------------------------------------------------------
# 高频进度信号洪峰
# ---------------------------------------------------------------------------


PROGRESS_STORM_DESCRIPTION = (
    "真实 MainWindow 进入跑曲目状态（心跳/状态行在跑），由一个 QThread 连续向界面线程发送"
    " 40,000 个进度信号（20,000 次 progress + 20,000 次 trackProgress）；"
    "10ms PreciseTimer 采样事件循环间隔，统计 p95 与最大间隔。"
)


def run_progress_storm_scenario(
    *,
    signals: int | None = None,
    repeats: int = 3,
    timer_interval_ms: int = 10,
    warmup_signals: int | None = None,
    work_root=None,
) -> dict:
    total_signals = int(signals if signals is not None else budgets.SPEC_BUDGETS["progress_storm"]["signals"])
    if total_signals <= 0 or total_signals % 2:
        raise ValueError("signals 必须是正偶数（progress 与 trackProgress 成对发送）")
    if warmup_signals is None:
        warmup_signals = min(4000, total_signals)
    warmup_signals = max(0, int(warmup_signals) // 2 * 2)
    app = ensure_app()
    from PySide6.QtCore import QEventLoop, QObject, QThread, QTimer, Qt, Signal, Slot
    from vocal2midi.core.queue import QueueItem
    from vocal2midi.core.settings import Settings

    class Burst(QThread):
        progress = Signal(float, str)
        trackProgress = Signal(int, int, float, str)
        deliveredAll = Signal()

        def __init__(self, pair_count: int) -> None:
            super().__init__()
            self.pair_count = pair_count
            self.emitted = 0

        def run(self) -> None:
            for i in range(self.pair_count):
                fraction = (i % 1000) / 1000.0
                self.progress.emit(fraction, "stress")
                self.trackProgress.emit(0, 1, fraction, "stress")
                self.emitted += 2
            self.deliveredAll.emit()

    class Gate(QObject):
        """统一接收本线程发出的全部进度事件，并在最后一个事件后才让事件循环退出。

        所有信号都排队到同一个界面线程对象；同一发送线程到同一接收者的排队事件
        保持发出顺序，因此 deliveredAll 一定在全部 progress/trackProgress 之后处理。
        """

        def __init__(self, window, loop) -> None:
            super().__init__()
            self.window = window
            self.loop = loop
            self.count = 0

        @Slot(float, str)
        def on_progress(self, fraction: float, text: str) -> None:
            self.window._on_progress(fraction, text)
            self.count += 1

        @Slot(int, int, float, str)
        def on_track(self, index: int, total: int, fraction: float, text: str) -> None:
            self.window._on_track_progress(index, total, fraction, text)
            self.count += 1

        @Slot()
        def on_all_delivered(self) -> None:
            self.loop.quit()

    runs = []
    with _work_dir(work_root, "storm") as root, product_window_boundaries() as MainWindow:
        plan: list[tuple[str, int, int | None]] = []
        if warmup_signals > 0:
            plan.append(("warmup", warmup_signals, None))
        plan.extend(("measured", total_signals, repeat) for repeat in range(repeats))
        for slot, (phase, burst_signals, repeat) in enumerate(plan):
            gc.collect()
            pairs = burst_signals // 2
            with isolated_data_dir(root / f"data-{slot}"):
                item = QueueItem(path=str(root / "stress.mp3"))
                window = MainWindow(Settings(queue=[item.to_dict()]))
                window.worker = RunningWorkerStub()
                window._set_running(True)
                running_item = window.queue.items[0]
                running_item.mark_running()
                window._on_track_changed(running_item)
                worker = Burst(pairs)
                loop = QEventLoop()
                gate = Gate(window, loop)
                worker.progress.connect(gate.on_progress)
                worker.trackProgress.connect(gate.on_track)
                worker.deliveredAll.connect(gate.on_all_delivered)

                gaps: list[float] = []
                last = [time.perf_counter()]
                timer = QTimer()
                timer.setTimerType(Qt.TimerType.PreciseTimer)
                timer.setInterval(int(timer_interval_ms))

                def sample() -> None:
                    now = time.perf_counter()
                    gaps.append((now - last[0]) * 1000.0)
                    last[0] = now

                timer.timeout.connect(sample)
                window._pacer.reset()
                window._pacer.begin_track(time.monotonic())
                gc.collect()
                timer.start()
                t0 = time.perf_counter()
                worker.start()
                loop.exec()
                worker.wait(5000)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                timer.stop()
                app.processEvents()
                gaps_rounded = [round(value, 3) for value in gaps]
                gap_summary = summarize_ms(gaps_rounded)
                if phase == "measured":
                    runs.append(
                        {
                            "index": int(repeat),
                            "signals": burst_signals,
                            "emitted_pairs": pairs,
                            "signals_emitted": int(worker.emitted),
                            "signals_delivered": int(gate.count),
                            "elapsed_ms": round(elapsed_ms, 3),
                            "timer_interval_ms": int(timer_interval_ms),
                            "timer_samples": len(gaps_rounded),
                            "gaps_ms": gaps_rounded,
                            "gap_p95_ms": gap_summary["p95_ms"],
                            "gap_max_ms": gap_summary["max_ms"],
                        }
                    )
                window.worker = None
                window._set_running(False)
                window.close()
                finish_window_persistence(window, app)
                window.deleteLater()
                app.processEvents()

    def spread(values: list[float]) -> dict:
        return {
            "n": len(values),
            "median": summarize_ms(values)["median_ms"],
            "min": round(min(values), 3) if values else None,
            "max": round(max(values), 3) if values else None,
        }

    return {
        "description": PROGRESS_STORM_DESCRIPTION,
        "runs": runs,
        "summary": {
            "gap_p95_ms": spread([r["gap_p95_ms"] for r in runs]),
            "gap_max_ms": spread([r["gap_max_ms"] for r in runs]),
            "elapsed_ms": spread([r["elapsed_ms"] for r in runs]),
        },
    }


# ---------------------------------------------------------------------------
# 退出确认：不响应取消的假工作线程 + 桩消息框
# ---------------------------------------------------------------------------


EXIT_CONFIRM_DESCRIPTION = (
    "真实 MainWindow（离屏 show）挂一个不响应 cancel 的假 QThread 作为批次工作线程，"
    "关闭消息框替换为返回 Yes/Ok 的确定性桩；调用窗口 close() 测量其阻塞时长、返回后窗口可见性、"
    "worker 是否仍在跑、状态文本与弹窗记录；随后在 worker 未结束时推进事件循环一段固定时间"
    "观察界面响应，再释放 worker，等待是否自动关窗并把最新队列写入设置文件。"
)


def _run_exit_once(
    root: Path,
    *,
    index: int,
    post_return_wait_ms: int,
    auto_close_timeout_ms: float,
    window_cls,
) -> dict:
    from PySide6.QtCore import QEventLoop, QThread, QTimer, Qt
    from vocal2midi.core.queue import QueueItem
    from vocal2midi.core.settings import Settings

    app = ensure_app()

    class StubbornWorker(QThread):
        def __init__(self) -> None:
            super().__init__()
            self._release = threading.Event()
            self.cancel_calls = 0

        def cancel(self) -> None:
            self.cancel_calls += 1

        def release(self) -> None:
            self._release.set()

        def run(self) -> None:
            self._release.wait()

    with isolated_data_dir(root / f"data-{index}") as data_dir:
        settings_path = data_dir / "settings.json"
        existing = root / f"existing-track-{index}.mp3"
        existing.write_bytes(b"x")
        window = window_cls(Settings(queue=[QueueItem(path=str(existing)).to_dict()]))
        window.show()
        app.processEvents()
        worker = StubbornWorker()
        window.worker = worker
        window._set_running(True)
        worker.start()
        wait_until(worker.isRunning, timeout_ms=2000.0, app=app)

        gaps: list[float] = []
        post_gaps: list[float] = []
        last = [time.perf_counter()]
        state = {"after_return": False, "released": False}
        timer = QTimer()
        timer.setTimerType(Qt.TimerType.PreciseTimer)
        timer.setInterval(10)

        def sample() -> None:
            now = time.perf_counter()
            gap = (now - last[0]) * 1000.0
            last[0] = now
            gaps.append(gap)
            if state["after_return"] and not state["released"] and worker.isRunning():
                post_gaps.append(gap)

        timer.timeout.connect(sample)
        gc.collect()
        timer.start()
        app.processEvents()

        recorder: list[dict] = []
        with stub_message_box(recorder):
            t0 = time.perf_counter()
            window.close()
            close_call_ms = (time.perf_counter() - t0) * 1000.0
            state["after_return"] = True
            visible_at_return = bool(window.isVisible())
            worker_running_at_return = bool(worker.isRunning())
            status_at_return = window.status_label.text()
            worker_cancel_called = worker.cancel_calls > 0
            dialogs = [dict(entry) for entry in recorder]
            blocking_notice_dialogs = sum(
                1 for entry in dialogs if entry["kind"] in ("information", "warning", "critical")
            )

            # worker 仍不响应取消：窗口在这段时间必须还能处理事件循环。
            loop = QEventLoop()
            QTimer.singleShot(int(post_return_wait_ms), loop.quit)
            loop.exec()
            state["released"] = True
            timer.stop()

            release_at = time.perf_counter()
            worker.release()
            worker.wait(2000)
            app.processEvents()
            auto_closed = False
            auto_close_at: float | None = None
            deadline = release_at + auto_close_timeout_ms / 1000.0
            while True:
                app.processEvents()
                if not window.isVisible():
                    auto_closed = True
                    auto_close_at = time.perf_counter()
                    break
                if time.perf_counter() >= deadline:
                    break
                time.sleep(0.002)
            auto_close_ms = (auto_close_at - release_at) * 1000.0 if auto_close_at is not None else None

            persisted = False
            if settings_path.is_file():
                try:
                    persisted = json.loads(settings_path.read_text(encoding="utf-8")).get(
                        "queue"
                    ) == window.queue.to_dicts()
                except (OSError, ValueError, TypeError):
                    persisted = False
            if not persisted:
                persisted, _wait = wait_for_persisted_queue(
                    settings_path, window.queue.to_dicts(), timeout_ms=300.0
                )

            post_gaps_rounded = [round(value, 3) for value in post_gaps]
            run = {
                "index": index,
                "close_call_ms": round(close_call_ms, 3),
                "visible_at_return": visible_at_return,
                "worker_running_at_return": worker_running_at_return,
                "status_at_return": status_at_return,
                "dialogs": dialogs,
                "blocking_notice_dialogs": blocking_notice_dialogs,
                "worker_cancel_called": worker_cancel_called,
                "post_return_wait_ms": post_return_wait_ms,
                "post_return_ticks": len(post_gaps_rounded),
                "post_return_max_gap_ms": max(post_gaps_rounded) if post_gaps_rounded else None,
                "post_return_gaps_ms": post_gaps_rounded,
                "worker_released": True,
                "auto_closed": auto_closed,
                "auto_close_ms": round(auto_close_ms, 3) if auto_close_ms is not None else None,
                "settings_persisted": bool(persisted),
                "all_timer_gaps_ms": [round(value, 3) for value in gaps],
            }

            # 清理：释放任何残留窗口；此时 worker 已结束，避免二次阻塞。
            window.worker = None
            window._set_running(False)
            if window.isVisible():
                window.close()
            finish_window_persistence(window, app)
            window.deleteLater()
            app.processEvents()
        if worker.isRunning():
            worker.release()
            worker.wait(2000)
        return run


def run_exit_confirm_scenario(
    *,
    repeats: int = 1,
    post_return_wait_ms: int = 200,
    auto_close_timeout_ms: float = 1500.0,
    work_root=None,
) -> dict:
    with _work_dir(work_root, "exit") as root, product_window_boundaries() as MainWindow:
        runs = [
            _run_exit_once(
                root,
                index=i,
                post_return_wait_ms=post_return_wait_ms,
                auto_close_timeout_ms=auto_close_timeout_ms,
                window_cls=MainWindow,
            )
            for i in range(repeats)
        ]
    return {"description": EXIT_CONFIRM_DESCRIPTION, "runs": runs}


# ---------------------------------------------------------------------------
# 全套确定性场景
# ---------------------------------------------------------------------------


def run_deterministic_suite(
    *,
    state_tiers: list[int] | None = None,
    state_warmup: int = 5,
    state_samples: int = 30,
    bulk_tiers: list[int] | None = None,
    bulk_repeats: int = 3,
    storm_signals: int | None = None,
    storm_repeats: int = 3,
    exit_repeats: int = 1,
    exit_post_return_wait_ms: int = 200,
    exit_auto_close_timeout_ms: float = 1500.0,
    timer_interval_ms: int = 10,
    work_root=None,
) -> dict:
    return {
        "state_switch": run_state_switch_scenario(
            tiers=state_tiers, warmup=state_warmup, samples=state_samples, work_root=work_root
        ),
        "bulk_add": run_bulk_add_scenario(
            tiers=bulk_tiers,
            repeats=bulk_repeats,
            timer_interval_ms=timer_interval_ms,
            work_root=work_root,
        ),
        "progress_storm": run_progress_storm_scenario(
            signals=storm_signals,
            repeats=storm_repeats,
            timer_interval_ms=timer_interval_ms,
            work_root=work_root,
        ),
        "exit_confirm": run_exit_confirm_scenario(
            repeats=exit_repeats,
            post_return_wait_ms=exit_post_return_wait_ms,
            auto_close_timeout_ms=exit_auto_close_timeout_ms,
            work_root=work_root,
        ),
        "cancellation": {"description": CANCELLATION_DESCRIPTION, "result": run_cancellation_scenario(work_root=work_root)},
    }
