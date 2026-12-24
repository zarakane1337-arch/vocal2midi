"""跑批期间批量加歌：渐进处理、可见反馈、顺序、持久化与取消导入。

所有场景使用真实离屏 MainWindow / QueuePanel、真实临时音频文件与真实临时
settings 文件；跑批运行态由 qt_fixture.RunningWorkerStub 占位，慢存储只替换
SettingsWriter 的写盘边界。
"""

from __future__ import annotations

import contextlib
import json
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QTimer, Qt

from benchmarks.qt_fixture import (
    RunningWorkerStub,
    ensure_app,
    finish_window_persistence,
    isolated_data_dir,
    product_window_boundaries,
    stub_message_box,
    wait_until,
)
from vocal2midi.core.queue import QueueItem, TrackStatus
from vocal2midi.core.settings import Settings, SettingsWriter


def _make_audio_files(root: Path, prefix: str, count: int) -> list[str]:
    root.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []
    for index in range(count):
        path = root / f"{prefix}-{index:05d}.mp3"
        # 真实存在的极小音频占位文件；入队校验只要求可读受支持文件。
        path.write_bytes(b"x")
        paths.append(str(path.resolve()))
    return paths


class BlockingDisk:
    """停在第一笔写入上的可控存储边界；其余写入仍走真实原子写盘。"""

    def __init__(self, *, hold_first: bool = True, timeout_s: float = 5.0) -> None:
        from vocal2midi.core import settings as settings_mod

        self._real = settings_mod.write_settings_atomic
        self._timeout_s = timeout_s
        self.release_first = threading.Event()
        if not hold_first:
            self.release_first.set()
        self.first_started = threading.Event()
        self._lock = threading.Lock()
        self._calls = 0
        self.writes: list[tuple[int, str]] = []

    def __call__(self, path, text: str) -> None:
        with self._lock:
            index = self._calls
            self._calls += 1
            self.writes.append((threading.get_ident(), text))
        if index == 0:
            self.first_started.set()
            if not self.release_first.wait(self._timeout_s):
                raise TimeoutError("测试未放行首次写入")
        self._real(path, text)


@contextlib.contextmanager
def _open_window(tmp_path: Path, initial: list[QueueItem] | None = None, *, storage=None):
    app = ensure_app()
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    settings_path = data_dir / "settings.json"
    writer = (
        SettingsWriter(path=settings_path, write=storage)
        if storage is not None
        else SettingsWriter(path=settings_path)
    )
    payload = {"queue": [item.to_dict() for item in (initial or [])]}
    with isolated_data_dir(data_dir), product_window_boundaries() as MainWindow:
        window = MainWindow(Settings(**payload), settings_writer=writer)
        app.processEvents()
        try:
            yield window, settings_path, app, writer
        finally:
            if storage is not None:
                storage.release_first.set()
            cancel = getattr(window.queue_panel, "cancel_pending_imports", None)
            if callable(cancel):
                cancel()
            window.worker = None
            if window.isVisible():
                window.close()
            finish_window_persistence(window, app)
            window.deleteLater()
            app.processEvents()


