"""离屏主窗口的异步安全退出行为。

复用共享的离屏 QApplication、窗口边界与消息框桩；批次线程、权重下载和慢存储
都是可控制的边界替身，普通回归不加载真实模型、不访问网络、不做长睡眠。
"""

from __future__ import annotations

import contextlib
import json
import logging
import threading
import time
from concurrent.futures import Future
from pathlib import Path

import pytest
from PySide6.QtCore import (
    QEvent,
    QMimeData,
    QObject,
    QPointF,
    QThread,
    QTimer,
    QUrl,
    Qt,
    Signal,
)
from PySide6.QtGui import QDropEvent

from benchmarks.qt_fixture import (
    ensure_app,
    finish_window_persistence,
    isolated_data_dir,
    product_window_boundaries,
    stub_message_box,
    wait_until,
)
from vocal2midi.core.batch import BatchResult
from vocal2midi.core import settings as settings_mod
from vocal2midi.core.queue import QueueItem, TrackStatus
from vocal2midi.core.settings import Settings, SettingsWriter


class ControlledDisk:
    """真实原子写入外加可控闸门；首笔写入可停住或注入一次失败。"""

    def __init__(self, *, block_first: bool = False, timeout_s: float = 3.0) -> None:
        self._real = settings_mod.write_settings_atomic
        self._block_first = block_first
        self._timeout_s = timeout_s
        self.release_first = threading.Event()
        self.release_first.set()
        self.first_started = threading.Event()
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
        if index == 0 and self._block_first:
            self.first_started.set()
            if not self.release_first.wait(self._timeout_s):
                raise TimeoutError("测试未放行首次写入")
        with self._lock:
            should_fail = self.fail_next
            self.fail_next = False
        if should_fail:
            raise OSError("注入的退出写盘失败")
        self._real(path, text)


class WindowSession:
    def __init__(self, app, window, settings_path, disk, writer) -> None:
        self.app = app
        self.window = window
        self.settings_path = settings_path
        self.disk = disk
        self.writer = writer
        self._cleanup_callbacks = []

    def cleanup_with(self, callback) -> None:
        self._cleanup_callbacks.append(callback)

    def persisted(self) -> dict:
        return json.loads(self.settings_path.read_text(encoding="utf-8"))


class StubbornBatchWorker(QThread):
    """忽略 cancel、只在测试放行后收尾的假批次线程，信号形状与真实 worker 相同。"""

    progress = Signal(float, str)
    trackProgress = Signal(int, int, float, str)
    logged = Signal(str)
    trackChanged = Signal(object)
    finishedOk = Signal(object)
    failed = Signal(str)
    cancelledByUser = Signal(object)

    def __init__(self, action=None) -> None:
        super().__init__()
        self._release = threading.Event()
        self._on_release = action
        self.cancel_calls = 0

    def cancel(self) -> None:
        self.cancel_calls += 1

    def release(self, action=None) -> None:
        if action is not None:
            self._on_release = action
        self._release.set()

    def run(self) -> None:
        self._release.wait()
        action = self._on_release
        if action is not None:
            action(self)


class ControlledWeightsDownload:
    """忽略取消、等测试放行的假权重下载；只通过注入的边界接触界面。"""

    def __init__(self, on_progress=None, on_log=None) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.cancel_event: threading.Event | None = None
        self.calls = 0
        self._on_progress = on_progress
        self._on_log = on_log

    def __call__(self, *, on_progress=None, on_log=None, cancel=None) -> bool:
        self.calls += 1
        self.cancel_event = cancel
        progress = on_progress or self._on_progress
        log = on_log or self._on_log
        self.started.set()
        if progress is not None:
            progress(0.05, "下载假权重")
        if log is not None:
            log("假权重下载开始")
        if not self.release.wait(3.0):
            raise TimeoutError("测试未放行假权重下载")
        if progress is not None:
            progress(1.0, "假权重下载结束")
        return False


class RecordingThreadFactory:
    """把权重下载线程换成可追踪的真实事件驱动线程，便于确认线程边界与清理。"""

    def __init__(self) -> None:
        self.threads: list[threading.Thread] = []
        self._lock = threading.Lock()

    def __call__(self, *, target, name=None, daemon=None) -> threading.Thread:
        thread = threading.Thread(target=target, name=name, daemon=daemon)
        with self._lock:
            self.threads.append(thread)
        return thread

    def join_all(self, timeout: float = 3.0) -> None:
        with self._lock:
            threads = list(self.threads)
        for thread in threads:
            thread.join(timeout)


