"""队列面板：曲目列表 + 增删按钮 + 产物取件。

界面只负责显示与点击，队列的增删排序与状态都由 `core.queue` 决定。
"""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.pacing import STAGE_LABELS, format_duration
from ..core.queue import Queue, QueueItem, TrackStatus

log = logging.getLogger("vocal2midi.queue_panel")

_ROLE_INDEX = Qt.ItemDataRole.UserRole + 1

# 少量路径保持同步快路径（既有调用方依赖返回后立刻可见）；达到批量规模后
# 先反馈，再把校验、追加与刷新切成可取消的块，块间回到 Qt 事件循环。
_SYNC_IMPORT_LIMIT = 64
_IMPORT_CHUNK_SIZE = 32


@dataclass
class _ImportBatch:
    paths: tuple[str, ...]
    cursor: int = 0
    accepted: int = 0
    rejected: list[tuple[str, str]] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.paths)


class QueueListWidget(QListWidget):
    """接收拖放的曲目列表。"""

    pathsDropped = Signal(list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setAlternatingRowColors(False)
        self.setMinimumHeight(150)
        self.setObjectName("QueueList")

    # ---- 拖放 -----------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if self.acceptDrops() and event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if self.acceptDrops() and event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        if not self.acceptDrops():
            event.ignore()
            return
        if not event.mimeData().hasUrls():
            super().dropEvent(event)
            return
        paths = [url.toLocalFile() for url in event.mimeData().urls()]
        paths = [p for p in paths if p]
        if paths:
            self.pathsDropped.emit(paths)
            event.acceptProposedAction()
        else:
            event.ignore()


class QueuePanel(QWidget):
    """曲目队列的完整界面。"""

    changed = Signal()  # 队列内容变了（增删）
    rejected = Signal(list)  # [(路径, 原因)]
    openProducts = Signal(object)  # QueueItem
    openBatchDir = Signal(object)  # QueueItem
    errorRequested = Signal(object)  # QueueItem，要看失败原因
    reconvertRequested = Signal(object)  # QueueItem，已完成的要重跑
    openBatchDirRequested = Signal(str)  # 要整体取件的批次目录，空串 = 无
    importProgress = Signal(int, int, int)  # 已处理/本批总数/排队中的后续批次数
    importFinished = Signal()  # 没有正在处理或排队的导入了

    def __init__(self, queue: Queue, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.queue = queue
        self._locked = False
        self._exit_locked = False
        self._import_active: _ImportBatch | None = None
        self._import_waiting: deque[_ImportBatch] = deque()
        self._import_stopped = False
        self._import_timer = QTimer(self)
        self._import_timer.setSingleShot(True)
        self._import_timer.setInterval(0)
        self._import_timer.timeout.connect(self._process_import_chunk)
        self._build()

    # ---- 构建 -----------------------------------------------------------
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

        self.list = QueueListWidget()
        self.list.pathsDropped.connect(self.add_paths)
        self.list.itemDoubleClicked.connect(self._on_double_click)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._on_context_menu)
        self.list.itemSelectionChanged.connect(self._refresh_buttons)
        outer.addWidget(self.list, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.add_button = QPushButton("添加歌曲…")
        self.add_button.clicked.connect(lambda: self.addRequested.emit())
        row.addWidget(self.add_button)

        self.remove_button = QPushButton("删除")
        self.remove_button.clicked.connect(self.remove_selected)
        row.addWidget(self.remove_button)

        self.clear_button = QPushButton("清空")
        self.clear_button.clicked.connect(self.clear_queue)
        row.addWidget(self.clear_button)

        self.up_button = QPushButton("上移")
        self.up_button.clicked.connect(self.move_selected_up)
        row.addWidget(self.up_button)

        self.down_button = QPushButton("下移")
        self.down_button.clicked.connect(self.move_selected_down)
        row.addWidget(self.down_button)

        # 整体取件：一次处理一整批产物，而不用逐首点开。具体开哪个目录
        # 由主窗口决定（它知道上一次批次写了哪里），这里只负责发出请求。
        self.batch_dir_button = QPushButton("打开批次目录")
        self.batch_dir_button.clicked.connect(
            lambda: self.openBatchDirRequested.emit(self._batch_dir_target())
        )
        row.addWidget(self.batch_dir_button)

        row.addStretch(1)

        self.count_label = QLabel("队列为空")
        self.count_label.setObjectName("Faint")
        row.addWidget(self.count_label)
        outer.addLayout(row)

        self.refresh()

    # 追加到末尾，方便主窗口接上「添加歌曲…」
    addRequested = Signal()

    # ---- 显示 -----------------------------------------------------------
    def refresh(self, keep_row: int | None = None) -> None:
        current = self.list.currentRow() if keep_row is None else keep_row
        self.list.blockSignals(True)
        self.list.clear()
        for index, item in enumerate(self.queue.items):
            entry = QListWidgetItem(self._row_text(item))
            entry.setData(_ROLE_INDEX, index)
            entry.setToolTip(self._row_tooltip(item))
            self.list.addItem(entry)
        self.list.blockSignals(False)
        if 0 <= current < self.list.count():
            self.list.setCurrentRow(current)
        self._refresh_buttons()

    def _row_for_item(self, item: QueueItem) -> int | None:
        """找到曲目在列表里的行号；只按对象身份匹配，不改动列表。"""
        for row, candidate in enumerate(self.queue.items):
            if candidate is item:
                return row
        return None

    def _update_entry(self, row: int, item: QueueItem) -> None:
        entry = self.list.item(row)
        if entry is None:
            return
        entry.setText(self._row_text(item))
        entry.setData(_ROLE_INDEX, row)
        entry.setToolTip(self._row_tooltip(item))

    def update_track(self, item: QueueItem) -> bool:
        """只刷新一首曲目对应的行和汇总，保持选择、当前行与滚动位置。"""
        row = self._row_for_item(item)
        if row is None or row >= self.list.count():
            return False
        self._update_entry(row, item)
        self._refresh_buttons()
        return True

    def refresh_items(self, items) -> None:
        """原位刷新给定曲目的行；队列结构变化时回退到完整重建。"""
        if self.list.count() != self.queue.total:
            self.refresh()
            return
        wanted = {id(item) for item in items}
        for row, item in enumerate(self.queue.items):
            if id(item) in wanted:
                self._update_entry(row, item)
        self._refresh_buttons()

    def sync_tracks(self) -> None:
        """原位同步整张列表的行文本与汇总，不清空列表、不动选择与滚动。"""
        if self.list.count() != self.queue.total:
            self.refresh()
            return
        for row, item in enumerate(self.queue.items):
            self._update_entry(row, item)
        self._refresh_buttons()

    @staticmethod
    def _row_text(item: QueueItem) -> str:
        status = item.track_status
        text = f"{status.marker}  {item.display_name}"
        # 「这一首花了多久」「它死在哪个阶段」只有跑过的曲目才有。
        if status is TrackStatus.DONE and item.elapsed_s > 0:
            text += f"    · 用时 {format_duration(item.elapsed_s)}"
        if status is TrackStatus.FAILED and item.stage:
            text += f"    · 停在{STAGE_LABELS.get(item.stage, item.stage)}"
        if status is TrackStatus.FAILED and item.error:
            reason = item.error.splitlines()[0]
            text += f"    — {reason[:80]}"
        return text

    @staticmethod
    def _row_tooltip(item: QueueItem) -> str:
        status = item.track_status
        lines = [f"路径：{item.path}", f"状态：{status.label}"]
        if item.batch_dir:
            lines.append(f"批次目录：{item.batch_dir}")
        if item.stem:
            lines.append(f"产物主名：{item.stem}")
        if status is TrackStatus.DONE and item.elapsed_s > 0:
            lines.append(f"用时：{format_duration(item.elapsed_s)}")
        if status is TrackStatus.FAILED and item.stage:
            lines.append(f"停在：{STAGE_LABELS.get(item.stage, item.stage)}")
        if status is TrackStatus.FAILED and item.error:
            lines.append(f"失败原因：{item.error}")
        if status is TrackStatus.DONE:
            lines.append("双击可打开产物")
        return "\n".join(lines)

    def _refresh_buttons(self) -> None:
        has_selection = bool(self.list.selectedItems())
        running = self._locked
        row = self._selected_row()
        self.remove_button.setEnabled(has_selection and not running)
        self.clear_button.setEnabled(self.queue.total > 0 and not running)
        # 跑批期间特意允许继续加歌：批次开始时已经取过快照，新加的歌
        # 只会等下一批，不会插进正在跑的那批里。
        self.add_button.setEnabled(not self._exit_locked and not self._import_stopped)
        self.up_button.setEnabled(not running and row is not None and row > 0)
        self.down_button.setEnabled(
            not running and row is not None and row < self.queue.total - 1
        )
        self.batch_dir_button.setEnabled(self._batch_dir_target() is not None)

        if self._import_active is not None:
            batch = self._import_active
            parts = [f"正在导入 {batch.cursor}/{batch.total}", f"队列共 {self.queue.total} 首"]
            if self._import_waiting:
                parts.append(f"另有 {len(self._import_waiting)} 批等待")
            self.count_label.setText(" · ".join(parts))
            return

        counts = self.queue.counts()
        if not self.queue.total:
            self.count_label.setText("队列为空")
            return
        parts = [f"共 {self.queue.total} 首"]
        for status in (TrackStatus.PENDING, TrackStatus.RUNNING, TrackStatus.DONE, TrackStatus.FAILED):
            if counts[status.value]:
                parts.append(f"{status.label} {counts[status.value]}")
        self.count_label.setText(" · ".join(parts))

    def _batch_dir_target(self) -> str:
        """会拿哪个批次目录去打开：先看选中那首，再看整个队列。"""
        item = self.selected_item()
        if item is not None and item.batch_dir:
            return item.batch_dir
        for candidate in reversed(self.queue.items):
            if candidate.batch_dir:
                return candidate.batch_dir
        return ""

    def set_locked(self, locked: bool) -> None:
        """跑批期间：允许删改队列吗？不允许删，但允许继续拖入。"""
        self._locked = locked
        self._refresh_buttons()

    def lock_for_exit(self) -> None:
        """安全退出期间冻结所有队列编辑入口，同时保留选择、滚动与查看。"""
        self._exit_locked = True
        self.list.setAcceptDrops(False)
        self._refresh_buttons()

    def _selected_row(self) -> int | None:
        entries = self.list.selectedItems()
        if len(entries) != 1:
            return None
        return self.list.row(entries[0])

    def selected_item(self) -> QueueItem | None:
        """当前选中的那一首（多选或无选中时为 None）。"""
        row = self._selected_row()
        return None if row is None else self._item_at(row)

    def move_selected_up(self) -> None:
        if self._exit_locked:
            return
        row = self._selected_row()
        if row is None or row <= 0:
            return
        self.queue.move_up(row)
        self.refresh(keep_row=row - 1)
        self.list.setCurrentRow(row - 1)
        self.changed.emit()

    def move_selected_down(self) -> None:
        if self._exit_locked:
            return
        row = self._selected_row()
        if row is None or row >= self.queue.total - 1:
            return
        self.queue.move_down(row)
        self.refresh(keep_row=row + 1)
        self.list.setCurrentRow(row + 1)
        self.changed.emit()

    # ---- 增删 -----------------------------------------------------------
    def add_paths(self, paths: list[str]) -> None:
        if self._exit_locked or self._import_stopped:
            return
        requested = list(paths)
        if not requested:
            return
        idle = self._import_active is None and not self._import_waiting
        if idle and len(requested) <= _SYNC_IMPORT_LIMIT:
            self._add_paths_sync(requested)
            return

        batch = _ImportBatch(tuple(requested))
        if self._import_active is None:
            self._import_active = batch
            self._refresh_buttons()
            self.importProgress.emit(0, batch.total, len(self._import_waiting))
            self._import_timer.start(0)
            return

        self._import_waiting.append(batch)
        self._refresh_buttons()
        active = self._import_active
        self.importProgress.emit(active.cursor, active.total, len(self._import_waiting))

    def _add_paths_sync(self, paths: list[str]) -> None:
        accepted, rejected = self.queue.add_paths(paths)
        if rejected:
            self.rejected.emit(rejected)
        if accepted:
            self.refresh()
            self.list.setCurrentRow(self.list.count() - 1)
            self.changed.emit()
        else:
            self._refresh_buttons()

    def _append_rows(self, items: list[QueueItem]) -> None:
        """在队尾追加新行；只有外部结构变化导致行数不一致时才重建。"""
        before = self.queue.total - len(items)
        if self.list.count() != before:
            self.refresh()
            return
        self.list.blockSignals(True)
        try:
            for offset, item in enumerate(items):
                row = before + offset
                entry = QListWidgetItem(self._row_text(item))
                entry.setData(_ROLE_INDEX, row)
                entry.setToolTip(self._row_tooltip(item))
                self.list.addItem(entry)
        finally:
            self.list.blockSignals(False)

    def _process_import_chunk(self) -> None:
        if self._import_stopped or self._import_active is None:
            return
        batch = self._import_active
        end = min(batch.total, batch.cursor + _IMPORT_CHUNK_SIZE)
        chunk = batch.paths[batch.cursor:end]
        accepted, rejected = self.queue.add_paths(chunk)
        if accepted:
            self._append_rows(accepted)
            batch.accepted += len(accepted)
        if rejected:
            batch.rejected.extend(rejected)
        batch.cursor = end
        self._refresh_buttons()
        self.importProgress.emit(batch.cursor, batch.total, len(self._import_waiting))
        if self._import_stopped or self._import_active is not batch:
            return
        if batch.cursor < batch.total:
            self._import_timer.start(0)
            return
        self._finish_import_batch(batch)

    def _finish_import_batch(self, finished: _ImportBatch) -> None:
        next_batch: _ImportBatch | None = None
        if self._import_waiting:
            next_batch = self._import_waiting.popleft()
            self._import_active = next_batch
        else:
            self._import_active = None
        self._refresh_buttons()
        if next_batch is not None:
            self.importProgress.emit(0, next_batch.total, len(self._import_waiting))
        else:
            self.importFinished.emit()
        if finished.accepted:
            self.changed.emit()
        if finished.rejected:
            self.rejected.emit(finished.rejected)
        if (
            next_batch is not None
            and not self._import_stopped
            and self._import_active is next_batch
        ):
            self._import_timer.start(0)

    def cancel_pending_imports(self) -> None:
        """停止尚未执行的导入块；保留已加入曲目并恢复正常状态显示。"""
        self._import_stopped = True
        self._import_timer.stop()
        active = self._import_active
        if active is None:
            if not self._import_waiting:
                self._refresh_buttons()
                return
        self._import_active = None
        self._import_waiting.clear()
        accepted = active.accepted if active is not None else 0
        self._refresh_buttons()
        if active is not None:
            self.importFinished.emit()
        if accepted:
            self.changed.emit()

    def remove_selected(self) -> None:
        if self._exit_locked:
            return
        rows = sorted({self.list.row(entry) for entry in self.list.selectedItems()}, reverse=True)
        if not rows:
            return
        names = [self._item_at(row).display_name for row in rows if self._item_at(row)]
        if not self._confirm_removal(names):
            return
        for row in rows:
            self.queue.remove_at(row)
        self.refresh()
        self.changed.emit()

    def clear_queue(self) -> None:
        if self._exit_locked:
            return
        if not self.queue.total:
            return
        names = [item.display_name for item in self.queue.items]
        if not self._confirm_removal(names):
            return
        self.queue.clear()
        self.refresh()
        self.changed.emit()

    def _confirm_removal(self, names: list[str]) -> bool:
        """删队列是不可撤销的，至少问一声，并说清楚不会删产物。"""
        if not names:
            return True
        if len(names) == 1:
            question = f"把「{names[0]}」从队列里移除？"
        else:
            question = f"把 {len(names)} 首曲目从队列里移除？"
        reply = QMessageBox.question(
            self,
            "移出队列",
            question + "\n已生成的产物不会被删除。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    # ---- 打开产物 -------------------------------------------------------
    def _item_at(self, row: int) -> QueueItem | None:
        if 0 <= row < self.queue.total:
            return self.queue.items[row]
        return None

    def _on_double_click(self, entry: QListWidgetItem) -> None:
        item = self._item_at(self.list.row(entry))
        if item is None:
            return
        if item.track_status is TrackStatus.DONE and item.products:
            self.openProducts.emit(item)
        elif item.batch_dir:
            self.openBatchDir.emit(item)

    def _on_context_menu(self, position) -> None:
        entry = self.list.itemAt(position)
        if entry is None:
            return
        item = self._item_at(self.list.row(entry))
        if item is None:
            return
        menu = QMenu(self)
        if item.products:
            act_open = QAction("打开产物", self)
            act_open.triggered.connect(lambda: self.openProducts.emit(item))
            menu.addAction(act_open)
        if item.batch_dir:
            act_dir = QAction("打开批次目录", self)
            act_dir.triggered.connect(lambda: self.openBatchDir.emit(item))
            menu.addAction(act_dir)
        if item.track_status is TrackStatus.FAILED and item.error:
            menu.addSeparator()
            act_reason = QAction("查看失败原因", self)
            act_reason.triggered.connect(lambda: self.errorRequested.emit(item))
            menu.addAction(act_reason)
        if item.track_status is TrackStatus.DONE and not self._exit_locked:
            menu.addSeparator()
            act_again = QAction("重新转换", self)
            act_again.triggered.connect(lambda: self.reconvertRequested.emit(item))
            menu.addAction(act_again)
        if menu.actions():
            menu.exec(self.list.viewport().mapToGlobal(position))
