"""一次转换尝试的暂存区，以及正式产物的成组提交。

模型和编码器只往本次尝试自己的目录里写。只有全部写出成功、且取消没有生效，
才把这些文件替换成正式名字。已有正式产物先留副本；替换中途失败或被取消时，
按相反顺序把旧文件放回去，避免正式目录留下新旧混杂的一套结果。
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from .cancellation import Cancelled
from .names import STAGING_DIRNAME

log = logging.getLogger("vocal2midi.outputs")


class RollbackError(RuntimeError):
    """替换失败后连旧产物也未能完整放回。备份保留在尝试目录里。"""


class AttemptWorkspace:
    """一首曲目一次尝试的暂存目录；正式文件名只在提交时出现在批次目录。"""

    def __init__(self, batch_dir: str | Path) -> None:
        self.batch_dir = Path(batch_dir)
        root = self.batch_dir / STAGING_DIRNAME
        root.mkdir(parents=True, exist_ok=True)
        self.path = Path(tempfile.mkdtemp(prefix="attempt-", dir=str(root)))
        self._preserve = False

    def preserve(self) -> None:
        """回滚也失败时，不要清掉唯一还留着旧文件字节的备份目录。"""
        self._preserve = True

    def cleanup(self) -> None:
        """尽力清掉暂存；清理失败不能改变已经决定的正式产物与曲目状态。"""
        if self._preserve:
            return
        try:
            shutil.rmtree(self.path)
        except Exception as exc:  # noqa: BLE001 - 清理是收尾，不是转换结果
            log.warning("清理暂存目录失败：%s（%s）", self.path, exc)
            return
        try:
            self.path.parent.rmdir()
        except OSError:
            pass

    def __enter__(self) -> "AttemptWorkspace":
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        self.cleanup()


@dataclass
class _Entry:
    source: Path
    target: Path
    backup: Path | None = None


def _same_volume(source: Path, target: Path) -> bool:
    try:
        return os.stat(source).st_dev == os.stat(target.parent).st_dev
    except OSError:
        return False


def _remove_new_target(entry: _Entry, errors: list[str]) -> None:
    """把没有旧版本的目标撤下；先尝试挪回暂存，保留给重试/诊断。"""
    try:
        os.replace(entry.target, entry.source)
        return
    except OSError:
        pass
    try:
        shutil.copyfile(entry.target, entry.source)
        entry.target.unlink()
    except OSError as exc:
        errors.append(f"{entry.target.name}: {exc}")


def _restore_backup(entry: _Entry, errors: list[str]) -> None:
    assert entry.backup is not None
    try:
        os.replace(entry.backup, entry.target)
        return
    except OSError:
        pass
    try:
        if entry.backup.exists():
            shutil.copyfile(entry.backup, entry.target)
    except OSError as exc:
        errors.append(f"{entry.target.name}: {exc}")


def _rollback(installed: list[_Entry]) -> list[str]:
    errors: list[str] = []
    for entry in reversed(installed):
        if entry.backup is None:
            _remove_new_target(entry, errors)
        else:
            _restore_backup(entry, errors)
    return errors


def commit_outputs(
    replacements: Sequence[tuple[str | Path, str | Path]],
    workspace: AttemptWorkspace,
    *,
    cancel_event: threading.Event | None = None,
    on_commit: Callable[[], None] | None = None,
) -> None:
    """把暂存文件成组替换为正式产物。

    在碰正式目录之前先校验同卷、源文件完整并备份全部旧文件。任何一次替换失败
    或观察到取消，都回滚已经替换的部分，再向外抛错。
    """
    entries: list[_Entry] = []
    for source, target in replacements:
        source, target = Path(source), Path(target)
        if not source.is_file() or source.stat().st_size <= 0:
            raise OSError(f"暂存产物未完整写出：{source.name}")
        if not _same_volume(source, target):
            raise OSError(f"暂存产物与正式目标不在同一卷：{target}")
        if target.exists() and not target.is_file():
            raise IsADirectoryError(f"正式产物路径不是文件：{target}")
        entries.append(_Entry(source=source, target=target))

    if cancel_event is not None and cancel_event.is_set():
        raise Cancelled("已取消")

    backup_dir = workspace.path / "old"
    for index, entry in enumerate(entries):
        if entry.target.exists():
            backup_dir.mkdir(parents=True, exist_ok=True)
            backup = backup_dir / f"{index}-{entry.target.name}"
            try:
                # 同卷硬链接零拷贝留住旧版本；随后 os.replace 只换目录项，不改旧字节。
                os.link(entry.target, backup)
            except OSError:
                # exFAT 等不支持硬链接的文件系统仍可回滚，只是付一次复制。
                shutil.copyfile(entry.target, backup)
            entry.backup = backup

    if cancel_event is not None and cancel_event.is_set():
        raise Cancelled("已取消")

    installed: list[_Entry] = []
    try:
        for entry in entries:
            if cancel_event is not None and cancel_event.is_set():
                raise Cancelled("已取消")
            os.replace(entry.source, entry.target)
            installed.append(entry)
            if cancel_event is not None and cancel_event.is_set():
                raise Cancelled("已取消")
        if cancel_event is not None and cancel_event.is_set():
            raise Cancelled("已取消")
        if on_commit is not None:
            on_commit()
    except BaseException as exc:
        errors = _rollback(installed)
        if errors:
            workspace.preserve()
            detail = "；".join(errors)
            raise RollbackError(f"提交正式产物失败且回滚不完整：{detail}") from exc
        raise