class ManualSettingsWriter:
    """由测试手动完成 Future 的保存边界，用来覆盖失败 Future 的退出收尾。"""

    def __init__(self) -> None:
        self.futures: list[Future] = []
        self.stopped = False

    def submit(self, snapshot, path=None) -> Future:
        future: Future = Future()
        self.futures.append(future)
        return future

    def flush(self) -> Future:
        done: Future = Future()
        done.set_result(True)
        return done

    def request_stop(self) -> None:
        self.stopped = True

    def shutdown(self, timeout=None) -> bool:
        self.stopped = True
        return True


def _attach_worker(session, action=None) -> StubbornBatchWorker:
    worker = StubbornBatchWorker(action)
    window = session.window
    window.worker = worker
    window._set_running(True)
    worker.progress.connect(window._on_progress)
    worker.trackProgress.connect(window._on_track_progress)
    worker.logged.connect(window._append_log)
    worker.trackChanged.connect(window._on_track_changed)
    worker.finishedOk.connect(window._on_finished)
    worker.failed.connect(window._on_failed)
    worker.cancelledByUser.connect(window._on_cancelled)
    worker.finished.connect(window._on_worker_finished)
    session.cleanup_with(worker.release)
    worker.start()
    assert wait_until(worker.isRunning, timeout_ms=1000, app=session.app)
    return worker


def _weights_dependencies():
    fake = ControlledWeightsDownload()
    factory = RecordingThreadFactory()
    return fake, factory, {
        "weights_downloader": fake,
        "weights_ready": lambda: False,
        "weights_thread_factory": factory,
    }


def _start_weights_download(session, fake, factory) -> None:
    session.cleanup_with(fake.release.set)
    session.cleanup_with(factory.join_all)
    dialogs: list[dict] = []
    with stub_message_box(dialogs):
        action = next(
            item
            for item in session.window.menu_button.menu().actions()
            if item.text() == "下载分离模型权重…"
        )
        action.trigger()
    assert fake.started.is_set()
    assert any(entry["title"] == "下载模型权重" for entry in dialogs)


def _drop_event(path) -> QDropEvent:
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path))])
    return QDropEvent(
        QPointF(5.0, 5.0),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )


@contextlib.contextmanager
def _rejecting_question_stub():
    from vocal2midi.ui import main_window as main_window_mod

    dialogs: list[dict] = []
    with stub_message_box(dialogs):
        stub = main_window_mod.QMessageBox
        original = stub.question

        def reject(*args, **kwargs):
            stub._record("question", args, kwargs)
            return stub.StandardButton.No

        stub.question = reject
        try:
            yield dialogs
        finally:
            stub.question = original


class PaintCounter(QObject):
    def __init__(self, watched) -> None:
        super().__init__(watched)
        self.count = 0
        watched.installEventFilter(self)

    def eventFilter(self, watched, event):  # noqa: N802
        if event.type() == QEvent.Type.Paint:
            self.count += 1
        return False


@contextlib.contextmanager
def _window_session(
    tmp_path,
    items: list[QueueItem],
    *,
    storage: ControlledDisk | None = None,
    writer: SettingsWriter | ManualSettingsWriter | None = None,
    window_kwargs: dict | None = None,
):
    app = ensure_app()
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    settings_path = data_dir / "settings.json"
    disk = storage or ControlledDisk()
    writer = writer or SettingsWriter(path=settings_path, write=disk)
    payload = {"queue": [item.to_dict() for item in items]}
    with isolated_data_dir(data_dir), product_window_boundaries() as MainWindow:
        window = MainWindow(Settings(**payload), settings_writer=writer, **(window_kwargs or {}))
        app.processEvents()
        session = WindowSession(app, window, settings_path, disk, writer)
        try:
            yield session
        finally:
            disk.release_first.set()
            for callback in session._cleanup_callbacks:
                try:
                    callback()
                except Exception:
                    pass
            worker = getattr(window, "worker", None)
            if worker is not None:
                try:
                    if worker.isRunning():
                        worker.wait(3000)
                except (AttributeError, RuntimeError):
                    pass
            weights_thread = getattr(window, "_weights_thread", None)
            if weights_thread is not None:
                try:
                    if weights_thread.is_alive():
                        weights_thread.join(3.0)
                except (AttributeError, RuntimeError):
                    pass
            app.processEvents()
            if window.isVisible() and getattr(window, "_exit_phase", "open") != "open":
                wait_until(lambda: not window.isVisible(), timeout_ms=1500, app=app)
            if window.isVisible():
                window.worker = None
                window._set_running(False)
                window.close()
                wait_until(lambda: not window.isVisible(), timeout_ms=1000, app=app)
            finish_window_persistence(window, app)
            writer.shutdown(timeout=3000)
            window.deleteLater()
            app.processEvents()