def _observe_bulk_add(
    window,
    paths: list[str],
    *,
    timeout_ms: int = 30000,
    expected_final_total: int | None = None,
) -> dict:
    """用真实 10ms PreciseTimer 观察一次批量导入期间的界面反馈与间隔。"""
    app = ensure_app()
    panel = window.queue_panel
    ticks: list[float] = []
    gaps: list[float] = []
    snapshots: list[dict] = []
    state = {
        "t0": None,
        "call_ms": None,
        "last": None,
        "done": False,
        "initial_total": window.queue.total,
    }
    rejected_batches: list[list] = []
    panel.rejected.connect(rejected_batches.append)
    expected_total = (
        state["initial_total"] + len(paths)
        if expected_final_total is None
        else expected_final_total
    )

    def tick() -> None:
        now = time.perf_counter()
        if state["last"] is not None:
            gaps.append((now - state["last"]) * 1000.0)
        state["last"] = now
        ticks.append(now)
        snapshots.append(
            {
                "at_ms": (now - state["t0"]) * 1000.0 if state["t0"] is not None else None,
                "status": window.status_label.text(),
                "count_label": panel.count_label.text(),
                "rows": panel.list.count(),
                "total": window.queue.total,
                "progress": window.progress.value(),
                "done": state["done"],
            }
        )

    timer = QTimer()
    timer.setTimerType(Qt.TimerType.PreciseTimer)
    timer.setInterval(10)
    timer.timeout.connect(tick)
    timer.start()
    app.processEvents()
    state["t0"] = time.perf_counter()
    state["last"] = state["t0"]
    panel.add_paths(paths)
    state["call_ms"] = (time.perf_counter() - state["t0"]) * 1000.0
    right_after = {
        "status": window.status_label.text(),
        "count_label": panel.count_label.text(),
        "rows": panel.list.count(),
        "total": window.queue.total,
    }
    deadline = time.perf_counter() + timeout_ms / 1000.0

    def finish_if_ready() -> bool:
        if state["done"]:
            return True
        if (
            "正在导入" not in panel.count_label.text()
            and "正在导入" not in window.status_label.text()
            and window.queue.total == expected_total
            and panel.list.count() == window.queue.total
        ):
            state["done"] = True
            return True
        return False

    poll = QTimer()
    poll.setInterval(1)
    poll.timeout.connect(finish_if_ready)
    poll.start()
    while not state["done"] and time.perf_counter() < deadline:
        app.processEvents()
        finish_if_ready()
        time.sleep(0.001)
    state["done"] = True
    timer.stop()
    poll.stop()
    app.processEvents()
    try:
        panel.rejected.disconnect(rejected_batches.append)
    except (RuntimeError, TypeError):
        pass
    return {
        "call_ms": state["call_ms"],
        "ticks": ticks,
        "gaps": gaps,
        "snapshots": snapshots,
        "right_after": right_after,
        "rejected_batches": rejected_batches,
        "completed": window.queue.total == expected_total
        and panel.list.count() == window.queue.total,
    }


def test_large_add_while_running_shows_feedback_and_yields_event_loop(tmp_path):
    audio = _make_audio_files(tmp_path / "inputs", "song", 200)
    initial = [QueueItem(path=str(tmp_path / "running.mp3"), status=TrackStatus.RUNNING.value)]
    with _open_window(tmp_path, initial) as (window, settings_path, app, writer):
        window.show()
        app.processEvents()
        panel = window.queue_panel
        window.worker = RunningWorkerStub()
        window._set_running(True)
        seed = window.queue.items[0]
        seed.mark_running()
        window._on_track_changed(seed)
        app.processEvents()
        before_items = list(window.queue.items)

        observed = _observe_bulk_add(window, audio, timeout_ms=15000)
        assert observed["completed"] is True
        # 触发后立刻可见正在处理的反馈，而不是等 200 首全部校验完。
        assert "正在导入" in observed["right_after"]["status"] or "正在导入" in observed["right_after"]["count_label"]
        assert observed["call_ms"] < 100.0
        # 处理期间事件循环获得时间片，并观察到多次向前推进的进度。
        in_flight = [
            snap for snap in observed["snapshots"]
            if "正在导入" in snap["status"] or "正在导入" in snap["count_label"]
        ]
        assert in_flight, "导入期间没有可见的处理中反馈"
        assert len({snap["total"] for snap in in_flight}) >= 2
        assert len(observed["gaps"]) >= 1

        # 当前运行曲目不受影响，新歌全部按顺序追加且为待转换。
        assert window.queue.items[0] is before_items[0]
        assert before_items[0].track_status is TrackStatus.RUNNING
        assert [item.path for item in window.queue.items[1:]] == audio
        assert all(item.track_status is TrackStatus.PENDING for item in window.queue.items[1:])
        assert panel.list.count() == 201
        assert panel.list.item(0).text().startswith(TrackStatus.RUNNING.marker)
        assert panel.list.item(1).text().startswith(TrackStatus.PENDING.marker)
        assert "共 201 首" in panel.count_label.text()
        assert "待转换 200" in panel.count_label.text()
        assert "转换中 1" in panel.count_label.text()


