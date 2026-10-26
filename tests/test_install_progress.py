"""安装进度落盘：节流 + 互斥（分片线程会从多个方向同时报进度）。"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from vocal2midi.core.installer import Progress


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_terminal_state_is_written_immediately(tmp_path: Path) -> None:
    target = tmp_path / "progress.json"
    progress = Progress(progress_file=target)
    progress.finish("装完了")
    payload = _read(target)
    assert payload["state"] == "done"
    assert payload["message"] == "装完了"
    assert payload["percent"] == 100


def test_running_updates_are_throttled(tmp_path: Path) -> None:
    target = tmp_path / "progress.json"
    progress = Progress(progress_file=target)
    progress.update(0.1, "第一条")
    progress.update(0.2, "第二条")
    # 第二帧落在 100ms 窗口内，不该落盘。
    assert _read(target)["message"] == "第一条"


def test_failure_state_is_not_throttled(tmp_path: Path) -> None:
    target = tmp_path / "progress.json"
    progress = Progress(progress_file=target)
    progress.update(0.5, "跑着")
    progress.finish("炸了", ok=False)
    payload = _read(target)
    assert payload["state"] == "failed"
    assert payload["percent"] == 0


def test_concurrent_writers_never_produce_broken_json(tmp_path: Path) -> None:
    target = tmp_path / "progress.json"
    progress = Progress(progress_file=target, _last_write=-1e9)
    errors: list[Exception] = []

    def work(index: int) -> None:
        try:
            for step in range(30):
                progress.update((index * 30 + step) / 240, "x" * 200)
        except Exception as exc:  # noqa: BLE001 - 线程里出错要带出来
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    payload = _read(target)  # 能解析就说明没有半截 JSON
    assert payload["state"] == "running"


def test_no_file_configured_is_a_noop(tmp_path: Path) -> None:
    progress = Progress()
    progress.update(0.5, "没有文件")
    progress.finish("ok")
    assert list(tmp_path.iterdir()) == []