def test_idle_exit_waits_for_async_final_save_before_closing(tmp_path):
    disk = ControlledDisk(block_first=True)
    disk.hold()
    item = QueueItem(path=str(tmp_path / "idle.mp3"))
    with _window_session(tmp_path, [item], storage=disk) as session:
        window = session.window
        app = session.app
        window.show()
        app.processEvents()

        target = window.queue.items[0]
        target.mark_done(midi_path=str(tmp_path / "idle_vocals.mid"), elapsed_s=12.0)
        window.queue_panel.update_track(target)

        dialogs: list[dict] = []
        with stub_message_box(dialogs):
            started = time.perf_counter()
            window.close()
            assert (time.perf_counter() - started) * 1000.0 < 500.0
            assert wait_until(disk.first_started.is_set, timeout_ms=1000, app=app)
            assert window.isVisible()
            assert "正在安全退出" in window.status_label.text()
            assert not disk.release_first.is_set()

            ticks = [0]
            timer = QTimer()
            timer.setInterval(10)
            timer.timeout.connect(lambda: ticks.__setitem__(0, ticks[0] + 1))
            timer.start()
            try:
                assert wait_until(lambda: ticks[0] >= 3, timeout_ms=1000, app=app)
                assert not disk.release_first.is_set()
                assert window.isVisible()
                assert not window.convert_button.isEnabled()
                assert not window.cancel_button.isEnabled()
            finally:
                timer.stop()

            disk.release_first.set()
            assert wait_until(lambda: not window.isVisible(), timeout_ms=3000, app=app)

        assert not [entry for entry in dialogs if entry["kind"] in ("information", "warning", "critical")]
        persisted = session.persisted()
        assert persisted["queue"] == window.queue.to_dicts()
        assert persisted["queue"][0]["status"] == "done"
        assert persisted["queue"][0]["elapsed_s"] == "12.000"
        assert len(disk.writes) == 1
        assert disk.writes[0][0] != threading.get_ident()
        assert not list(session.settings_path.parent.glob("*.tmp"))


