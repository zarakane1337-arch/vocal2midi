"""离屏主窗口的真实设置持久化：慢盘不阻塞界面，最终文件永远是最新快照。

存储边界由测试注入：真实文件仍由产品的原子写入落盘，只在写入前用事件控制
开始/放行与注入失败，不依赖真实磁盘延迟或长 sleep。
"""

from __future__ import annotations

import contextlib
import json
import logging
import threading
import time

import pytest
from PySide6.QtCore import QTimer

from benchmarks.qt_fixture import (
    ensure_app,
    isolated_data_dir,
    product_window_boundaries,
    stub_message_box,
    wait_until,
)
from vocal2midi.core.batch import BatchFailure, BatchResult
from vocal2midi.core import settings as settings_mod
from vocal2midi.core.queue import QueueItem, TrackStatus
from vocal2midi.core.settings import Settings, SettingsWriter


class ControlledDisk:
    """可控慢存储：第一笔写入停在事件上，后续可注入一次 OSError。"""

    def __init__(self, *, block_first: bool = True, timeout_s: float = 3.0) -> None:
        self._real = settings_mod.write_settings_atomic
        self._timeout_s = timeout_s
        self.block_first = block_first
        self.first_started = threading.Event()
        self.release_first = threading.Event()
        self.release_first.set()  # 默认放行；要让第一笔阻塞时调用 hold()
        self._lock = threading.Lock()
        self._calls = 0
        self.fail_next = False
        self.writes: list[tuple[int, str]] = []

    def hold(self) -> None:
        self.release_first.clear()

    def __call__(self, path, text: str) -> None:
        with self._lock:
            index = self._calls
            self._calls += 1
            self.writes.append((threading.get_ident(), text))
        if index == 0 and self.block_first:
            self.first_started.set()
            if not self.release_first.wait(self._timeout_s):
                raise TimeoutError("测试未放行首次写入")
        with self._lock:
            should_fail = self.fail_next
            self.fail_next = False
        if should_fail:
            raise OSError("注入的写盘失败")
        self._real(path, text)


@contextlib.contextmanager
def _window_session(tmp_path, queue: list[QueueItem], *, storage: ControlledDisk, extra_settings=None):
    app = ensure_app()
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    settings_path = data_dir / "settings.json"
    writer = SettingsWriter(path=settings_path, write=storage)
    payload = {"queue": [item.to_dict() for item in queue]}
    if extra_settings:
        payload.update(extra_settings)
    with isolated_data_dir(data_dir), product_window_boundaries() as MainWindow:
        window = MainWindow(Settings(**payload), settings_writer=writer)
        app.processEvents()
        try:
            yield window, settings_path, app
        finally:
            storage.release_first.set()
            window.worker = None
            window.close()
            ticket = window.flush_settings()
            wait_until(ticket.done, timeout_ms=3000, app=app)
            assert writer.shutdown(timeout=3000) is True
            window.deleteLater()
            app.processEvents()


