"""队列面板的增量刷新：只改受影响行与汇总，保持用户的位置。

使用工单 01 固化的离屏夹具（唯一 QApplication、窗口边界替身、临时数据目录）。
这里只断言用户可见的行文本、悬停信息、计数、选择与滚动，不依赖具体调度实现。
"""

from __future__ import annotations

import contextlib

import pytest

from benchmarks.qt_fixture import (
    ensure_app,
    finish_window_persistence,
    isolated_data_dir,
    product_window_boundaries,
)
from vocal2midi.core.queue import QueueItem, TrackStatus
from vocal2midi.core.settings import Settings


@pytest.fixture(scope="module")
def app():
    return ensure_app()


@contextlib.contextmanager
def _open_window(tmp_path, items: list[QueueItem]):
    app = ensure_app()
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    with (
        isolated_data_dir(data_dir),
        product_window_boundaries() as MainWindow,
    ):
        window = MainWindow(Settings(queue=[item.to_dict() for item in items]))
        app.processEvents()
        try:
            yield window
        finally:
            window.worker = None
            window.close()
            finish_window_persistence(window, app)
            window.deleteLater()
            app.processEvents()


def _selected_rows(panel) -> list[int]:
    return sorted(panel.list.row(entry) for entry in panel.list.selectedItems())


def test_track_status_change_updates_only_affected_row_and_summary_preserving_selection_and_scroll(
    tmp_path, app
):
    items = [QueueItem(path=str(tmp_path / f"track-{index:03d}.mp3")) for index in range(200)]
    with _open_window(tmp_path, items) as window:
        window.show()
        app.processEvents()
        panel = window.queue_panel

        panel.list.setCurrentRow(137)
        panel.list.item(120).setSelected(True)
        panel.list.item(150).setSelected(True)
        app.processEvents()
        scrollbar = panel.list.verticalScrollBar()
        assert scrollbar.maximum() > 0
        scrollbar.setValue(max(1, scrollbar.maximum() // 2))
        app.processEvents()
        before_scroll = scrollbar.value()
        before_current = panel.list.currentRow()
        before_selected = _selected_rows(panel)
        assert before_current == 137
        assert before_selected == [120, 137, 150]

        target = window.queue.items[137]
        target.mark_running()
        window._on_track_changed(target)
        app.processEvents()

        row_text = panel.list.item(137).text()
        assert row_text.startswith(TrackStatus.RUNNING.marker)
        assert target.display_name in row_text
        assert "转换中" in panel.list.item(137).toolTip()
        label = panel.count_label.text()
        assert "共 200 首" in label
        assert "待转换 199" in label
        assert "转换中 1" in label

        # 未受影响的邻行仍然保持原状。
        neighbor = panel.list.item(138).text()
        assert neighbor.startswith(TrackStatus.PENDING.marker)
        assert target.display_name not in neighbor

        # 用户的位置没有被带回队首或队尾。
        assert panel.list.currentRow() == before_current
        assert _selected_rows(panel) == before_selected
        assert scrollbar.value() == before_scroll


def test_incremental_rows_match_full_refresh_for_elapsed_failure_stage_reason_and_counts(
    tmp_path, app
):
    items = [QueueItem(path=str(tmp_path / f"track-{name}.mp3")) for name in "abcd"]
    with _open_window(tmp_path, items) as window:
        panel = window.queue_panel
        a, b, c, d = window.queue.items

        a.mark_running()
        window._on_track_changed(a)
        app.processEvents()
        assert panel.list.item(0).text() == f"{TrackStatus.RUNNING.marker}  {a.display_name}"

        a.mark_done(
            vocals_path=str(tmp_path / "a_vocals.wav"),
            midi_path=str(tmp_path / "a_vocals.mid"),
            csv_path=str(tmp_path / "a_vocals_notes.csv"),
            elapsed_s=75.4,
        )
        window._on_track_changed(a)
        app.processEvents()
        done_text = panel.list.item(0).text()
        assert done_text == f"{TrackStatus.DONE.marker}  {a.display_name}    · 用时 1:15"
        done_tip = panel.list.item(0).toolTip()
        assert "状态：完成" in done_tip
        assert "用时：1:15" in done_tip

        b.mark_running()
        window._on_track_changed(b)
        b.mark_failed("转写失败：第一行原因\n详细堆栈不应占用列表行")
        b.stage = "transcribe"
        window._on_track_changed(b)
        app.processEvents()
        failed_text = panel.list.item(1).text()
        assert failed_text.startswith(f"{TrackStatus.FAILED.marker}  {b.display_name}")
        assert "停在转写" in failed_text
        assert "转写失败：第一行原因" in failed_text
        assert "详细堆栈" not in failed_text
        failed_tip = panel.list.item(1).toolTip()
        assert "状态：失败" in failed_tip
        assert "停在：转写" in failed_tip
        assert "失败原因：转写失败：第一行原因\n详细堆栈不应占用列表行" in failed_tip

        c.mark_done(midi_path=str(tmp_path / "c_vocals.mid"), elapsed_s=0.0)
        window._on_track_changed(c)
        app.processEvents()
        assert panel.list.item(2).text() == f"{TrackStatus.DONE.marker}  {c.display_name}"
        assert "转换中" not in panel.count_label.text()
        assert panel.count_label.text() == "共 4 首 · 待转换 1 · 完成 2 · 失败 1"

        # 失败后重试回到待转换：失败阶段与原因不再显示。
        b.mark_pending()
        window._on_track_changed(b)
        app.processEvents()
        assert panel.list.item(1).text() == f"{TrackStatus.PENDING.marker}  {b.display_name}"
        assert "转写失败" not in panel.list.item(1).toolTip()
        assert panel.count_label.text() == "共 4 首 · 待转换 2 · 完成 2"

        # 增量结果必须与原有的完整刷新完全一致。
        incremental_rows = [
            (panel.list.item(row).text(), panel.list.item(row).toolTip())
            for row in range(panel.list.count())
        ]
        incremental_label = panel.count_label.text()
        panel.refresh()
        app.processEvents()
        full_rows = [
            (panel.list.item(row).text(), panel.list.item(row).toolTip())
            for row in range(panel.list.count())
        ]
        assert incremental_rows == full_rows
        assert incremental_label == panel.count_label.text()