def test_running_batch_exit_returns_immediately_keeps_repainting_and_saves_final_state(tmp_path):
    disk = ControlledDisk()
    item = QueueItem(path=str(tmp_path / "batch.mp3"))
    with _window_session(tmp_path, [item], storage=disk) as session:
        window = session.window
        app = session.app
        window.show()
        app.processEvents()
        target = window.queue.items[0]
        final_midi = str(tmp_path / "batch_vocals.mid")

        def finish_worker(worker):
            target.mark_running()
            worker.trackChanged.emit(target)
            target.mark_done(midi_path=final_midi, elapsed_s=7.25)
            worker.trackChanged.emit(target)
            worker.finishedOk.emit(BatchResult(succeeded=[target], elapsed_s=7.25))
            worker.logged.emit("批次在停止态收尾")

        worker = _attach_worker(session, finish_worker)
        paints = PaintCounter(window)
        paints_before = paints.count
        ticks = [0]
        timer = QTimer()
        timer.setInterval(10)

        def tick():
            ticks[0] += 1
            window.repaint()

        timer.timeout.connect(tick)
        dialogs: list[dict] = []
        try:
            timer.start()
            with stub_message_box(dialogs):
                started = time.perf_counter()
                window.close()
                close_ms = (time.perf_counter() - started) * 1000.0
                assert close_ms < 500.0
                assert window.isVisible()
                assert worker.isRunning()
                assert worker.cancel_calls == 1
                assert "正在安全退出" in window.status_label.text()
                assert [entry["kind"] for entry in dialogs] == ["question"]
                assert dialogs[0]["title"] == "正在转换"

                # 停止态拒绝编辑、加歌、拖放、取消与再次开始。
                assert not window.convert_button.isEnabled()
                assert not window.cancel_button.isEnabled()
                assert not window.theme_combo.isEnabled()
                assert not window.tabs.isEnabled()
                assert not window.queue_panel.add_button.isEnabled()
                added = tmp_path / "added-during-exit.mp3"
                added.write_bytes(b"audio")
                before = window.queue.to_dicts()
                window.queue_panel.add_paths([str(added)])
                drop_main = _drop_event(added)
                window.dropEvent(drop_main)
                assert not drop_main.isAccepted()
                drop_list = _drop_event(added)
                window.queue_panel.list.dropEvent(drop_list)
                assert not drop_list.isAccepted()
                assert window.queue.to_dicts() == before

                assert wait_until(
                    lambda: ticks[0] >= 4 and paints.count > paints_before,
                    timeout_ms=1500,
                    app=app,
                )
                assert worker.isRunning()
                assert window.isVisible()
                assert disk.writes == []

                # 晚到的进度、日志与重复关闭都不改变停止方向、不发第二次取消。
                worker.progress.emit(0.95, "晚到进度")
                worker.trackProgress.emit(0, 1, 0.95, "晚到曲目进度")
                worker.logged.emit("晚到日志")
                window.close()
                app.processEvents()
                assert worker.cancel_calls == 1
                assert "正在安全退出" in window.status_label.text()
                assert window.isVisible()
                assert "晚到日志" in window.log_view.toPlainText()

                worker.release()
                assert wait_until(lambda: not window.isVisible(), timeout_ms=3000, app=app)
                assert wait_until(lambda: not worker.isRunning(), timeout_ms=1000, app=app)
        finally:
            timer.stop()

        non_blocking = [entry for entry in dialogs if entry["kind"] != "question"]
        assert non_blocking == []
        assert len(disk.writes) == 1
        persisted = session.persisted()
        assert persisted["queue"] == window.queue.to_dicts()
        assert persisted["queue"][0]["status"] == "done"
        assert persisted["queue"][0]["midi_path"] == final_midi
        assert persisted["queue"][0]["elapsed_s"] == "7.250"
        assert "批次在停止态收尾" in window.log_view.toPlainText()
        assert not list(session.settings_path.parent.glob("*.tmp"))


def test_download_only_exit_cancels_in_background_waits_and_auto_closes(tmp_path):
    disk = ControlledDisk()
    item = QueueItem(path=str(tmp_path / "download-only.mp3"))
    fake, factory, weights_kwargs = _weights_dependencies()
    with _window_session(tmp_path, [item], storage=disk, window_kwargs=weights_kwargs) as session:
        window = session.window
        app = session.app
        window.show()
        app.processEvents()
        _start_weights_download(session, fake, factory)
        assert len(factory.threads) == 1
        assert fake.cancel_event is not None and not fake.cancel_event.is_set()

        dialogs: list[dict] = []
        ticks = [0]
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(lambda: ticks.__setitem__(0, ticks[0] + 1))
        try:
            timer.start()
            with stub_message_box(dialogs):
                started = time.perf_counter()
                window.close()
                assert (time.perf_counter() - started) * 1000.0 < 500.0
                assert window.isVisible()
                assert "正在安全退出" in window.status_label.text()
                assert fake.cancel_event.is_set()
                assert dialogs == []

                assert wait_until(lambda: ticks[0] >= 4, timeout_ms=1500, app=app)
                assert window.isVisible()
                assert factory.threads[0].is_alive()
                assert disk.writes == []

                # 晚到下载日志与重复关闭不会提前关窗或重复取消。
                window._append_log("晚到下载日志")
                window.close()
                app.processEvents()
                assert window.isVisible()
                assert "正在安全退出" in window.status_label.text()

                fake.release.set()
                assert wait_until(lambda: not window.isVisible(), timeout_ms=3000, app=app)
        finally:
            timer.stop()

        assert dialogs == []
        assert wait_until(
            lambda: all(not thread.is_alive() for thread in factory.threads),
            timeout_ms=1500,
            app=app,
        )
        assert len(disk.writes) == 1
        persisted = session.persisted()
        assert persisted["queue"] == window.queue.to_dicts()
        assert persisted["queue"][0]["status"] == TrackStatus.PENDING.value
        assert "正在安全退出" in window.status_label.text()


