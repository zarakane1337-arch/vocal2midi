"""离屏 Qt 共享夹具：唯一一套 QApplication、窗口边界替身与消息框桩。

所有界面场景与后续工单的测试复用这里，不各自创建 QApplication 或假窗口。
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from pathlib import Path


def ensure_app():
    """创建或复用唯一的离屏 QApplication。"""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        app = QApplication(["vocal2midi-benchmarks"])
        # 场景里窗口可能被自动关闭；由夹具自己控制生命周期，不让 Qt 退出事件循环。
        app.setQuitOnLastWindowClosed(False)
    return app


@contextlib.contextmanager
def product_window_boundaries():
    """屏蔽主窗口启动时的后台环境探测与产物磁盘校验。

    这两项是明确的边界：前者会 import torch/GPU 探测，后者会扫描磁盘产物；
    基准测的是界面线程处理状态切换、加歌、进度与退出的路径。
    """
    from vocal2midi.ui.main_window import MainWindow

    original_probe = MainWindow._probe_environment
    original_verify = MainWindow._verify_products_on_start
    MainWindow._probe_environment = lambda self, *args, **kwargs: None  # type: ignore[method-assign]
    MainWindow._verify_products_on_start = lambda self: None  # type: ignore[method-assign]
    try:
        yield MainWindow
    finally:
        MainWindow._probe_environment = original_probe  # type: ignore[method-assign]
        MainWindow._verify_products_on_start = original_verify  # type: ignore[method-assign]


@contextlib.contextmanager
def isolated_data_dir(path: str | Path):
    """把设置/日志目录指到临时目录，场景结束恢复环境变量。"""
    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    previous = os.environ.get("V2M_DATA_DIR")
    os.environ["V2M_DATA_DIR"] = str(target)
    try:
        yield target
    finally:
        if previous is None:
            os.environ.pop("V2M_DATA_DIR", None)
        else:
            os.environ["V2M_DATA_DIR"] = previous


class RunningWorkerStub:
    """跑批状态用的可控假 worker：只回答 isRunning/cancel，不启动线程。"""

    def __init__(self, running: bool = True) -> None:
        self.running = running
        self.cancel_called = False

    def isRunning(self) -> bool:  # noqa: N802 - 模拟 QThread API
        return self.running

    def cancel(self) -> None:
        self.cancel_called = True

    def wait(self, timeout: int | None = None) -> bool:  # noqa: ARG002
        return not self.running


class _StubMessageBox:
    """替代 QMessageBox 的确定性桩，记录弹窗并自动回答 Yes/Ok。"""

    def __init__(self, recorder: list[dict], standard_button) -> None:
        self._recorder = recorder
        self.StandardButton = standard_button

    def _record(self, kind: str, args: tuple, kwargs: dict) -> None:
        title = args[1] if len(args) > 1 else kwargs.get("title", "")
        text = args[2] if len(args) > 2 else kwargs.get("text", "")
        self._recorder.append({"kind": kind, "title": str(title), "text": str(text)[:400]})

    def question(self, *args, **kwargs):
        self._record("question", args, kwargs)
        return self.StandardButton.Yes

    def information(self, *args, **kwargs):
        self._record("information", args, kwargs)
        return self.StandardButton.Ok

    def warning(self, *args, **kwargs):
        self._record("warning", args, kwargs)
        return self.StandardButton.Ok

    def critical(self, *args, **kwargs):
        self._record("critical", args, kwargs)
        return self.StandardButton.Ok

    def about(self, *args, **kwargs):
        self._record("about", args, kwargs)
        return None

    @staticmethod
    def setDefault(*args, **kwargs):  # noqa: N802
        return None


@contextlib.contextmanager
def stub_message_box(recorder: list[dict]):
    """把 main_window 模块里的 QMessageBox 换成确定性桩。"""
    from PySide6.QtWidgets import QMessageBox

    from vocal2midi.ui import main_window as main_window_mod

    original = main_window_mod.QMessageBox
    main_window_mod.QMessageBox = _StubMessageBox(recorder, QMessageBox.StandardButton)  # type: ignore[assignment]
    try:
        yield recorder
    finally:
        main_window_mod.QMessageBox = original


def wait_until(predicate, timeout_ms: float, app=None, step_s: float = 0.001) -> bool:
    """推动事件循环直到条件为真或超时。"""
    if app is None:
        app = ensure_app()
    deadline = time.perf_counter() + max(0.0, timeout_ms) / 1000.0
    while True:
        app.processEvents()
        if predicate():
            return True
        if time.perf_counter() >= deadline:
            return False
        time.sleep(step_s)


def finish_window_persistence(window, app=None, timeout_ms: float = 3000.0) -> None:
    """测试/基准收尾：在关闭窗口后等待异步设置写完并 join 保存线程。

    只用于场景结束后的清理，不在被测的界面操作期间调用，也不进入计时区间。
    这样删除临时目录前不会撞上仍在进行的关闭保存。
    """
    if app is None:
        app = ensure_app()
    flush = getattr(window, "flush_settings", None)
    if callable(flush):
        ticket = flush()
        wait_until(ticket.done, timeout_ms=timeout_ms, app=app)
    writer = getattr(window, "_settings_writer", None)
    if writer is not None and hasattr(writer, "shutdown"):
        writer.shutdown(timeout=timeout_ms / 1000.0)


def read_persisted_queue(settings_path: str | Path):
    path = Path(settings_path)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    return payload.get("queue") if isinstance(payload, dict) else None


def wait_for_persisted_queue(
    settings_path: str | Path, expected_queue: list[dict], timeout_ms: float = 3000.0
) -> tuple[bool, float]:
    """等待最新队列落到设置文件；兼容异步/合并保存。返回 (是否一致, 等待毫秒)。"""
    app = ensure_app()
    start = time.perf_counter()
    matched = wait_until(
        lambda: read_persisted_queue(settings_path) == expected_queue,
        timeout_ms=timeout_ms,
        app=app,
    )
    return matched, (time.perf_counter() - start) * 1000.0