def test_mixed_bulk_add_keeps_valid_order_and_reports_rejections_once(tmp_path):
    valid_dir = tmp_path / "valid"
    valid_dir.mkdir()
    invalid_dir = tmp_path / "not-a-file.mp3"
    invalid_dir.mkdir()
    text_file = tmp_path / "notes.txt"
    text_file.write_text("not audio", encoding="utf-8")
    valid_paths = _make_audio_files(valid_dir, "ok", 160)
    valid_iter = iter(valid_paths)
    submitted: list[str] = []
    expected_accepted: list[str] = []
    expected_rejected: list[tuple[str, str]] = []
    for index in range(200):
        if index % 5:
            path = next(valid_iter)
            submitted.append(path)
            expected_accepted.append(path)
            continue
        kind = (index // 5) % 4
        if kind == 0:
            missing = str((tmp_path / f"missing-{index}.mp3").resolve())
            submitted.append(missing)
            expected_rejected.append((missing, "文件不存在"))
        elif kind == 1:
            raw = str(text_file.resolve())
            submitted.append(raw)
            expected_rejected.append((raw, "不支持的格式：.txt"))
        elif kind == 2:
            raw = str(invalid_dir.resolve())
            submitted.append(raw)
            expected_rejected.append((raw, "不是文件"))
        else:
            submitted.append("")
            expected_rejected.append(("", "路径为空"))
    assert len(expected_accepted) == 160
    assert len(expected_rejected) == 40

    with _open_window(tmp_path) as (window, settings_path, app, writer):
        window.show()
        app.processEvents()
        panel = window.queue_panel
        window.worker = RunningWorkerStub()
        window._set_running(True)
        dialogs: list[dict] = []
        with stub_message_box(dialogs):
            observed = _observe_bulk_add(
                window, submitted, timeout_ms=15000, expected_final_total=160
            )
        assert observed["completed"] is True
        assert observed["rejected_batches"] == [expected_rejected]
        assert [item.path for item in window.queue.items] == expected_accepted
        assert all(item.track_status is TrackStatus.PENDING for item in window.queue.items)
        assert panel.list.count() == 160
        assert "共 160 首" in panel.count_label.text()
        assert "待转换 160" in panel.count_label.text()
        assert "正在导入" not in window.status_label.text()
        warnings = [entry for entry in dialogs if entry["kind"] == "warning"]
        assert len(warnings) == 1
        assert warnings[0]["title"] == "部分文件未加入队列"
        assert "共 40 个未能加入" in warnings[0]["text"]

        ticket = window.flush_settings()
        assert wait_until(ticket.done, timeout_ms=3000, app=app)
        assert ticket.result(timeout=0) is True
        persisted = json.loads(settings_path.read_text(encoding="utf-8"))
        assert persisted["queue"] == window.queue.to_dicts()


def test_new_tracks_stay_out_of_started_batch_snapshot_and_remain_pending(tmp_path):
    audio = _make_audio_files(tmp_path / "next", "later", 200)
    initial = [
        QueueItem(path=str(tmp_path / "running.mp3")),
        QueueItem(path=str(tmp_path / "old-pending.mp3")),
    ]
    with _open_window(tmp_path, initial) as (window, settings_path, app, writer):
        window.show()
        app.processEvents()
        panel = window.queue_panel
        window.worker = RunningWorkerStub()
        window._set_running(True)
        running = window.queue.items[0]
        running.mark_running()
        window._on_track_changed(running)
        app.processEvents()

        # 批次开始时主窗口只取当时的 pending_items() 列表，不持有队列视图。
        started_batch = list(window.queue.pending_items())
        assert [item.display_name for item in started_batch] == ["old-pending.mp3"]
        observed = _observe_bulk_add(window, audio, timeout_ms=15000, expected_final_total=202)
        assert observed["completed"] is True

        started_ids = {id(item) for item in started_batch}
        new_items = window.queue.items[len(initial):]
        assert len(new_items) == 200
        assert all(id(item) not in started_ids for item in new_items)
        assert [item.path for item in new_items] == audio
        assert all(item.track_status is TrackStatus.PENDING for item in new_items)
        assert running.track_status is TrackStatus.RUNNING

        # 无论当前批次结束还是被取消，新加曲目都保持待转换，等下一次开始才被取走。
        window._on_cancelled()
        app.processEvents()
        assert all(item.track_status is TrackStatus.PENDING for item in new_items)
        next_batch = window.queue.pending_items()
        assert [item.path for item in next_batch if item in new_items] == audio
        ticket = window.flush_settings()
        assert wait_until(ticket.done, timeout_ms=3000, app=app)
        assert ticket.result(timeout=0) is True
        persisted = json.loads(settings_path.read_text(encoding="utf-8"))
        assert persisted["queue"] == window.queue.to_dicts()
        assert [entry["status"] for entry in persisted["queue"][2:]] == ["pending"] * 200


def test_bulk_add_submits_one_async_snapshot_and_slow_disk_does_not_block(tmp_path):
    audio = _make_audio_files(tmp_path / "slow", "disk", 200)
    storage = BlockingDisk(hold_first=True)
    with _open_window(tmp_path, storage=storage) as (window, settings_path, app, writer):
        window.show()
        app.processEvents()
        panel = window.queue_panel
        window.worker = RunningWorkerStub()
        window._set_running(True)
        observed = _observe_bulk_add(window, audio, timeout_ms=15000)
        assert observed["completed"] is True
        assert wait_until(storage.first_started.is_set, timeout_ms=2000, app=app)
        assert not storage.release_first.is_set()

        # 写盘线程仍被卡住时，界面时间片照常推进，队列已经完整可见。
        ticks = [0]
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(lambda: ticks.__setitem__(0, ticks[0] + 1))
        timer.start()
        assert wait_until(lambda: ticks[0] >= 3, timeout_ms=500, app=app)
        timer.stop()
        assert window.queue.total == 200
        assert panel.list.count() == 200
        assert panel.count_label.text() == "共 200 首 · 待转换 200"
        assert len(storage.writes) == 1
        assert storage.writes[0][0] != threading.get_ident()

        storage.release_first.set()
        ticket = window.flush_settings()
        assert wait_until(ticket.done, timeout_ms=3000, app=app)
        assert ticket.result(timeout=0) is True
        persisted = json.loads(settings_path.read_text(encoding="utf-8"))
        assert persisted["queue"] == window.queue.to_dicts()
        assert len(storage.writes) == 1
        assert json.loads(storage.writes[0][1]) == persisted
        assert not list(settings_path.parent.glob("*.tmp"))


def test_overlapping_bulk_adds_are_serialized_and_latest_save_wins(tmp_path):
    first = _make_audio_files(tmp_path / "first", "first", 220)
    second = _make_audio_files(tmp_path / "second", "second", 180)
    third = _make_audio_files(tmp_path / "third", "third", 12)
    all_paths = first + second + third
    storage = BlockingDisk(hold_first=True)
    with _open_window(tmp_path, storage=storage) as (window, settings_path, app, writer):
        window.show()
        app.processEvents()
        panel = window.queue_panel
        window.worker = RunningWorkerStub()
        window._set_running(True)
        rejected_batches: list[list] = []
        panel.rejected.connect(rejected_batches.append)

        started = time.perf_counter()
        panel.add_paths(first)
        first_call_ms = (time.perf_counter() - started) * 1000.0
        assert "正在导入歌曲 0/220" in window.status_label.text()
        panel.add_paths(second)
        assert "另有 1 批等待" in window.status_label.text()
        started = time.perf_counter()
        panel.add_paths(third)
        third_call_ms = (time.perf_counter() - started) * 1000.0
        assert "另有 2 批等待" in window.status_label.text()
        assert first_call_ms < 100.0 and third_call_ms < 100.0
        # 三笔调用都返回后才进入事件循环：先到先处理，小批次也不能插队同步执行。
        assert window.queue.total == 0 and panel.list.count() == 0

        assert wait_until(
            lambda: window.queue.total == len(all_paths)
            and panel.list.count() == len(all_paths)
            and "正在导入" not in window.status_label.text()
            and "正在导入" not in panel.count_label.text(),
            timeout_ms=30000,
            app=app,
        )
        assert [item.path for item in window.queue.items] == all_paths
        assert all(item.track_status is TrackStatus.PENDING for item in window.queue.items)
        assert rejected_batches == []
        assert panel.count_label.text() == f"共 {len(all_paths)} 首 · 待转换 {len(all_paths)}"
        assert wait_until(storage.first_started.is_set, timeout_ms=2000, app=app)
        assert not storage.release_first.is_set()
        # 第一次写入仍是旧快照；后续两批在阻塞期间只留下最新待写快照。
        first_written = json.loads(storage.writes[0][1])
        assert [entry["path"] for entry in first_written["queue"]] == first
        assert len(storage.writes) == 1

        storage.release_first.set()
        ticket = window.flush_settings()
        assert wait_until(ticket.done, timeout_ms=5000, app=app)
        assert ticket.result(timeout=0) is True
        persisted = json.loads(settings_path.read_text(encoding="utf-8"))
        assert persisted["queue"] == window.queue.to_dicts()
        assert [entry["path"] for entry in persisted["queue"]] == all_paths
        assert len(storage.writes) <= 2
        assert json.loads(storage.writes[-1][1]) == persisted
        panel.rejected.disconnect(rejected_batches.append)


def test_running_batch_can_still_be_cancelled_during_import(tmp_path):
    audio = _make_audio_files(tmp_path / "cancel-run", "run", 1000)
    with _open_window(tmp_path) as (window, settings_path, app, writer):
        window.show()
        app.processEvents()
        panel = window.queue_panel
        worker = RunningWorkerStub()
        window.worker = worker
        window._set_running(True)
        progress_values: list[int] = []
        state = {"cancel_clicked": False}

        def on_progress(processed: int, total: int, waiting: int) -> None:
            progress_values.append(window.progress.value())
            if not state["cancel_clicked"] and processed >= 64:
                state["cancel_clicked"] = True
                window._on_cancel_clicked()

        panel.importProgress.connect(on_progress)
        window.progress.setValue(375)
        panel.add_paths(audio)
        assert wait_until(
            lambda: window.queue.total == 1000
            and panel.list.count() == 1000
            and "正在导入" not in window.status_label.text()
            and "正在导入" not in panel.count_label.text(),
            timeout_ms=30000,
            app=app,
        )
        assert state["cancel_clicked"] is True
        assert worker.cancel_called is True
        assert window.status_label.text() == "正在取消…"
        assert not window.cancel_button.isEnabled()
        assert all(item.track_status is TrackStatus.PENDING for item in window.queue.items)
        # 导入进度不能改写当前批次自己的整体进度条。
        assert progress_values and set(progress_values) == {375}
        assert window.progress.value() == 375
        panel.importProgress.disconnect(on_progress)


def test_cancel_pending_imports_keeps_accepted_prefix_and_stops_future_batches(tmp_path):
    audio = _make_audio_files(tmp_path / "cancel", "part", 1000)
    with _open_window(tmp_path) as (window, settings_path, app, writer):
        window.show()
        app.processEvents()
        panel = window.queue_panel
        window.worker = RunningWorkerStub()
        window._set_running(True)
        rejected_batches: list[list] = []
        panel.rejected.connect(rejected_batches.append)
        state = {"cancelled_at": None, "progress": []}

        def on_progress(processed: int, total: int, waiting: int) -> None:
            state["progress"].append((processed, total, waiting))
            if state["cancelled_at"] is None and processed >= 96:
                state["cancelled_at"] = window.queue.total
                panel.cancel_pending_imports()

        panel.importProgress.connect(on_progress)
        panel.add_paths(audio)
        panel.add_paths(audio[:200])
        assert "另有 1 批等待" in window.status_label.text()
        assert wait_until(
            lambda: state["cancelled_at"] is not None
            and "正在导入" not in window.status_label.text()
            and "正在导入" not in panel.count_label.text(),
            timeout_ms=15000,
            app=app,
        )
        assert state["cancelled_at"] == 96
        assert window.queue.total == 96
        assert [item.path for item in window.queue.items] == audio[:96]
        assert all(item.track_status is TrackStatus.PENDING for item in window.queue.items)
        assert panel.list.count() == 96
        assert panel.count_label.text() == "共 96 首 · 待转换 96"
        assert window.status_label.text() != "正在导入"
        assert rejected_batches == []
        assert not panel.add_button.isEnabled()

        # 不再有排队的导入块悄悄继续追加；停止态也拒绝新的批量导入。
        panel.add_paths(audio[96:296])
        wait_until(lambda: False, timeout_ms=100, app=app)
        assert window.queue.total == 96
        assert panel.list.count() == 96
        assert "正在导入" not in panel.count_label.text()
        assert "正在导入" not in window.status_label.text()
        assert rejected_batches == []
        panel.cancel_pending_imports()
        assert window.queue.total == 96

        ticket = window.flush_settings()
        assert wait_until(ticket.done, timeout_ms=3000, app=app)
        assert ticket.result(timeout=0) is True
        persisted = json.loads(settings_path.read_text(encoding="utf-8"))
        assert persisted["queue"] == window.queue.to_dicts()
        assert [entry["path"] for entry in persisted["queue"]] == audio[:96]
        panel.importProgress.disconnect(on_progress)
        panel.rejected.disconnect(rejected_batches.append)


@pytest.mark.parametrize("count", [20, 200, 1000, 5000])
def test_layered_bulk_add_tiers_keep_order_rows_and_final_snapshot(tmp_path, count):
    audio = _make_audio_files(tmp_path / f"tier-{count}", "tier", count)
    with _open_window(tmp_path) as (window, settings_path, app, writer):
        window.show()
        app.processEvents()
        panel = window.queue_panel
        window.worker = RunningWorkerStub()
        window._set_running(True)
        observed = _observe_bulk_add(window, audio, timeout_ms=60000)
        assert observed["completed"] is True
        assert [item.path for item in window.queue.items] == audio
        assert all(item.track_status is TrackStatus.PENDING for item in window.queue.items)
        assert panel.list.count() == count
        assert panel.count_label.text() == f"共 {count} 首 · 待转换 {count}"
        assert panel.list.item(0).text().startswith(TrackStatus.PENDING.marker)
        assert panel.list.item(count - 1).text().startswith(TrackStatus.PENDING.marker)
        if count <= 64:
            # 兼容既有调用方：小批量仍同步完成并立刻可见。
            assert panel.count_label.text() == f"共 {count} 首 · 待转换 {count}"
        else:
            assert "正在导入" in observed["right_after"]["status"]
            assert "正在导入" in observed["right_after"]["count_label"]
            assert observed["call_ms"] < 100.0
            in_flight = [
                snap
                for snap in observed["snapshots"]
                if "正在导入" in snap["status"] or "正在导入" in snap["count_label"]
            ]
            assert in_flight
            assert len({snap["total"] for snap in in_flight}) >= 2

        ticket = window.flush_settings()
        assert wait_until(ticket.done, timeout_ms=3000, app=app)
        assert ticket.result(timeout=0) is True
        persisted = json.loads(settings_path.read_text(encoding="utf-8"))
        assert persisted["queue"] == window.queue.to_dicts()


def test_normal_close_during_import_keeps_accepted_prefix_and_persists_it(tmp_path):
    audio = _make_audio_files(tmp_path / "closing", "close", 1000)
    with _open_window(tmp_path) as (window, settings_path, app, writer):
        window.show()
        app.processEvents()
        panel = window.queue_panel
        state = {"closed": False, "accepted": None}

        def on_progress(processed: int, total: int, waiting: int) -> None:
            if not state["closed"] and processed >= 64:
                state["accepted"] = window.queue.total
                state["closed"] = True
                window.close()

        panel.importProgress.connect(on_progress)
        panel.add_paths(audio)
        assert wait_until(lambda: state["closed"], timeout_ms=10000, app=app)
        assert state["accepted"] == 64
        # 工单 04 后正常关闭也是异步安全退出：先等待最新快照写完，再自动关窗。
        assert wait_until(lambda: not window.isVisible(), timeout_ms=3000, app=app)
        assert window.queue.total == 64
        assert panel.list.count() == 64
        assert "正在导入" not in panel.count_label.text()
        assert "正在导入" not in window.status_label.text()
        wait_until(lambda: False, timeout_ms=80, app=app)
        assert window.queue.total == 64

        ticket = window.flush_settings()
        assert wait_until(ticket.done, timeout_ms=3000, app=app)
        assert ticket.result(timeout=0) is True
        persisted = json.loads(settings_path.read_text(encoding="utf-8"))
        assert persisted["queue"] == window.queue.to_dicts()
        assert [entry["path"] for entry in persisted["queue"]] == audio[:64]
        panel.importProgress.disconnect(on_progress)