def _read_json(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_slow_first_write_keeps_ui_responsive_and_coalesces_to_latest_snapshot(tmp_path):
    storage = ControlledDisk()
    storage.hold()
    items = [QueueItem(path=str(tmp_path / f"song-{name}.mp3")) for name in "abc"]
    with _window_session(tmp_path, items, storage=storage) as (window, settings_path, app):
        window.show()
        app.processEvents()
        panel = window.queue_panel
        ticks = [0]
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(lambda: ticks.__setitem__(0, ticks[0] + 1))
        timer.start()

        first = window.queue.items[0]
        first.mark_running()
        started = time.perf_counter()
        window._on_track_changed(first)
        call_ms = (time.perf_counter() - started) * 1000.0
        assert call_ms < 1500.0
        assert wait_until(storage.first_started.is_set, timeout_ms=1000, app=app)
        assert not storage.release_first.is_set()

        # 第一笔写入仍停在存储边界内，界面事件与定时器必须照常推进。
        assert wait_until(lambda: ticks[0] >= 3, timeout_ms=1000, app=app)
        assert not storage.release_first.is_set()

        # 在慢写入期间提交多份不同快照：都只能看到最新值，不能丢最后一次变化。
        panel.list.setCurrentRow(2)
        app.processEvents()
        early_flush = window.flush_settings()
        assert not early_flush.done()

        second = window.queue.items[1]
        second.mark_done(midi_path=str(tmp_path / "b_vocals.mid"), elapsed_s=65.0)
        window._on_track_changed(second)
        third = window.queue.items[2]
        third.mark_failed("失败原因：确定性夹具")
        third.stage = "transcribe"
        window._on_track_changed(third)
        dark_index = window.theme_combo.findData("dark")
        assert dark_index >= 0
        window.theme_combo.setCurrentIndex(dark_index)
        app.processEvents()

        assert panel.list.currentRow() == 2
        assert "失败 1" in panel.count_label.text()
        assert "完成 1" in panel.count_label.text()
        assert window.queue_panel.list.item(2).text().startswith(TrackStatus.FAILED.marker)
        assert not storage.release_first.is_set()

        # 放行首次（旧）快照后，收尾边界必须等到最新队列与主题真正落盘。
        storage.release_first.set()
        assert wait_until(early_flush.done, timeout_ms=3000, app=app)
        assert early_flush.result(timeout=0) is True
        timer.stop()

        persisted = _read_json(settings_path)
        assert persisted["theme"] == "dark"
        assert persisted["queue"] == window.queue.to_dicts()
        expected_statuses = ["running", "done", "failed"]
        assert [entry["status"] for entry in persisted["queue"]] == expected_statuses
        assert persisted["queue"][1]["elapsed_s"] == "65.000"
        assert persisted["queue"][2]["stage"] == "transcribe"
        assert persisted["queue"][2]["error"] == "失败原因：确定性夹具"

        # 第一笔确实写的是旧内容，最终文件绝不能被它覆盖。
        first_written = json.loads(storage.writes[0][1])
        assert first_written["queue"][0]["status"] == "running"
        assert first_written["queue"][1]["status"] == "pending"
        assert first_written["theme"] != "dark"
        assert storage.writes[0][0] != threading.get_ident()
        assert json.loads(storage.writes[-1][1]) == persisted
        assert len(storage.writes) <= 3

        # 已空闲、没有待写时，收尾边界也能立即正确完成。
        idle = window.flush_settings()
        assert idle.done()
        assert idle.result(timeout=0) is True
        assert not list(settings_path.parent.glob("*.tmp"))


def test_failed_write_keeps_previous_valid_file_logs_and_allows_recovery(tmp_path, caplog):
    storage = ControlledDisk(block_first=False)
    items = [QueueItem(path=str(tmp_path / f"fail-{name}.mp3")) for name in "abc"]
    with _window_session(tmp_path, items, storage=storage) as (window, settings_path, app):
        first, second, third = window.queue.items
        first.mark_running()
        window._on_track_changed(first)
        baseline = window.flush_settings()
        assert wait_until(baseline.done, timeout_ms=2000, app=app)
        assert baseline.result(timeout=0) is True
        old_text = settings_path.read_text(encoding="utf-8")
        old_payload = json.loads(old_text)
        assert old_payload["queue"] == window.queue.to_dicts()

        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="vocal2midi.settings"):
            storage.fail_next = True
            second.mark_done(midi_path=str(tmp_path / "failed-run.mid"), elapsed_s=12.0)
            window._on_track_changed(second)
            failed = window.flush_settings()
            assert wait_until(failed.done, timeout_ms=2000, app=app)
            assert failed.result(timeout=0) is False

            # 上一份有效设置原样保留；没有漏出未处理的界面异常。
            assert settings_path.read_text(encoding="utf-8") == old_text
            assert json.loads(settings_path.read_text(encoding="utf-8")) == old_payload
            assert not list(settings_path.parent.glob("*.tmp"))
            assert "设置保存失败" in caplog.text and "注入的写盘失败" in caplog.text

        # 窗口仍可继续处理状态变化，后续保存恢复正常。
        third.mark_failed("后续保存应恢复")
        third.stage = "separate"
        window._on_track_changed(third)
        recovery = window.flush_settings()
        assert wait_until(recovery.done, timeout_ms=2000, app=app)
        assert recovery.result(timeout=0) is True
        recovered = _read_json(settings_path)
        assert recovered["queue"] == window.queue.to_dicts()
        assert [entry["status"] for entry in recovered["queue"]] == ["running", "done", "failed"]
        assert "后续保存应恢复" in recovered["queue"][2]["error"]