@pytest.mark.parametrize("release_order", ["weights-first", "batch-first"])
def test_exit_with_batch_and_download_waits_for_both_to_finish(tmp_path, release_order):
    disk = ControlledDisk()
    item = QueueItem(path=str(tmp_path / f"both-{release_order}.mp3"))
    fake, factory, weights_kwargs = _weights_dependencies()
    with _window_session(tmp_path, [item], storage=disk, window_kwargs=weights_kwargs) as session:
        window = session.window
        app = session.app
        window.show()
        app.processEvents()
        _start_weights_download(session, fake, factory)
        target = window.queue.items[0]
        final_midi = str(tmp_path / f"both-{release_order}.mid")

        def finish_worker(worker):
            target.mark_done(midi_path=final_midi, elapsed_s=3.5)
            worker.trackChanged.emit(target)
            worker.finishedOk.emit(BatchResult(succeeded=[target], elapsed_s=3.5))

        worker = _attach_worker(session, finish_worker)
        dialogs: list[dict] = []
        ticks = [0]
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(lambda: ticks.__setitem__(0, ticks[0] + 1))
        try:
            timer.start()
            with stub_message_box(dialogs):
                window.close()
                assert window.isVisible()
                assert "正在安全退出" in window.status_label.text()
                assert worker.cancel_calls == 1
                assert fake.cancel_event is not None and fake.cancel_event.is_set()
                assert [entry["kind"] for entry in dialogs] == ["question"]

                if release_order == "weights-first":
                    fake.release.set()
                    assert wait_until(
                        lambda: all(not thread.is_alive() for thread in factory.threads),
                        timeout_ms=1500,
                        app=app,
                    )
                    assert worker.isRunning()
                else:
                    worker.release()
                    assert wait_until(lambda: not worker.isRunning(), timeout_ms=1500, app=app)
                    assert factory.threads[0].is_alive()

                # 先收尾的一方不能让窗口提前关闭或先落一份快照。
                assert wait_until(lambda: ticks[0] >= 4, timeout_ms=1500, app=app)
                assert window.isVisible()
                assert "正在安全退出" in window.status_label.text()
                assert disk.writes == []
                window.close()
                assert worker.cancel_calls == 1

                if release_order == "weights-first":
                    worker.release()
                else:
                    fake.release.set()
                assert wait_until(lambda: not window.isVisible(), timeout_ms=3000, app=app)
                assert wait_until(lambda: not worker.isRunning(), timeout_ms=1000, app=app)
                assert wait_until(
                    lambda: all(not thread.is_alive() for thread in factory.threads),
                    timeout_ms=1000,
                    app=app,
                )
        finally:
            timer.stop()

        assert [entry for entry in dialogs if entry["kind"] != "question"] == []
        assert len(disk.writes) == 1
        persisted = session.persisted()
        assert persisted["queue"] == window.queue.to_dicts()
        assert persisted["queue"][0]["status"] == "done"
        assert persisted["queue"][0]["midi_path"] == final_midi


def test_auto_close_waits_for_slow_final_save_after_worker_finishes(tmp_path):
    disk = ControlledDisk(block_first=True)
    disk.hold()
    item = QueueItem(path=str(tmp_path / "slow-after-worker.mp3"))
    with _window_session(tmp_path, [item], storage=disk) as session:
        window = session.window
        app = session.app
        window.show()
        app.processEvents()
        target = window.queue.items[0]
        final_midi = str(tmp_path / "slow-after-worker.mid")

        def finish_worker(worker):
            target.mark_done(midi_path=final_midi, elapsed_s=4.0)
            worker.trackChanged.emit(target)
            worker.finishedOk.emit(BatchResult(succeeded=[target], elapsed_s=4.0))

        worker = _attach_worker(session, finish_worker)
        dialogs: list[dict] = []
        with stub_message_box(dialogs):
            window.close()
            assert window.isVisible()
            worker.release()
            assert wait_until(disk.first_started.is_set, timeout_ms=1500, app=app)
            assert not disk.release_first.is_set()
            assert wait_until(lambda: not worker.isRunning(), timeout_ms=1000, app=app)
            assert window.isVisible()
            assert not window.convert_button.isEnabled()
            assert not window.queue_panel.add_button.isEnabled()
            assert "正在安全退出" in window.status_label.text()
            assert len(disk.writes) == 1

            window.close()
            ticks = [0]
            timer = QTimer()
            timer.setInterval(10)
            timer.timeout.connect(lambda: ticks.__setitem__(0, ticks[0] + 1))
            timer.start()
            try:
                assert wait_until(lambda: ticks[0] >= 3, timeout_ms=1000, app=app)
                assert window.isVisible()
                assert len(disk.writes) == 1
            finally:
                timer.stop()

            disk.release_first.set()
            assert wait_until(lambda: not window.isVisible(), timeout_ms=3000, app=app)

        assert [entry for entry in dialogs if entry["kind"] != "question"] == []
        assert len(disk.writes) == 1
        persisted = session.persisted()
        assert persisted["queue"] == window.queue.to_dicts()
        assert persisted["queue"][0]["status"] == "done"
        assert persisted["queue"][0]["elapsed_s"] == "4.000"
        assert not list(session.settings_path.parent.glob("*.tmp"))


