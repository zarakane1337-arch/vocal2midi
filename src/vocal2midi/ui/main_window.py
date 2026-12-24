"""主窗口。

布局结构（自上而下）：
    顶栏      应用名 + 环境徽标 + 主题切换 + 设置菜单
    队列卡片  曲目列表 / 添加 / 删除 / 清空
    参数卡片  标签页：分离设置 / 转写参数（滑块 + 输入框）/ 自定义参数
    操作区    开始转换 / 取消 + 整体进度条 + 状态
    结果卡片  汇总 + 打开批次目录 + 日志折叠

所有业务逻辑都通过 core.* 调用，界面本身不含算法。「一次跑多首」这件事由
`core.batch` 编排，窗口只负责把队列交给它、再把进度与结果画出来。
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import Future
from html import escape
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QDragEnterEvent, QDropEvent, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import APP_TITLE, __version__, paths
from ..core import environment, pacing, params as param_registry, separation, settings as settings_mod
from ..core.batch import BatchOptions, BatchResult, downgrade_missing_products
from ..core.pipeline import AUDIO_EXTS
from ..core.queue import Queue, QueueItem, TrackStatus
from ..core.transcription import TranscriptionParams
from .batch_worker import BatchWorker
from .deps_dialog import DependencyDialog
from .queue_panel import QueuePanel
from .theme import THEME_DARK, THEME_LIGHT, THEME_SYSTEM, ThemeManager
from .widgets import Card, ChoiceRow, ParamRow, ProgressBar, TextDialog, make_path_label, scroll_page

log = logging.getLogger("vocal2midi.window")

THEME_LABELS = {"system": "跟随系统", "light": "浅色", "dark": "深色"}
AUDIO_FILTER = "音频文件 (" + " ".join("*" + ext for ext in AUDIO_EXTS) + ");;所有文件 (*.*)"


class _PostBridge(QObject):
    """把子线程里的回调排到主线程执行。

    这里本来用的是 `QTimer.singleShot(0, …)`：它挂在**调用线程**自己的事件
    循环上，而 `threading.Thread` 没有 Qt 事件循环，定时器永远不会触发 ——
    于是权重下载的进度与完成回调从未到达界面，状态会一直停在
    「正在下载模型权重…」。信号跨线程是自动排队的，接收方是本窗口所在的线程。
    """

    invoke = Signal(object)


class MainWindow(QMainWindow):
    def __init__(
        self,
        settings: settings_mod.Settings | None = None,
        *,
        settings_writer: settings_mod.SettingsWriter | None = None,
        weights_downloader: Callable[..., bool] | None = None,
        weights_ready: Callable[[], bool] | None = None,
        weights_thread_factory: Callable[..., Any] | None = None,
    ) -> None:
        super().__init__()
        self.settings = settings or settings_mod.Settings.load()
        self._settings_writer = settings_writer or settings_mod.SettingsWriter()
        writer = self._settings_writer
        self.destroyed.connect(lambda *_args, _writer=writer: _writer.request_stop())
        # 环境自检要真的 import torch、导入失败时还要等 nvidia-smi（超时 15 秒），
        # 放在 __init__ 里会让首屏假死几秒。先占位，由后台线程补齐。
        self.report: environment.EnvironmentReport | None = None
        self._probing = False
        self.worker: BatchWorker | None = None
        self._weights_thread: threading.Thread | None = None
        self._weights_cancel: threading.Event | None = None
        # 权重下载的三个边界可由测试替换；生产默认仍是 core.weights 与 threading.Thread。
        self._weights_downloader = weights_downloader
        self._weights_ready_check = weights_ready
        self._weights_thread_factory = weights_thread_factory
        # 退出状态机：open → stopping（等批次与权重收尾）→ saving（落盘最新快照）→ closing。
        self._exit_phase = "open"
        self._cancelled_worker: object | None = None
        self._import_status_previous: str | None = None
        self._import_status_last: str | None = None
        self._bridge = _PostBridge(self)
        self._bridge.invoke.connect(self._run_posted)
        self.queue = Queue.from_dicts(self.settings.queue)
        self.params_rows: dict[str, ParamRow] = {}
        self.choice_rows: dict[str, ChoiceRow] = {}
        self._last_result: BatchResult | None = None
        # 心跳：整批只用一个 Pacer，秒针每秒刷新状态行。这里不估算剩余时间，
        # 只回答「这首先跑了多久、它是不是没反应了」（docs/adr/0003）。
        self._pacer = pacing.Pacer()
        self._track_index = 0
        self._track_total = 0
        self._track_fraction = 0.0
        self._track_name: str | None = None
        self._stall_reported = False
        self._heartbeat = QTimer(self)
        self._heartbeat.setInterval(1000)
        self._heartbeat.timeout.connect(self._on_heartbeat)
        self._exit_poll_timer = QTimer(self)
        self._exit_poll_timer.setInterval(15)
        self._exit_poll_timer.timeout.connect(self._maybe_continue_exit)

        self.theme = ThemeManager(QApplication.instance(), self)
        self.theme.apply(self.settings.theme)

        self.setWindowTitle(APP_TITLE)
        self.resize(self.settings.window_width, self.settings.window_height)
        self.setMinimumSize(880, 640)
        self.setAcceptDrops(True)

        self._build_ui()
        self._load_settings_into_ui()
        self._apply_report()
        self._update_convert_enabled()
        QTimer.singleShot(0, self._verify_products_on_start)
        self._probe_environment(first_run=True)

    # ==================================================================
    # 界面构建
    # ==================================================================
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(20, 16, 20, 16)
        outer.setSpacing(12)

        outer.addWidget(self._build_header())
        outer.addWidget(self._build_queue_card())

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_separation_tab(), "人声分离")
        self.tabs.addTab(self._build_transcription_tab(), "转写参数")
        self.tabs.addTab(self._build_custom_tab(), "自定义参数")
        outer.addWidget(self.tabs, 1)

        outer.addWidget(self._build_action_bar())
        outer.addWidget(self._build_result_card())

    # ---- 顶栏 -----------------------------------------------------------
    def _build_header(self) -> QWidget:
        header = QWidget()
        row = QHBoxLayout(header)
        row.setContentsMargins(2, 0, 2, 0)
        row.setSpacing(12)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("vocal2midi")
        title.setObjectName("Title")
        subtitle = QLabel(f"人声分离 · 旋律转 MIDI    v{__version__}")
        subtitle.setObjectName("Subtitle")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        row.addLayout(titles)
        row.addStretch(1)

        self.env_badge = QLabel("检测中…")
        self.env_badge.setObjectName("Status")
        row.addWidget(self.env_badge)

        self.theme_combo = QComboBox()
        for key, label in THEME_LABELS.items():
            self.theme_combo.addItem(label, key)
        self.theme_combo.setFixedWidth(110)
        self.theme_combo.setToolTip("切换界面主题；「跟随系统」会自动响应 Windows 深浅色设置")
        self.theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        row.addWidget(self.theme_combo)

        self.menu_button = QPushButton("⋯")
        self.menu_button.setObjectName("MenuDots")
        self.menu_button.setFixedWidth(38)
        self.menu_button.setToolTip("更多操作")
        self.menu_button.setMenu(self._build_menu())
        row.addWidget(self.menu_button)
        return header

    def _build_menu(self) -> QMenu:
        menu = QMenu(self)
        act_env = QAction("重新检测环境", self)
        act_env.triggered.connect(self._recheck_environment)
        menu.addAction(act_env)

        act_deps = QAction("安装 / 修复依赖…", self)
        act_deps.triggered.connect(self._open_dependency_dialog)
        menu.addAction(act_deps)

        act_weights = QAction("下载分离模型权重…", self)
        act_weights.triggered.connect(self._download_weights)
        menu.addAction(act_weights)

        menu.addSeparator()

        act_out = QAction("打开输出目录", self)
        act_out.triggered.connect(self._open_output_dir)
        menu.addAction(act_out)

        act_log = QAction("打开日志目录", self)
        act_log.triggered.connect(lambda: self._open_path(paths.user_data_dir()))
        menu.addAction(act_log)

        menu.addSeparator()

        act_about = QAction("关于 vocal2midi", self)
        act_about.triggered.connect(self._show_about)
        menu.addAction(act_about)
        return menu

    # ---- 队列卡片 -------------------------------------------------------
    def _build_queue_card(self) -> QWidget:
        card = Card(
            "歌曲队列",
            "一次可以排入多首；点「开始转换」后按顺序逐首跑完，某一首失败不影响其余",
        )
        self.queue_panel = QueuePanel(self.queue)
        self.queue_panel.addRequested.connect(self._browse_files)
        self.queue_panel.changed.connect(self._on_queue_changed)
        self.queue_panel.rejected.connect(self._on_paths_rejected)
        self.queue_panel.openProducts.connect(self._open_products)
        self.queue_panel.openBatchDir.connect(lambda item: self._open_dir(Path(item.batch_dir)))
        self.queue_panel.errorRequested.connect(self._show_track_error)
        self.queue_panel.reconvertRequested.connect(self._reconvert_track)
        self.queue_panel.openBatchDirRequested.connect(self._open_batch_dir)
        self.queue_panel.importProgress.connect(self._on_import_progress)
        self.queue_panel.importFinished.connect(self._on_import_finished)
        card.body.addWidget(self.queue_panel)

        self.drop_hint = QLabel("把音频文件拖到窗口任意位置也可以", objectName="Faint")
        card.body.addWidget(self.drop_hint)
        return card

    # ---- 分离标签页 -----------------------------------------------------
    def _build_separation_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(2, 10, 2, 2)
        layout.setSpacing(12)

        grid_card = Card("分离设置", "分离指把歌曲拆成人声 / 伴奏等音轨，只有人声轨会继续转 MIDI")
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(10)

        grid.addWidget(QLabel("分离模型"), 0, 0)
        self.model_combo = QComboBox()
        for model in separation.AVAILABLE_MODELS:
            self.model_combo.addItem(model, model)
        self.model_combo.setToolTip("htdemucs_ft 质量最好但速度最慢；mdx_extra_q 体积最小")
        grid.addWidget(self.model_combo, 0, 1)

        grid.addWidget(QLabel("计算设备"), 1, 0)
        self.device_combo = QComboBox()
        self.device_combo.addItem("自动选择", "auto")
        self.device_combo.addItem("CPU", "cpu")
        self.device_combo.addItem("CUDA（NVIDIA 显卡）", "cuda")
        grid.addWidget(self.device_combo, 1, 1)

        grid.addWidget(QLabel("输出目录"), 2, 0)
        out_row = QHBoxLayout()
        out_row.setSpacing(8)
        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText(str(paths.default_output_dir()))
        out_row.addWidget(self.output_edit, 1)
        out_browse = QPushButton("更改…")
        out_browse.clicked.connect(self._browse_output_dir)
        out_row.addWidget(out_browse)
        grid.addLayout(out_row, 2, 1)
        grid.setColumnStretch(1, 1)
        grid_card.body.addLayout(grid)
        layout.addWidget(grid_card)

        options_card = Card("运行选项")
        self.vocals_only_check = QCheckBox("输入文件已经是人声轨（跳过分离）")
        self.vocals_only_check.setToolTip("跳过 Demucs，直接把输入当人声转 MIDI，速度快很多")
        options_card.body.addWidget(self.vocals_only_check)
        self.overwrite_check = QCheckBox("强制重新分离（忽略已缓存的人声 wav）")
        options_card.body.addWidget(self.overwrite_check)
        self.csv_check = QCheckBox("同时导出音符 CSV（便于核对错音）")
        options_card.body.addWidget(self.csv_check)
        layout.addWidget(options_card)
        layout.addStretch(1)
        return scroll_page(page)

    # ---- 转写参数标签页 -------------------------------------------------
    def _build_transcription_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(2, 10, 2, 2)
        layout.setSpacing(10)

        hint = QLabel("拖动滑块快速调整，也可以直接在右侧输入框键入精确数值（回车生效）")
        hint.setObjectName("Faint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        card = Card("转写参数", "这些参数直接决定识别的灵敏度、音域与 MIDI 输出格式")
        reset = QPushButton("恢复默认")
        reset.setObjectName("Ghost")
        reset.clicked.connect(self._reset_params)
        card.add_header_widget(reset)

        for spec in param_registry.iter_specs():
            if spec.choices:
                row = ChoiceRow(spec)
                self.choice_rows[spec.key] = row
            else:
                row = ParamRow(spec)
                self.params_rows[spec.key] = row
            row.valueChanged.connect(self._on_param_changed)  # type: ignore[attr-defined]
            card.body.addWidget(row)
            card.body.addSpacing(6)
        layout.addWidget(card)
        layout.addStretch(1)
        return scroll_page(page)

    # ---- 自定义参数标签页 -----------------------------------------------
    def _build_custom_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(2, 10, 2, 2)
        layout.setSpacing(10)

        card = Card(
            "自定义参数",
            "在这里补充或覆盖上面的参数，支持 key=value 或 --key value，可用空格 / 逗号 / 换行分隔。\n"
            "例如：onset_threshold=0.45 min_note_length_ms=60 quantize=1/16 transpose=-2",
        )
        self.custom_edit = QPlainTextEdit()
        self.custom_edit.setObjectName("Log")
        self.custom_edit.setPlaceholderText("onset_threshold=0.45 min_note_length_ms=60")
        self.custom_edit.setMinimumHeight(110)
        self.custom_edit.setMaximumHeight(200)
        self.custom_edit.textChanged.connect(self._validate_custom_params)
        card.body.addWidget(self.custom_edit)

        self.custom_status = QLabel("")
        self.custom_status.setObjectName("Faint")
        self.custom_status.setWordWrap(True)
        card.body.addWidget(self.custom_status)

        keys = "、".join(spec.key for spec in param_registry.iter_specs())
        available = QLabel(f"可用参数：{keys}")
        available.setObjectName("Faint")
        available.setWordWrap(True)
        card.body.addWidget(available)

        layout.addWidget(card)
        layout.addStretch(1)
        return scroll_page(page)

    # ---- 操作区 ---------------------------------------------------------
    def _build_action_bar(self) -> QWidget:
        bar = QWidget()
        layout = QVBoxLayout(bar)
        layout.setContentsMargins(2, 0, 2, 0)
        layout.setSpacing(8)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.convert_button = QPushButton("开始转换")
        self.convert_button.setObjectName("Primary")
        self.convert_button.setMinimumWidth(150)
        self.convert_button.clicked.connect(self._on_convert_clicked)
        row.addWidget(self.convert_button)

        self.cancel_button = QPushButton("取消")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self._on_cancel_clicked)
        row.addWidget(self.cancel_button)

        row.addStretch(1)
        self.status_label = QLabel("准备就绪")
        self.status_label.setObjectName("Status")
        row.addWidget(self.status_label)
        layout.addLayout(row)

        self.progress = ProgressBar()
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        return bar

    # ---- 结果卡片 -------------------------------------------------------
    def _build_result_card(self) -> QWidget:
        card = Card("输出")

        self.log_toggle = QPushButton("显示日志")
        self.log_toggle.setObjectName("Ghost")
        self.log_toggle.setCheckable(True)
        self.log_toggle.toggled.connect(self._toggle_log)
        card.add_header_widget(self.log_toggle)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.result_label = QLabel("转换完成后这里会显示生成的文件")
        self.result_label.setObjectName("Muted")
        self.result_label.setWordWrap(True)
        self.result_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.result_label.setOpenExternalLinks(True)
        row.addWidget(self.result_label, 1)

        self.open_dir_button = QPushButton("打开输出目录")
        self.open_dir_button.clicked.connect(self._open_output_dir)
        row.addWidget(self.open_dir_button)
        card.body.addLayout(row)

        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("Log")
        self.log_view.setReadOnly(True)
        self.log_view.setFixedHeight(110)
        self.log_view.setVisible(False)
        card.body.addWidget(self.log_view)

        self._result_card = card
        return card

    # ==================================================================
    # 设置读写
    # ==================================================================
    def _load_settings_into_ui(self) -> None:
        s = self.settings

        index = self.theme_combo.findData(s.theme)
        if index >= 0:
            self.theme_combo.blockSignals(True)
            self.theme_combo.setCurrentIndex(index)
            self.theme_combo.blockSignals(False)

        model_index = self.model_combo.findData(s.model)
        if model_index >= 0:
            self.model_combo.setCurrentIndex(model_index)
        device_index = self.device_combo.findData(s.device)
        if device_index >= 0:
            self.device_combo.setCurrentIndex(device_index)

        self.vocals_only_check.setChecked(s.vocals_only)
        self.overwrite_check.setChecked(s.overwrite)
        self.csv_check.setChecked(s.write_csv)
        self.output_edit.setText(s.output_dir)
        self.custom_edit.setPlainText(s.custom_params)
        self.queue_panel.refresh()

        stored = param_registry.normalize(s.params)
        for key, row in self.params_rows.items():
            row.set_value(stored.get(key, row.spec.default), emit=False)
        for key, row in self.choice_rows.items():
            row.set_value(stored.get(key, row.spec.default))
        self._validate_custom_params()

    def _collect_settings(self) -> settings_mod.Settings:
        s = self.settings
        s.theme = str(self.theme_combo.currentData())
        s.model = str(self.model_combo.currentData())
        s.device = str(self.device_combo.currentData())
        s.vocals_only = self.vocals_only_check.isChecked()
        s.overwrite = self.overwrite_check.isChecked()
        s.write_csv = self.csv_check.isChecked()
        s.output_dir = self.output_edit.text().strip()
        s.custom_params = self.custom_edit.toPlainText()

        payload: dict[str, object] = {}
        for key, row in self.params_rows.items():
            payload[key] = row.value
        for key, row in self.choice_rows.items():
            payload[key] = row.value
        s.params = payload
        s.queue = self.queue.to_dicts()

        s.window_width = max(880, self.width())
        s.window_height = max(640, self.height())
        return s

    def persist_settings(self) -> Future:
        """把当前设置取成不可变快照并交给后台保存，立即返回 Future。"""
        queue_dicts, queue_rows = self.queue.to_dicts_and_rows()
        self.settings.queue = queue_dicts
        snapshot = settings_mod.SettingsSnapshot.capture(self.settings, queue_rows=queue_rows)
        return self._settings_writer.submit(snapshot)

    def flush_settings(self) -> Future:
        """返回追平已提交最新设置的 Future；空闲时立即完成。"""
        return self._settings_writer.flush()

    def _worker_is_running(self) -> bool:
        worker = self.worker
        if worker is None:
            return False
        try:
            return bool(worker.isRunning())
        except RuntimeError:
            return False

    @staticmethod
    def _thread_is_alive(thread) -> bool:
        if thread is None:
            return False
        try:
            return bool(thread.is_alive())
        except (AttributeError, RuntimeError):
            return False

    def _cancel_worker_once(self) -> None:
        worker = self.worker
        if worker is None or worker is self._cancelled_worker:
            return
        self._cancelled_worker = worker
        try:
            worker.cancel()
        except Exception:  # noqa: BLE001 - 退出不能因取消回调失败而崩溃
            log.exception("向批次工作线程发送取消失败")

    def _freeze_for_exit(self) -> None:
        """停止接受编辑、加歌、拖放、取消与开始；只保留查看与重绘。"""
        self.setAcceptDrops(False)
        self.convert_button.setEnabled(False)
        self.cancel_button.setEnabled(False)
        for widget in (
            self.theme_combo,
            self.model_combo,
            self.device_combo,
            self.output_edit,
            self.vocals_only_check,
            self.overwrite_check,
            self.csv_check,
            self.custom_edit,
            self.tabs,
        ):
            widget.setEnabled(False)
        self.queue_panel.set_locked(True)
        lock_for_exit = getattr(self.queue_panel, "lock_for_exit", None)
        if callable(lock_for_exit):
            lock_for_exit()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._exit_phase == "closing":
            event.accept()
            super().closeEvent(event)
            return
        if self._exit_phase != "open":
            event.ignore()
            return
        if self._worker_is_running():
            reply = QMessageBox.question(
                self,
                "正在转换",
                "转换尚未完成，确定要退出吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self._begin_exit()
        event.ignore()

    def _begin_exit(self) -> None:
        if self._exit_phase != "open":
            return
        self._exit_phase = "stopping"
        self.status_label.setText("正在安全退出…")
        self._stop_heartbeat()
        self._freeze_for_exit()

        cancel_imports = getattr(self.queue_panel, "cancel_pending_imports", None)
        if callable(cancel_imports):
            try:
                cancel_imports()
            except Exception:  # noqa: BLE001 - 退出路径不能因待导入取消失败而崩溃
                log.exception("取消失败：无法停止待执行的批量导入")

        if self._worker_is_running():
            self._cancel_worker_once()
        weights_thread = self._weights_thread
        if self._thread_is_alive(weights_thread) and self._weights_cancel is not None:
            self._weights_cancel.set()

        worker = self.worker
        finished = getattr(worker, "finished", None) if worker is not None else None
        connect = getattr(finished, "connect", None)
        if callable(connect):
            try:
                connect(self._on_exit_resource_changed)
            except (RuntimeError, TypeError):
                pass

        if self._worker_is_running() or self._thread_is_alive(self._weights_thread):
            self._exit_poll_timer.start()
        else:
            self._maybe_continue_exit()

    def _on_exit_resource_changed(self, *_args: object) -> None:
        self._maybe_continue_exit()

    def _maybe_continue_exit(self) -> None:
        if self._exit_phase != "stopping":
            return
        if self._worker_is_running() or self._thread_is_alive(self._weights_thread):
            return
        self._exit_poll_timer.stop()
        if not self._thread_is_alive(self._weights_thread):
            self._weights_thread = None
            self._weights_cancel = None
        self._begin_exit_save()

    def _begin_exit_save(self) -> None:
        if self._exit_phase != "stopping":
            return
        self._exit_phase = "saving"
        try:
            self._collect_settings()
            future = self.persist_settings()
            future.add_done_callback(lambda done: self._post(self._on_exit_save_done, done))
        except Exception as exc:  # noqa: BLE001 - 保存/等待边界失败也必须自动关窗
            log.warning("退出前保存设置失败，仍将关闭窗口：%s", exc)
            self._exit_phase = "closing"
            QTimer.singleShot(0, self._complete_exit_close)

    def _on_exit_save_done(self, future) -> None:
        if self._exit_phase != "saving":
            return
        try:
            saved = future.result()
        except Exception as exc:  # noqa: BLE001 - 失败按既有安全回退处理
            log.warning("退出前设置保存失败，仍将关闭窗口：%s", exc)
        else:
            if not saved:
                log.warning("退出前设置保存失败，仍将关闭窗口")
        self._exit_phase = "closing"
        QTimer.singleShot(0, self._complete_exit_close)

    def _complete_exit_close(self) -> None:
        if self._exit_phase != "closing":
            return
        self.close()

    # ==================================================================
    # 环境
    # ==================================================================
    def _restyle(self, widget: QWidget) -> None:
        """改完 objectName 后重新应用样式表。"""
        widget.style().unpolish(widget)
        widget.style().polish(widget)

    def _apply_report(self) -> None:
        report = self.report
        if report is None:
            # 自检还在后台跑：先明确地显示「检测中」，而不是谎报「缺少依赖」。
            self.env_badge.setText("检测中…")
            self.env_badge.setObjectName("Status")
            self.env_badge.setToolTip("正在后台检测依赖、torch 与模型权重")
            self._restyle(self.env_badge)
            return
        if report.ready:
            text = "环境就绪"
            style = "StatusOk"
        elif not report.deps_ready:
            text = "缺少依赖"
            style = "StatusError"
        else:
            text = "环境不完整"
            style = "StatusWarn"
        self.env_badge.setText(text)
        self.env_badge.setObjectName(style)
        self.env_badge.setToolTip(report.summary() + "\n" + "\n".join(report.issues()))
        self.env_badge.style().unpolish(self.env_badge)
        self.env_badge.style().polish(self.env_badge)

        if report.gpu_available:
            self.device_combo.setItemText(2, f"CUDA（{report.gpu_name or 'NVIDIA'}）")
        if report.weights_ready:
            self.drop_hint.setText("把音频文件拖到窗口任意位置也可以 · 分离模型已缓存")
        else:
            self.drop_hint.setText("把音频文件拖到窗口任意位置也可以 · 首次分离会下载约 400MB 模型")

    def _probe_environment(self, *, first_run: bool = False, announce: bool = False) -> None:
        """在后台跑一次环境自检，结果回到界面线程再应用。

        `environment.inspect()` 会真的 `import torch`；导入失败时还要走
        `installer.torch_state()` 里那条 15 秒超时的 nvidia-smi 子进程。
        放在 GUI 线程上就是首屏假死，连「检测中…」徽章都画不出来。
        """
        if self._probing:
            return
        self._probing = True

        def work() -> None:
            try:
                report = environment.inspect()
            except Exception:  # noqa: BLE001 - 自检失败不该拖垮窗口
                log.exception("环境自检失败")
                report = environment.EnvironmentReport()
            self._post(self._on_environment_ready, report, first_run, announce)

        threading.Thread(target=work, name="env-probe", daemon=True).start()

    def _on_environment_ready(
        self,
        report: environment.EnvironmentReport,
        first_run: bool,
        announce: bool,
    ) -> None:
        self._probing = False
        if self._exit_phase != "open":
            return
        self.report = report
        self._apply_report()
        if announce:
            QMessageBox.information(
                self,
                "环境检测",
                report.summary() + "\n\n" + "\n".join(report.issues() or ["一切正常"]),
            )
        if first_run:
            self._check_environment_on_start()

    def _check_environment_on_start(self) -> None:
        if self._exit_phase != "open":
            return
        if self.report is None or self.report.deps_ready:
            return
        missing = "、".join(label for _m, label in self.report.missing[:4]) or "核心依赖"
        reply = QMessageBox.question(
            self,
            "运行环境不完整",
            f"检测到缺少：{missing}\n\n是否现在打开依赖安装向导自动补齐？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._open_dependency_dialog()

    def _recheck_environment(self) -> None:
        if self._exit_phase != "open":
            return
        self._probe_environment(announce=True)

    def _open_dependency_dialog(self) -> None:
        if self._exit_phase != "open":
            return
        # 把首屏那次自检的结果带进去：对话框里再 inspect() 一次就是重复的
        # 「import torch / 问 nvidia-smi」，白卡两秒。
        dialog = DependencyDialog(self, auto_start=False, report=self.report)
        dialog.exec()
        if dialog.succeeded:
            self._probe_environment()

    def _download_weights(self) -> None:
        if self._exit_phase != "open":
            return
        from ..core import weights

        if self._thread_is_alive(self._weights_thread):
            QMessageBox.information(self, "模型权重", "权重正在下载，请等待当前任务完成。")
            return
        ready_check = self._weights_ready_check or weights.weights_ready
        if ready_check():
            QMessageBox.information(self, "模型权重", f"权重已就绪：\n{weights.checkpoints_dir()}")
            return
        confirm = QMessageBox.question(
            self,
            "下载模型权重",
            "htdemucs_ft 权重约 400MB，将从官方源多连接下载。\n下载期间界面会保持响应，是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        self.status_label.setText("正在下载模型权重…")
        self.progress.setValue(0)
        self._weights_cancel = threading.Event()
        cancel_event = self._weights_cancel
        downloader = self._weights_downloader or weights.ensure_weights

        def work() -> None:
            ok = False
            try:
                ok = downloader(
                    on_progress=lambda frac, text: self._post(self._on_progress, frac, text),
                    on_log=lambda text: self._post(self._append_log, text),
                    cancel=cancel_event,
                )
            except Exception:  # noqa: BLE001 - 线程里的失败也要回到界面
                log.exception("模型权重下载异常")
            self._post(self._on_weights_done, ok)

        factory = self._weights_thread_factory or threading.Thread
        self._weights_thread = factory(target=work, name="weights-download", daemon=True)
        self._weights_thread.start()

    def _on_weights_done(self, ok: bool) -> None:
        if self._exit_phase != "open":
            # 停止态不再改状态行、不再探测环境；等实际线程退出后继续退出。
            self._maybe_continue_exit()
            return
        if not self._thread_is_alive(self._weights_thread):
            self._weights_thread = None
            self._weights_cancel = None
        else:
            # 回调可能先于线程体返回；稍后清理引用，期间退出检查仍能看到它。
            QTimer.singleShot(5, self._clear_finished_weights_thread)
        self._probe_environment()
        if ok:
            self.progress.setValue(1000)
            self.status_label.setText("模型权重已就绪")
        else:
            self.progress.setValue(0)
            self.status_label.setText("模型下载失败，可稍后重试")

    def _clear_finished_weights_thread(self) -> None:
        if self._exit_phase != "open":
            return
        if self._thread_is_alive(self._weights_thread):
            QTimer.singleShot(5, self._clear_finished_weights_thread)
            return
        self._weights_thread = None
        self._weights_cancel = None

    # ==================================================================
    # 交互
    # ==================================================================
    def _browse_files(self) -> None:
        if self._exit_phase != "open":
            return
        start_dir = ""
        if self.settings.recent_files:
            start_dir = str(Path(self.settings.recent_files[0]).parent)
        paths, _ = QFileDialog.getOpenFileNames(self, "添加歌曲", start_dir, AUDIO_FILTER)
        if paths:
            self.queue_panel.add_paths(paths)
            self._remember(paths[-1])

    def _browse_output_dir(self) -> None:
        if self._exit_phase != "open":
            return
        start = self.output_edit.text().strip() or str(self.settings.resolved_output_dir())
        path = QFileDialog.getExistingDirectory(self, "选择输出目录", start)
        if path:
            self.output_edit.setText(path)

    def _remember(self, path: str) -> None:
        if self._exit_phase != "open":
            return
        self.settings.remember_file(path)
        self.persist_settings()

    def _on_theme_changed(self) -> None:
        if self._exit_phase != "open":
            return
        mode = str(self.theme_combo.currentData())
        self.theme.apply(mode)
        self.settings.theme = mode
        self.persist_settings()

    def _on_param_changed(self, _key: str, _value: object) -> None:
        if self._exit_phase != "open":
            return
        self._validate_custom_params()

    def _reset_params(self) -> None:
        if self._exit_phase != "open":
            return
        for row in self.params_rows.values():
            row.set_value(row.spec.default, emit=False)
        for row in self.choice_rows.values():
            row.set_value(row.spec.default)
        self._validate_custom_params()
        self.status_label.setText("参数已恢复默认")

    def _validate_custom_params(self) -> None:
        result = param_registry.parse_custom_params(self.custom_edit.toPlainText() if hasattr(self, "custom_edit") else "")
        if not result.values and not result.errors and not result.unknown:
            self.custom_status.setText("")
            return
        message = result.message()
        self.custom_status.setText(message)
        self.custom_status.setObjectName("StatusError" if result.errors else "Faint")
        self.custom_status.style().unpolish(self.custom_status)
        self.custom_status.style().polish(self.custom_status)

    def _toggle_log(self, visible: bool) -> None:
        self.log_view.setVisible(visible)
        self.log_toggle.setText("隐藏日志" if visible else "显示日志")

    def _append_log(self, text: str) -> None:
        self.log_view.appendPlainText(text)

    def _post(self, fn, *args) -> None:
        """把子线程里的界面更新排到主线程执行。

        不能再用 `QTimer.singleShot`：定时器属于调用线程，`threading.Thread`
        里没有 Qt 事件循环，回调会被静默丢弃。
        """
        try:
            self._bridge.invoke.emit(lambda: fn(*args))
        except RuntimeError:  # 窗口已在销毁途中，丢弃这次更新
            log.debug("窗口已关闭，忽略一次界面更新")

    def _run_posted(self, fn) -> None:  # 由 _bridge.invoke 在界面线程里调用
        fn()

    def _update_convert_enabled(self) -> None:
        if self._exit_phase != "open":
            self.convert_button.setEnabled(False)
            return
        pending = len(self.queue.pending_items())
        running = self._worker_is_running()
        # 队列非空就允许点：全部完成的情况下由点击弹窗告诉用户为什么没开始，
        # 比一个没有任何反馈的禁用按钮更容易理解。
        self.convert_button.setEnabled(self.queue.total > 0 and not running)
        if running:
            return
        if not self.queue.total:
            self.convert_button.setToolTip("队列为空，先添加歌曲")
        elif not pending:
            self.convert_button.setToolTip("全部已完成；再点一次可以重新转换")
        else:
            self.convert_button.setToolTip(f"将转换 {pending} 首曲目")

    def _on_queue_changed(self) -> None:
        if self._exit_phase != "open":
            self._update_convert_enabled()
            return
        self._save_queue()
        self._update_convert_enabled()

    def _on_import_progress(self, processed: int, total: int, waiting: int = 0) -> None:
        if self._exit_phase != "open":
            return
        text = f"正在导入歌曲 {processed}/{total}…"
        if waiting:
            text += f"（另有 {waiting} 批等待）"
        if self._import_status_previous is None:
            self._import_status_previous = self.status_label.text()
        elif (
            self._import_status_last is not None
            and self.status_label.text() != self._import_status_last
        ):
            # 导入期间批次自身更新了状态（如「正在取消…」）；收尾时恢复最新值。
            self._import_status_previous = self.status_label.text()
        self._import_status_last = text
        self.status_label.setText(text)

    def _on_import_finished(self) -> None:
        previous = self._import_status_previous
        last = self._import_status_last
        self._import_status_previous = None
        self._import_status_last = None
        if self._exit_phase != "open":
            return
        if previous is not None and self.status_label.text() == last:
            self.status_label.setText(previous)

    def _on_paths_rejected(self, rejected: list) -> None:
        if self._exit_phase != "open" or not rejected:
            return
        lines = [f"{Path(path).name or path}：{reason}" for path, reason in rejected[:6]]
        if len(rejected) > 6:
            lines.append(f"…共 {len(rejected)} 个未能加入")
        QMessageBox.warning(self, "部分文件未加入队列", "\n".join(lines))

    def _save_queue(self) -> Future:
        return self.persist_settings()

    # ==================================================================
    # 转换流程
    # ==================================================================
    def _current_params(self) -> TranscriptionParams:
        payload: dict[str, object] = {}
        for key, row in self.params_rows.items():
            payload[key] = row.value
        for key, row in self.choice_rows.items():
            payload[key] = row.value
        # 自定义参数覆盖上面的滑块值
        custom = param_registry.parse_custom_params(self.custom_edit.toPlainText())
        payload.update(custom.values)
        return TranscriptionParams.from_mapping(payload)

    def _make_options(self) -> BatchOptions:
        out_text = self.output_edit.text().strip()
        out_dir = (
            Path(out_text).expanduser().resolve()
            if out_text
            else paths.default_output_dir().resolve()
        )
        return BatchOptions(
            out_dir=out_dir,
            model=str(self.model_combo.currentData()),
            device=str(self.device_combo.currentData()),
            vocals_only=self.vocals_only_check.isChecked(),
            overwrite=self.overwrite_check.isChecked(),
            params=self._current_params(),
            write_csv=self.csv_check.isChecked(),
        )

    def _on_convert_clicked(self) -> None:
        if self._exit_phase != "open":
            return
        if self._worker_is_running():
            return

        custom = param_registry.parse_custom_params(self.custom_edit.toPlainText())
        if custom.errors:
            QMessageBox.warning(self, "自定义参数有误", "；".join(custom.errors))
            return
        if custom.unknown:
            reply = QMessageBox.question(
                self,
                "存在未知参数",
                "以下参数无法识别，将被忽略：\n" + "、".join(custom.unknown) + "\n\n仍然继续？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        if self.report is None:
            # 自检在后台线程里跑，回到上次队列的用户可能比它先动手。
            QMessageBox.information(
                self,
                "还在检测环境",
                "环境自检还没结束，稍等一两秒再点「开始转换」。",
            )
            return

        if self.report.missing:
            QMessageBox.warning(
                self,
                "依赖缺失",
                "当前缺少运行依赖，请先在「⋯ → 安装 / 修复依赖」中补齐。",
            )
            return

        # 批次开始前扫一遍：用户可能在程序开着的时候清空了输出目录。
        self._verify_products()

        items = self.queue.pending_items()
        if not items:
            items = self._rearm_finished_tracks()
            if not items:
                self._update_convert_enabled()
                return

        options = self._make_options()
        self._remember(items[0].path)

        self.log_view.clear()
        self.log_view.appendPlainText(f"本批曲目：{len(items)} 首")
        self.log_view.appendPlainText(
            f"参数：{param_registry.describe_params(options.params.as_mapping())}"
        )
        self.progress.setValue(0)
        self.status_label.setText("准备开始…")
        self._set_running(True)

        self._cancelled_worker = None
        self.worker = BatchWorker(items, options, parent=self)
        self.worker.progress.connect(self._on_progress)
        self.worker.trackProgress.connect(self._on_track_progress)
        self.worker.logged.connect(self._append_log)
        self.worker.trackChanged.connect(self._on_track_changed)
        self.worker.finishedOk.connect(self._on_finished)
        self.worker.failed.connect(self._on_failed)
        self.worker.cancelledByUser.connect(self._on_cancelled)
        self.worker.finished.connect(self._on_worker_finished)
        self._start_heartbeat()
        self.worker.start()

    def _rearm_finished_tracks(self) -> list[QueueItem]:
        """队列里没有待转换的曲目时，问一句要不要把已完成的放回队列。

        3.0.0 这里弹的是「请先删除它再重新添加」：删了再加会丢掉批次目录与
        产物主名，等于让用户从头再来。`QueueItem.mark_pending()` 本来就是为
        这个场景写的，只是没人接上。

        放回队列时**刻意保留** `batch_dir` 与 `stem`：一首曲目重跑写回它自己
        的批次目录与主名，覆盖上一批的产物，已经分离好的人声轨还能直接复用。
        这与「新批次不复用别人目录」不冲突——回到的是它自己的目录。
        """
        done = [i for i in self.queue.items if i.track_status is TrackStatus.DONE]
        if not done:
            QMessageBox.information(self, "没有待转换的曲目", "队列里没有可转换的曲目，先导入歌曲吧。")
            return []
        reply = QMessageBox.question(
            self,
            "全部已完成",
            f"队列里 {len(done)} 首都已完成。要重新转换吗？\n"
            "会写回它们各自的批次目录并覆盖上一批产物；人声轨已分离好的会直接复用。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return []
        for item in done:
            item.mark_pending()
        self.queue_panel.refresh_items(done)
        self._save_queue()
        return self.queue.pending_items()

    def _reconvert_track(self, item: QueueItem) -> None:
        """右键「重新转换」：放回待转换；队列里没有别的活时直接开跑。

        写回它自己的批次目录与主名，覆盖上一批产物；人声轨还在就直接复用。
        """
        if self._exit_phase != "open":
            return
        if self._worker_is_running():
            QMessageBox.information(self, "正在转换", "等当前批次结束后再重新转换这一首。")
            return
        others = [i for i in self.queue.pending_items() if i is not item]
        item.mark_pending()
        self.queue_panel.refresh_items([item])
        self._save_queue()
        if others:
            self._append_log(f"已把「{item.display_name}」放回待转换；点「开始转换」会连同其他待转换曲目一起跑")
            self._update_convert_enabled()
            return
        self._on_convert_clicked()

    def _on_track_changed(self, item: QueueItem) -> None:
        if not self.queue_panel.update_track(item):
            self.queue_panel.sync_tracks()
        if self._exit_phase != "open":
            # 停止态仍把最终状态画到行上，但不落盘、不碰心跳或退出状态；
            # 最终快照会在所有后台收尾后一次保存。
            return
        self._save_queue()
        # 一首曲目「真开跑」了：计时从这里开始，而不是从批次开始。
        if item.track_status is TrackStatus.RUNNING:
            self._track_name = item.display_name
            self._stall_reported = False
            self._pacer.begin_track(time.monotonic())

    def _verify_products(self) -> int:
        """状态是完成、产物却已不在的曲目，退回待转换。

        查看产物要碰磁盘，所以只在启动时和批次开始前各扫一次，不在每次刷新
        队列时做。
        """
        if self._exit_phase != "open":
            return 0
        downgraded = downgrade_missing_products(self.queue.items)
        if not downgraded:
            return 0
        self.queue_panel.refresh_items(downgraded)
        self._save_queue()
        self._append_log(f"{len(downgraded)} 首曲目的产物已不在，已退回待转换")
        return len(downgraded)

    def _verify_products_on_start(self) -> None:
        if self._exit_phase != "open":
            return
        if self._verify_products():
            self._update_convert_enabled()

    def _show_track_error(self, item: QueueItem) -> None:
        """「查看失败原因」：把原因摊开给用户，且允许直接复制。"""
        TextDialog(item.display_name, item.error or "这首曲目没有记录失败原因。", self).exec()

    def _open_batch_dir(self, batch_dir: str) -> None:
        """「打开批次目录」：一次处理整批产物。"""
        if batch_dir:
            self._open_dir(Path(batch_dir))
            return
        self._open_output_dir()

    def _set_running(self, running: bool) -> None:
        if self._exit_phase != "open":
            self._freeze_for_exit()
            return
        self.cancel_button.setEnabled(running)
        self.queue_panel.set_locked(running)
        for widget in (
            self.model_combo,
            self.device_combo,
            self.output_edit,
            self.vocals_only_check,
            self.overwrite_check,
            self.csv_check,
            self.custom_edit,
            self.tabs,
        ):
            widget.setEnabled(not running)
        self._update_convert_enabled()

    def _on_cancel_clicked(self) -> None:
        if self._exit_phase != "open":
            return
        if self._worker_is_running():
            self._cancel_worker_once()
            self.status_label.setText("正在取消…")
            self.cancel_button.setEnabled(False)

    # ---- 心跳 -----------------------------------------------------------
    def _start_heartbeat(self) -> None:
        self._pacer.reset()
        self._track_name = None
        self._track_index = 0
        self._track_total = 0
        self._track_fraction = 0.0
        self._stall_reported = False
        self._heartbeat.start()

    def _stop_heartbeat(self) -> None:
        self._heartbeat.stop()
        self._pacer.reset()
        self._track_name = None
        self._stall_reported = False

    def _on_track_progress(self, index: int, total: int, fraction: float, _text: str) -> None:
        if self._exit_phase != "open":
            return
        self._track_index = int(index)
        self._track_total = int(total)
        self._track_fraction = max(0.0, min(1.0, float(fraction)))
        now = time.monotonic()
        self._pacer.observe(now, self._track_fraction, stage=pacing.stage_for(self._track_fraction))
        if self._stall_reported and not self._pacer.heartbeat(now).stalled:
            self._stall_reported = False
            self._append_log(f"恢复：{self._track_name or ''} 又有进度了")
        self._render_heartbeat(now)

    def _on_heartbeat(self) -> None:
        if self._exit_phase != "open":
            return
        if self._track_name is None or not (self.worker and self.worker.isRunning()):
            return
        self._render_heartbeat(time.monotonic())

    def _render_heartbeat(self, now: float) -> None:
        if self._track_name is None:
            return
        beat = self._pacer.heartbeat(now)
        self.status_label.setText(
            pacing.status_text(
                index=self._track_index,
                total=self._track_total,
                name=self._track_name,
                heartbeat=beat,
            )
        )
        if beat.stalled and not self._stall_reported:
            self._stall_reported = True
            # 状态行自己会说「仍在分离」，日志只补一行时间戳，不弹窗。
            self._append_log(
                f"等待响应：{self._track_name} 已 {beat.elapsed_text()}，超过 {beat.threshold:.0f} 秒没有新进度"
            )

    def _on_progress(self, fraction: float, text: str) -> None:
        if self._exit_phase != "open":
            return
        self.progress.setValue(int(max(0.0, min(1.0, fraction)) * 1000))
        # 有曲目在跑时状态行归心跳管；批次级的「第 N/M 首 · …」只当兜底。
        if self._track_name is None:
            self.status_label.setText(text)

    def _on_finished(self, result: BatchResult) -> None:
        exiting = self._exit_phase != "open"
        self._stop_heartbeat()
        self._last_result = result
        self.progress.setValue(1000)
        self.queue_panel.sync_tracks()
        if not exiting:
            self._save_queue()

        # 规格要求汇总同时给出成功数与失败数，所以失败数为 0 也写出来。
        summary = f"成功 {result.ok_count} · 失败 {result.failed_count}"
        if not exiting:
            self.status_label.setText(f"批次结束 · {summary} · 用时 {result.elapsed_s:.1f}s")
        self._append_log(f"批次结束：{summary}，用时 {result.elapsed_s:.1f}s")

        lines = [f"<b>{summary}</b>"]
        if result.failed:
            # 规格要求汇总里就给出「失败曲目名与各自的原因」，不能只让用户去
            # 折叠的日志里找：每一首占一行，名字和原因都按用户输入转义。
            for failure in result.failed:
                lines.append(
                    f"{escape(failure.item.display_name)}：{escape(failure.reason)}"
                )
                self._append_log(f"  失败：{failure.item.display_name} — {failure.reason}")
        links = [
            f'<a href="{Path(batch_dir).expanduser().resolve().as_uri()}">批次目录</a>'
            for batch_dir in result.batch_dirs
        ]
        if links:
            lines.append(" · ".join(links))
        self.result_label.setText("<br>".join(lines))

    def _on_failed(self, message: str) -> None:
        exiting = self._exit_phase != "open"
        self._stop_heartbeat()
        if not exiting:
            self.progress.setValue(0)
            self.status_label.setText("批次失败")
        self._append_log("错误：" + message)
        if not exiting:
            self.log_view.setVisible(True)
            self.log_toggle.setChecked(True)
        self.queue_panel.sync_tracks()
        if not exiting:
            self._save_queue()
            QMessageBox.critical(self, "批次失败", message)

    def _on_cancelled(self, result: BatchResult | None = None) -> None:
        exiting = self._exit_phase != "open"
        self._stop_heartbeat()
        self.queue_panel.sync_tracks()
        if not exiting:
            self._save_queue()
        self._append_log("用户取消了批次")
        if exiting:
            if result is not None:
                self._append_log(f"批次结束：{result.summary_text()}")
            return
        # 取消不是错误：不弹窗，只把「已取消」与前后的成败数写清楚。
        if result is None:
            self.status_label.setText("已取消")
            return
        # `summary_text()` 本身就以「已取消 · …」开头，这里再拼一次会得到
        # 「已取消 · 已取消 · …」。两种展示都只拿它当唯一来源。
        self.status_label.setText(result.summary_text())
        self._append_log(f"批次结束：{result.summary_text()}")
        self.result_label.setText(f"<b>{escape(result.summary_text())}</b>")

    def _on_worker_finished(self) -> None:
        if self._exit_phase != "open":
            self._maybe_continue_exit()
            return
        self._set_running(False)
        self._update_convert_enabled()

    # ==================================================================
    # 杂项
    # ==================================================================
    def _open_output_dir(self) -> None:
        text = self.output_edit.text().strip()
        target = Path(text).expanduser().resolve() if text else paths.default_output_dir().resolve()
        self._open_dir(target)

    def _open_dir(self, target: Path) -> None:
        if not target.exists():
            try:
                target.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                QMessageBox.warning(self, "无法打开", str(exc))
                return
        self._open_path(target)

    def _open_products(self, item: QueueItem) -> None:
        """双击/右键「打开产物」：优先开 MIDI，没有就开它所在目录。"""
        for candidate in item.products:
            if Path(candidate).is_file():
                self._open_path(Path(candidate))
                return
        if item.batch_dir:
            self._open_dir(Path(item.batch_dir))
            return
        QMessageBox.information(self, "暂无产物", "这首曲目还没有生成可打开的文件。")

    def _open_path(self, target: Path) -> None:
        if sys.platform.startswith("win"):
            try:
                os.startfile(str(target))  # type: ignore[attr-defined]
                return
            except OSError:
                pass
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def _show_about(self) -> None:
        report = self.report
        if report is None:
            detail = "<p>正在后台检测环境…</p>"
        else:
            detail = (
                f"<p>Python {report.python_version}<br>"
                f"torch {report.torch_version or '未安装'}"
                f"{'（CUDA ' + report.cuda_version + '）' if report.cuda_version else ''}<br>"
                f"{'GPU：' + report.gpu_name if report.gpu_available else '运行设备：CPU'}</p>"
            )
        QMessageBox.about(
            self,
            "关于 vocal2midi",
            f"<h3>vocal2midi {__version__}</h3>"
            "<p>人声分离（Demucs） + 人声转 MIDI（SwiftF0）</p>"
            f"{detail}"
            f"<p>设置文件：{paths.settings_file()}</p>",
        )

    # ---- 全局拖放 -------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if self._exit_phase != "open":
            event.ignore()
            return
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        if self._exit_phase != "open":
            event.ignore()
            return
        dropped = [url.toLocalFile() for url in event.mimeData().urls() if url.toLocalFile()]
        if not dropped:
            event.ignore()
            return
        # 这里不预先按扩展名过滤：`check_importable` 会逐条给出拒绝原因，
        # 再由 `rejected` 信号弹窗告诉用户。自己静默过滤等于把提示吞掉。
        self.queue_panel.add_paths(dropped)
        event.acceptProposedAction()