def test_finish_fail_cancel_finalization_updates_rows_in_place_and_saves_async(tmp_path):
    storage = ControlledDisk()
    storage.hold()
    items = [QueueItem(path=str(tmp_path / f"final-{index:03d}.mp3")) for index in range(80)]
    with _window_session(tmp_path, items, storage=storage) as (window, settings_path, app):
        window.show()
        app.processEvents()
        panel = window.queue_panel
        panel.list.setCurrentRow(50)
        panel.list.item(40).setSelected(True)
        app.processEvents()
        scrollbar = panel.list.verticalScrollBar()
        scrollbar.setValue(max(1, scrollbar.maximum() // 2))
        app.processEvents()
        before_scroll = scrollbar.value()
        before_selected = sorted(panel.list.row(entry) for entry in panel.list.selectedItems())

        finished = window.queue.items[10]
        failed = window.queue.items[11]
        finished.mark_done(midi_path=str(tmp_path / "finished.mid"), elapsed_s=61.0)
        failed.mark_failed("写盘失败：确定性夹具")
        failed.stage = "write"
        result = BatchResult(
            succeeded=[finished],
            failed=[BatchFailure(item=failed, reason=failed.error)],
            elapsed_s=2.0,
        )
        window._on_finished(result)
        app.processEvents()
        assert panel.list.item(10).text().startswith(TrackStatus.DONE.marker)
        assert "用时 1:01" in panel.list.item(10).text()
        assert panel.list.item(11).text().startswith(TrackStatus.FAILED.marker)
        assert "停在写盘" in panel.list.item(11).text()
        assert "写盘失败：确定性夹具" in panel.list.item(11).text()
        assert "完成 1" in panel.count_label.text()
        assert "失败 1" in panel.count_label.text()
        assert "转换中" not in panel.count_label.text()
        assert wait_until(storage.first_started.is_set, timeout_ms=1000, app=app)

        # 同一批次的失败与取消收尾也同样只提交快照，不在界面线程同步写盘。
        with stub_message_box([]):
            window._on_failed("批次级失败：确定性夹具")
        window._on_cancelled(BatchResult(cancelled=True, attempted=1, elapsed_s=0.5))
        app.processEvents()

        assert panel.list.currentRow() == 50
        assert sorted(panel.list.row(entry) for entry in panel.list.selectedItems()) == before_selected
        assert scrollbar.value() == before_scroll
        assert not storage.release_first.is_set()

        storage.release_first.set()
        ticket = window.flush_settings()
        assert wait_until(ticket.done, timeout_ms=3000, app=app)
        assert ticket.result(timeout=0) is True
        persisted = _read_json(settings_path)
        assert persisted["queue"] == window.queue.to_dicts()
        assert persisted["queue"][10]["status"] == "done"
        assert persisted["queue"][11]["status"] == "failed"
        assert persisted["queue"][11]["stage"] == "write"


def test_theme_queue_add_and_recent_save_paths_are_all_nonblocking(tmp_path):
    storage = ControlledDisk()
    storage.hold()
    seed = QueueItem(path=str(tmp_path / "seed.mp3"))
    with _window_session(tmp_path, [seed], storage=storage) as (window, settings_path, app):
        window.show()
        app.processEvents()
        ticks = [0]
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(lambda: ticks.__setitem__(0, ticks[0] + 1))
        timer.start()

        dark_index = window.theme_combo.findData("dark")
        started = time.perf_counter()
        window.theme_combo.setCurrentIndex(dark_index)
        assert (time.perf_counter() - started) * 1000.0 < 1500.0
        assert wait_until(storage.first_started.is_set, timeout_ms=1000, app=app)

        added_one = tmp_path / "added-one.mp3"
        added_two = tmp_path / "added-two.mp3"
        added_one.write_bytes(b"audio")
        added_two.write_bytes(b"audio")
        window.queue_panel.add_paths([str(added_one), str(added_two)])
        app.processEvents()
        window._remember(str(added_two))
        assert wait_until(lambda: ticks[0] >= 3, timeout_ms=1000, app=app)
        assert not storage.release_first.is_set()

        assert [item.path for item in window.queue.items] == [
            str((tmp_path / "seed.mp3").resolve()),
            str(added_one.resolve()),
            str(added_two.resolve()),
        ]
        assert all(item.track_status is TrackStatus.PENDING for item in window.queue.items)
        assert window.queue_panel.list.count() == 3
        assert window.queue_panel.list.currentRow() == 2
        assert window.queue_panel.count_label.text() == "共 3 首 · 待转换 3"

        storage.release_first.set()
        ticket = window.flush_settings()
        timer.stop()
        assert wait_until(ticket.done, timeout_ms=3000, app=app)
        assert ticket.result(timeout=0) is True
        persisted = _read_json(settings_path)
        assert persisted["theme"] == "dark"
        assert persisted["queue"] == window.queue.to_dicts()
        assert [entry["status"] for entry in persisted["queue"]] == ["pending"] * 3
        assert persisted["recent_files"] == [str(added_two)]
        assert json.loads(storage.writes[0][1])["queue"] == [seed.to_dict()]
        assert len(storage.writes) <= 3


def test_startup_product_check_and_reconvert_update_rows_and_save_nonblocking(tmp_path):
    storage = ControlledDisk()
    storage.hold()
    missing_midi = tmp_path / "missing.mid"
    existing_midi = tmp_path / "existing.mid"
    existing_midi.write_bytes(b"mid")
    downgrade = QueueItem(
        path=str(tmp_path / "downgrade.mp3"),
        status=TrackStatus.DONE.value,
        batch_dir=str(tmp_path / "batch-a"),
        stem="downgrade",
        midi_path=str(missing_midi),
        elapsed_s=5.0,
    )
    reconvert = QueueItem(
        path=str(tmp_path / "reconvert.mp3"),
        status=TrackStatus.DONE.value,
        batch_dir=str(tmp_path / "batch-b"),
        stem="reconvert",
        midi_path=str(existing_midi),
        elapsed_s=7.0,
    )
    waiting = QueueItem(path=str(tmp_path / "waiting.mp3"))
    with _window_session(tmp_path, [downgrade, reconvert, waiting], storage=storage) as (
        window,
        settings_path,
        app,
    ):
        window.show()
        app.processEvents()
        panel = window.queue_panel
        assert panel.list.item(0).text().startswith(TrackStatus.DONE.marker)
        assert panel.list.item(1).text().startswith(TrackStatus.DONE.marker)

        started = time.perf_counter()
        window._verify_products()
        assert (time.perf_counter() - started) * 1000.0 < 1500.0
        assert wait_until(storage.first_started.is_set, timeout_ms=1000, app=app)
        first = window.queue.items[0]
        assert first.track_status is TrackStatus.PENDING
        assert first.batch_dir and first.stem
        assert panel.list.item(0).text().startswith(TrackStatus.PENDING.marker)
        assert "已退回待转换" in window.log_view.toPlainText()
        assert "待转换 2" in panel.count_label.text()
        assert "完成 1" in panel.count_label.text()

        second = window.queue.items[1]
        window._reconvert_track(second)
        app.processEvents()
        assert second.track_status is TrackStatus.PENDING
        assert second.batch_dir and second.stem
        assert panel.list.item(1).text().startswith(TrackStatus.PENDING.marker)
        assert panel.count_label.text() == "共 3 首 · 待转换 3"
        assert "已把「reconvert.mp3」放回待转换" in window.log_view.toPlainText()
        assert not storage.release_first.is_set()

        storage.release_first.set()
        ticket = window.flush_settings()
        assert wait_until(ticket.done, timeout_ms=3000, app=app)
        assert ticket.result(timeout=0) is True
        persisted = _read_json(settings_path)
        assert persisted["queue"] == window.queue.to_dicts()
        assert [entry["status"] for entry in persisted["queue"]] == ["pending"] * 3
        assert persisted["queue"][0]["midi_path"] == ""
        assert persisted["queue"][1]["midi_path"] == ""
        assert persisted["queue"][1]["batch_dir"] == str(tmp_path / "batch-b")
        assert persisted["queue"][1]["stem"] == "reconvert"


def test_rearm_finished_tracks_saves_nonblocking_without_rebuilding_rows(tmp_path):
    storage = ControlledDisk()
    storage.hold()
    items = [
        QueueItem(
            path=str(tmp_path / f"rearm-{index}.mp3"),
            status=TrackStatus.DONE.value,
            midi_path=str(tmp_path / f"rearm-{index}.mid"),
            elapsed_s=float(index + 1),
        )
        for index in range(2)
    ]
    for index in range(2):
        (tmp_path / f"rearm-{index}.mid").write_bytes(b"mid")
    with _window_session(tmp_path, items, storage=storage) as (window, settings_path, app):
        window.show()
        app.processEvents()
        panel = window.queue_panel
        panel.list.setCurrentRow(1)
        app.processEvents()
        with stub_message_box([{"kind": "question", "title": "全部已完成", "text": ""}]):
            rearmed = window._rearm_finished_tracks()
        assert len(rearmed) == 2
        assert all(item.track_status is TrackStatus.PENDING for item in window.queue.items)
        assert [panel.list.item(row).text().split("  ")[0] for row in range(2)] == [
            TrackStatus.PENDING.marker,
            TrackStatus.PENDING.marker,
        ]
        assert panel.list.currentRow() == 1
        assert wait_until(storage.first_started.is_set, timeout_ms=1000, app=app)
        assert not storage.release_first.is_set()
        storage.release_first.set()
        ticket = window.flush_settings()
        assert wait_until(ticket.done, timeout_ms=3000, app=app)
        assert ticket.result(timeout=0) is True
        persisted = _read_json(settings_path)
        assert persisted["queue"] == window.queue.to_dicts()
        assert [entry["status"] for entry in persisted["queue"]] == ["pending", "pending"]


def test_close_event_hands_latest_settings_to_async_writer(tmp_path):
    storage = ControlledDisk()
    storage.hold()
    items = [QueueItem(path=str(tmp_path / "closing-a.mp3")), QueueItem(path=str(tmp_path / "closing-b.mp3"))]
    with _window_session(tmp_path, items, storage=storage) as (window, settings_path, app):
        window.show()
        app.processEvents()
        first = window.queue.items[0]
        first.mark_done(midi_path=str(tmp_path / "closing-a.mid"), elapsed_s=5.0)
        started = time.perf_counter()
        window.close()
        assert (time.perf_counter() - started) * 1000.0 < 1500.0
        assert wait_until(storage.first_started.is_set, timeout_ms=1000, app=app)
        assert not storage.release_first.is_set()
        ticket = window.flush_settings()
        assert not ticket.done()
        storage.release_first.set()
        assert wait_until(ticket.done, timeout_ms=3000, app=app)
        assert ticket.result(timeout=0) is True
        persisted = _read_json(settings_path)
        assert persisted["queue"] == window.queue.to_dicts()
        assert persisted["queue"][0]["status"] == "done"
        assert persisted["queue"][0]["elapsed_s"] == "5.000"
        assert not list(settings_path.parent.glob("*.tmp"))