def test_failed_final_save_logs_warning_preserves_old_file_and_still_closes(tmp_path, caplog):
    disk = ControlledDisk()
    item = QueueItem(path=str(tmp_path / "save-failure.mp3"))
    with _window_session(tmp_path, [item], storage=disk) as session:
        window = session.window
        app = session.app
        window.show()
        app.processEvents()
        baseline = window.persist_settings()
        assert wait_until(baseline.done, timeout_ms=2000, app=app)
        assert baseline.result(timeout=0) is True
        assert session.settings_path.is_file()
        old_text = session.settings_path.read_text(encoding="utf-8")
        old_payload = json.loads(old_text)

        target = window.queue.items[0]
        target.mark_failed("退出前最后变化")
        target.stage = "transcribe"
        window.queue_panel.update_track(target)
        disk.fail_next = True
        dialogs: list[dict] = []
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            with stub_message_box(dialogs):
                window.close()
                assert window.isVisible()
                assert wait_until(lambda: not window.isVisible(), timeout_ms=3000, app=app)

        assert session.settings_path.read_text(encoding="utf-8") == old_text
        assert json.loads(session.settings_path.read_text(encoding="utf-8")) == old_payload
        assert "设置保存失败" in caplog.text
        assert "注入的退出写盘失败" in caplog.text
        assert "退出前设置保存失败，仍将关闭窗口" in caplog.text
        assert dialogs == []
        assert not list(session.settings_path.parent.glob("*.tmp"))


def test_final_save_future_exception_logs_warning_and_still_auto_closes(tmp_path, caplog):
    writer = ManualSettingsWriter()
    item = QueueItem(path=str(tmp_path / "future-failure.mp3"))
    with _window_session(tmp_path, [item], writer=writer) as session:
        window = session.window
        app = session.app
        window.show()
        app.processEvents()
        dialogs: list[dict] = []
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            with stub_message_box(dialogs):
                window.close()
                assert window.isVisible()
                assert "正在安全退出" in window.status_label.text()
                assert len(writer.futures) == 1
                assert not writer.futures[0].done()
                window.close()
                assert window.isVisible()
                assert len(writer.futures) == 1

                writer.futures[0].set_exception(OSError("异步保存线程崩溃"))
                assert wait_until(lambda: not window.isVisible(), timeout_ms=3000, app=app)

        assert "退出前设置保存失败，仍将关闭窗口" in caplog.text
        assert "异步保存线程崩溃" in caplog.text
        assert dialogs == []
        assert window.status_label.text() == "正在安全退出…"


def test_rejecting_exit_confirmation_keeps_running_state_and_does_not_cancel(tmp_path):
    disk = ControlledDisk()
    item = QueueItem(path=str(tmp_path / "reject-exit.mp3"))
    fake, factory, weights_kwargs = _weights_dependencies()
    with _window_session(tmp_path, [item], storage=disk, window_kwargs=weights_kwargs) as session:
        window = session.window
        app = session.app
        window.show()
        app.processEvents()
        _start_weights_download(session, fake, factory)
        worker = _attach_worker(session)
        app.processEvents()
        status_before = window.status_label.text()
        assert window.cancel_button.isEnabled()
        assert window.queue_panel.add_button.isEnabled()
        assert window.theme_combo.isEnabled()

        with _rejecting_question_stub() as dialogs:
            window.close()
            app.processEvents()

        assert window.isVisible()
        assert window.status_label.text() == status_before
        assert "正在安全退出" not in window.status_label.text()
        assert worker.isRunning()
        assert worker.cancel_calls == 0
        assert fake.cancel_event is not None and not fake.cancel_event.is_set()
        assert factory.threads[0].is_alive()
        assert window.cancel_button.isEnabled()
        assert window.queue_panel.add_button.isEnabled()
        assert window.theme_combo.isEnabled()
        assert disk.writes == []
        assert [entry["kind"] for entry in dialogs] == ["question"]
        assert dialogs[0]["title"] == "正在转换"
        assert "正在安全退出" not in window.log_view.toPlainText()


def test_repeated_close_cancel_and_late_signals_do_not_duplicate_cancel_or_save(tmp_path):
    disk = ControlledDisk(block_first=True)
    disk.hold()
    item = QueueItem(path=str(tmp_path / "repeat.mp3"))
    with _window_session(tmp_path, [item], storage=disk) as session:
        window = session.window
        app = session.app
        window.show()
        app.processEvents()
        target = window.queue.items[0]

        def cancelled_worker(worker):
            target.mark_running()
            worker.trackChanged.emit(target)
            target.mark_pending()
            worker.trackChanged.emit(target)
            worker.cancelledByUser.emit(BatchResult(cancelled=True, attempted=1, elapsed_s=0.3))
            worker.logged.emit("批次取消收尾")

        worker = _attach_worker(session, cancelled_worker)
        dialogs: list[dict] = []
        with stub_message_box(dialogs):
            window.close()
            assert window.isVisible()
            assert "正在安全退出" in window.status_label.text()
            assert worker.cancel_calls == 1

            # 已禁用的取消按钮点击、直接回调、重复关闭都不能再次取消或保存。
            window.cancel_button.click()
            window._on_cancel_clicked()
            for _ in range(3):
                window.close()
            worker.progress.emit(0.6, "晚到进度")
            worker.trackProgress.emit(0, 1, 0.6, "晚到进度")
            worker.logged.emit("晚到日志")
            app.processEvents()
            assert worker.cancel_calls == 1
            assert window.isVisible()
            assert "正在安全退出" in window.status_label.text()
            assert not window.convert_button.isEnabled()
            assert not window.cancel_button.isEnabled()
            assert not window.queue_panel.add_button.isEnabled()
            assert not window.theme_combo.isEnabled()
            assert disk.writes == []

            worker.release()
            assert wait_until(disk.first_started.is_set, timeout_ms=1500, app=app)
            assert not disk.release_first.is_set()
            assert len(disk.writes) == 1
            assert wait_until(lambda: not worker.isRunning(), timeout_ms=1000, app=app)
            assert window.isVisible()
            assert "正在安全退出" in window.status_label.text()
            assert not window.convert_button.isEnabled()
            assert not window.queue_panel.add_button.isEnabled()

            # 保存 Future 尚未完成时，再次关闭、晚到回调也不能重新启用或重复落盘。
            for _ in range(2):
                window.close()
            worker.progress.emit(0.9, "更晚的进度")
            worker.logged.emit("更晚的日志")
            app.processEvents()
            assert len(disk.writes) == 1
            assert window.isVisible()
            assert worker.cancel_calls == 1
            assert not window.convert_button.isEnabled()
            assert not window.cancel_button.isEnabled()
            assert not window.queue_panel.add_button.isEnabled()
            assert not window.theme_combo.isEnabled()
            assert "正在安全退出" in window.status_label.text()

            disk.release_first.set()
            assert wait_until(lambda: not window.isVisible(), timeout_ms=3000, app=app)
            window.close()
            app.processEvents()

        assert [entry for entry in dialogs if entry["kind"] != "question"] == []
        assert len(disk.writes) == 1
        persisted = session.persisted()
        assert persisted["queue"] == window.queue.to_dicts()
        assert persisted["queue"][0]["status"] == TrackStatus.PENDING.value
        assert "晚到日志" in window.log_view.toPlainText()
        assert "更晚的日志" in window.log_view.toPlainText()
        assert not list(session.settings_path.parent.glob("*.tmp"))


@pytest.mark.parametrize("outcome", ["done", "failed", "cancelled"])
def test_worker_terminal_signals_in_stop_state_reach_final_snapshot_without_critical(tmp_path, outcome):
    disk = ControlledDisk()
    item = QueueItem(path=str(tmp_path / f"terminal-{outcome}.mp3"))
    with _window_session(tmp_path, [item], storage=disk) as session:
        window = session.window
        app = session.app
        window.show()
        app.processEvents()
        target = window.queue.items[0]
        final_midi = str(tmp_path / f"terminal-{outcome}.mid")

        def finish_worker(worker):
            if outcome == "done":
                target.mark_running()
                worker.trackChanged.emit(target)
                target.mark_done(midi_path=final_midi, elapsed_s=2.5)
                worker.trackChanged.emit(target)
                worker.finishedOk.emit(BatchResult(succeeded=[target], elapsed_s=2.5))
            elif outcome == "failed":
                target.mark_failed("停止中失败")
                target.stage = "transcribe"
                worker.trackChanged.emit(target)
                worker.failed.emit("停止中失败")
            else:
                target.mark_running()
                worker.trackChanged.emit(target)
                target.mark_pending()
                worker.trackChanged.emit(target)
                worker.cancelledByUser.emit(BatchResult(cancelled=True, attempted=1, elapsed_s=0.5))
            worker.logged.emit(f"收尾信号：{outcome}")

        worker = _attach_worker(session, finish_worker)
        dialogs: list[dict] = []
        with stub_message_box(dialogs):
            window.close()
            assert window.isVisible()
            worker.release()
            assert wait_until(lambda: not window.isVisible(), timeout_ms=3000, app=app)

        assert [entry["kind"] for entry in dialogs] == ["question"]
        assert window.status_label.text() == "正在安全退出…"
        assert len(disk.writes) == 1
        persisted = session.persisted()
        assert persisted["queue"] == window.queue.to_dicts()
        expected_status = "pending" if outcome == "cancelled" else outcome
        assert persisted["queue"][0]["status"] == expected_status
        if outcome == "done":
            assert persisted["queue"][0]["midi_path"] == final_midi
            assert persisted["queue"][0]["elapsed_s"] == "2.500"
        elif outcome == "failed":
            assert persisted["queue"][0]["stage"] == "transcribe"
            assert persisted["queue"][0]["error"] == "停止中失败"
        assert f"收尾信号：{outcome}" in window.log_view.toPlainText()


def test_exit_cancels_pending_bulk_import_and_persists_only_accepted_prefix(tmp_path):
    disk = ControlledDisk()
    seed = QueueItem(path=str(tmp_path / "seed.mp3"))
    imported: list[Path] = []
    for index in range(300):
        path = tmp_path / f"import-{index:03d}.mp3"
        path.write_bytes(b"x")
        imported.append(path)
    paths = [str(path) for path in imported]
    final_midi = str(tmp_path / "seed.mid")

    with _window_session(tmp_path, [seed], storage=disk) as session:
        window = session.window
        app = session.app
        window.show()
        app.processEvents()
        target = window.queue.items[0]

        def finish_worker(worker):
            target.mark_done(midi_path=final_midi, elapsed_s=1.25)
            worker.trackChanged.emit(target)
            worker.finishedOk.emit(BatchResult(succeeded=[target], elapsed_s=1.25))

        worker = _attach_worker(session, finish_worker)
        panel = window.queue_panel
        state = {"closed": False, "accepted": None}
        dialogs: list[dict] = []

        def on_progress(processed: int, _total: int, _waiting: int) -> None:
            if not state["closed"] and processed >= 64:
                state["accepted"] = window.queue.total
                state["closed"] = True
                window.close()

        panel.importProgress.connect(on_progress)
        try:
            with stub_message_box(dialogs):
                panel.add_paths(paths)
                assert wait_until(lambda: state["closed"], timeout_ms=3000, app=app)
                assert state["accepted"] == 65
                assert window.isVisible()
                assert "正在安全退出" in window.status_label.text()
                assert worker.cancel_calls == 1
                assert window.queue.total == 65
                assert [item.path for item in window.queue.items[1:]] == [
                    str(path.resolve()) for path in imported[:64]
                ]
                assert "正在导入" not in window.status_label.text()
                assert "正在导入" not in panel.count_label.text()
                assert not panel.add_button.isEnabled()

                # 导入块已被取消：事件循环继续推进也不会再把剩余路径加进队列。
                assert not wait_until(lambda: window.queue.total != 65, timeout_ms=60, app=app)
                assert window.queue.total == 65
                assert panel.list.count() == 65
                assert disk.writes == []

                worker.release()
                assert wait_until(lambda: not window.isVisible(), timeout_ms=3000, app=app)
        finally:
            panel.importProgress.disconnect(on_progress)

        assert [entry["kind"] for entry in dialogs] == ["question"]
        assert len(disk.writes) == 1
        persisted = session.persisted()
        assert persisted["queue"] == window.queue.to_dicts()
        assert persisted["queue"][0]["status"] == "done"
        assert [entry["path"] for entry in persisted["queue"][1:]] == [
            str(path.resolve()) for path in imported[:64]
        ]
        assert all(entry["status"] == "pending" for entry in persisted["queue"][1:])
        assert window.status_label.text() == "正在安全退出…"
