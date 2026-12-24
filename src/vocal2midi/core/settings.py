"""用户设置持久化（%APPDATA%\\vocal2midi\\settings.json）。

`Settings` 负责字段与容错读取；界面通过不可变 `SettingsSnapshot` 和
`SettingsWriter` 在后台串行、合并地原子保存，不占用界面线程。字段新增时自动
补默认值，旧配置文件不会因为缺字段而报错。
"""

from __future__ import annotations

import copy
import json
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from concurrent.futures import Future
from dataclasses import dataclass, field, fields
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .. import paths

log = logging.getLogger("vocal2midi.settings")

THEMES = ("system", "light", "dark")

# 与 `core.queue.QUEUE_SNAPSHOT_FIELDS` 一致。这里保留一份轻量常量，避免
# 仅导入设置模块时把队列/流水线依赖一起拉进来。
_QUEUE_SNAPSHOT_FIELDS = (
    "path",
    "status",
    "stem",
    "batch_dir",
    "vocals_path",
    "midi_path",
    "csv_path",
    "error",
    "stage",
    "elapsed_s",
)


@dataclass
class Settings:
    # 主题
    theme: str = "system"  # system / light / dark

    # 人声分离
    model: str = "htdemucs_ft"
    device: str = "auto"
    vocals_only: bool = False
    overwrite: bool = False

    # 输出
    output_dir: str = ""
    write_csv: bool = True

    # 转写参数（键名与 core.params 一致）
    params: dict[str, Any] = field(default_factory=dict)

    # 最近使用的文件
    recent_files: list[str] = field(default_factory=list)

    # 队列：跨批次存续的曲目列表（不复用 recent_files 的 8 条上限）
    queue: list[dict[str, Any]] = field(default_factory=list)

    # 窗口状态
    window_width: int = 980
    window_height: int = 760

    # 自定义参数输入框内容（保留上次文本，方便复用）
    custom_params: str = ""

    def __post_init__(self) -> None:
        if self.theme not in THEMES:
            self.theme = "system"
        if not isinstance(self.model, str):
            self.model = "htdemucs_ft"
        if not isinstance(self.device, str):
            self.device = "auto"
        for name, default in (("vocals_only", False), ("overwrite", False), ("write_csv", True)):
            if not isinstance(getattr(self, name), bool):
                setattr(self, name, default)
        if not isinstance(self.output_dir, str):
            self.output_dir = ""
        if not isinstance(self.custom_params, str):
            self.custom_params = ""
        if not isinstance(self.recent_files, list):
            self.recent_files = []
        self.recent_files = [p for p in self.recent_files if isinstance(p, str)][:8]
        if not isinstance(self.queue, list):
            self.queue = []
        if not isinstance(self.params, dict):
            self.params = {}
        if isinstance(self.window_width, bool) or not isinstance(self.window_width, (int, float)):
            self.window_width = 980
        if isinstance(self.window_height, bool) or not isinstance(self.window_height, (int, float)):
            self.window_height = 760
        self.window_width = max(880, int(self.window_width))
        self.window_height = max(640, int(self.window_height))

    # ---- 读写 -----------------------------------------------------------
    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        path = path or paths.settings_file()
        if not path.exists():
            return cls()
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as exc:
            log.warning("设置文件读取失败，使用默认值：%s", exc)
            return cls()
        if not isinstance(payload, dict):
            log.warning("设置文件顶层不是对象，使用默认值")
            return cls()
        known = {f.name for f in fields(cls)}
        data = {k: v for k, v in payload.items() if k in known}
        if isinstance(data.get("params"), dict):
            data["params"] = {str(k): v for k, v in data["params"].items()}
        else:
            data.pop("params", None)
        try:
            return cls(**data)
        except (TypeError, ValueError) as exc:
            log.warning("设置文件字段异常，使用默认值：%s", exc)
            return cls()

    def save(self, path: Path | None = None) -> None:
        path = path or paths.settings_file()
        try:
            write_settings_atomic(path, self.snapshot().to_json())
        except (OSError, TypeError, ValueError) as exc:
            log.warning("设置保存失败：%s", exc)

    def snapshot(self) -> "SettingsSnapshot":
        """在调用线程取得不可变深拷贝；后台线程只读这份快照。"""
        return SettingsSnapshot.capture(self)

    # ---- 便捷方法 -------------------------------------------------------
    def resolved_output_dir(self) -> Path:
        if self.output_dir:
            return Path(self.output_dir).expanduser().resolve()
        return paths.default_output_dir().resolve()

    def remember_file(self, file_path: str | Path) -> None:
        text = str(file_path)
        self.recent_files = [text] + [p for p in self.recent_files if p != text]
        self.recent_files = self.recent_files[:8]

    @property
    def is_dark(self) -> bool:
        return self.theme == "dark"


# ---- 不可变快照与异步原子写入 -----------------------------------------


def _freeze(value: Any) -> Any:
    """把 JSON 风格的容器冻结成后台线程不可能改动的结构。"""
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, (str, int, float, bool, type(None))):
        return value
    # 设置字段里正常只有 JSON 值；非常规对象仍复制一份，避免与界面共享可变对象。
    return copy.deepcopy(value)


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw(item) for item in value]
    return value


@dataclass(frozen=True)
class SettingsSnapshot:
    """某一时刻设置的只读值快照。

    队列条目与参数也被深冻结；创建后调用线程（界面线程）继续改 `Settings` 或
    `QueueItem` 都不会影响后台正在序列化的这份值。
    """

    theme: str = "system"
    model: str = "htdemucs_ft"
    device: str = "auto"
    vocals_only: bool = False
    overwrite: bool = False
    output_dir: str = ""
    write_csv: bool = True
    params: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    recent_files: tuple[str, ...] = ()
    # 通用 `Settings.snapshot()` 存深冻结映射；界面热路径可由
    # `Queue.to_dicts_and_rows()` 直接传入更轻的不可变字符串元组。
    queue: tuple[Any, ...] = ()
    window_width: int = 980
    window_height: int = 760
    custom_params: str = ""

    @classmethod
    def capture(
        cls, settings: Settings, *, queue_rows: tuple[tuple[str, ...], ...] | None = None
    ) -> "SettingsSnapshot":
        queue = (
            tuple(queue_rows)
            if queue_rows is not None
            else tuple(_freeze(entry) for entry in settings.queue)
        )
        return cls(
            theme=settings.theme,
            model=settings.model,
            device=settings.device,
            vocals_only=settings.vocals_only,
            overwrite=settings.overwrite,
            output_dir=settings.output_dir,
            write_csv=settings.write_csv,
            params=_freeze(settings.params),
            recent_files=tuple(str(path) for path in settings.recent_files),
            queue=queue,
            window_width=settings.window_width,
            window_height=settings.window_height,
            custom_params=settings.custom_params,
        )

    def to_mapping(self) -> dict[str, Any]:
        """转回可 JSON 序列化的普通字典；只在后台保存线程调用。"""
        payload: dict[str, Any] = {}
        for item in fields(self):
            value = getattr(self, item.name)
            if item.name == "queue":
                rows: list[Any] = []
                for entry in value:
                    if isinstance(entry, Mapping):
                        rows.append(_thaw(entry))
                    elif isinstance(entry, tuple):
                        rows.append(dict(zip(_QUEUE_SNAPSHOT_FIELDS, entry)))
                    else:
                        rows.append(_thaw(entry))
                payload[item.name] = rows
            else:
                payload[item.name] = _thaw(value)
        return payload

    def to_json(self) -> str:
        # 后台线程里紧凑编码比 indent=2 少大量空白拼接，也更短地占用 GIL。
        return json.dumps(self.to_mapping(), ensure_ascii=False, separators=(",", ":"))


def write_settings_atomic(path: Path, text: str) -> None:
    """同目录临时文件写完后原子替换；失败时旧设置文件保持不变。"""
    path = Path(path)
    paths.ensure_dir(path.parent)
    tmp = path.with_name(
        f".{path.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex}.tmp"
    )
    try:
        with tmp.open("w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
        # Windows 上另一个线程/进程恰好打开旧 settings.json 读取时，替换可能
        # 短暂报共享占用（WinError 5/32/33）。后台线程短暂重试即可跨过轮询读取，
        # 期间界面不等待，旧文件仍是完整可读的上一份有效设置。
        deadline = time.monotonic() + 0.5
        while True:
            try:
                os.replace(tmp, path)
                break
            except PermissionError as exc:
                transient = getattr(exc, "winerror", None) in (5, 32, 33)
                if not transient or time.monotonic() >= deadline:
                    raise
                time.sleep(0.005)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


class SettingsWriter:
    """串行、合并的异步设置写入器。

    调用线程只提交 `SettingsSnapshot` 与目标路径；序列化和原子写盘都在一条后台
    工作线程里完成。写入进行中到达的多份快照只保留最后一份，因此旧快照不会
    晚到覆盖新快照。`flush()` 返回的 Future 在写入器追平并静默时完成；若当前
    已空闲，它立即完成并报告最近一次写入结果（从未写过视为成功）。
    """

    def __init__(
        self,
        path: Path | None = None,
        *,
        write: Callable[[Path, str], None] | None = None,
        idle_timeout_s: float = 0.25,
    ) -> None:
        self._path = Path(path) if path is not None else None
        self._write = write or write_settings_atomic
        self._idle_timeout_s = float(idle_timeout_s)
        self._cond = threading.Condition(threading.Lock())
        self._next_seq = 1
        self._pending: tuple[int, SettingsSnapshot, Path] | None = None
        self._active: int | None = None
        self._waiters: list[Future] = []
        self._thread: threading.Thread | None = None
        self._stopping = False
        self._last_outcome = True

    def _start_locked(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="settings-save", daemon=False)
            self._thread.start()

    def submit(self, snapshot: SettingsSnapshot, path: Path | None = None) -> Future:
        """非阻塞提交快照，返回在最新版本落盘尝试结束时完成的 Future。"""
        if not isinstance(snapshot, SettingsSnapshot):
            raise TypeError("SettingsWriter.submit 需要不可变的 SettingsSnapshot")
        target = Path(path) if path is not None else (self._path or paths.settings_file())
        with self._cond:
            seq = self._next_seq
            self._next_seq += 1
            self._pending = (seq, snapshot, target)
            ticket: Future = Future()
            self._waiters.append(ticket)
            self._stopping = False
            self._start_locked()
            self._cond.notify()
        return ticket

    def save(self, settings: Settings | SettingsSnapshot, path: Path | None = None) -> Future:
        snapshot = settings if isinstance(settings, SettingsSnapshot) else settings.snapshot()
        return self.submit(snapshot, path)

    def flush(self) -> Future:
        """返回追平当前最新版本的 Future，不阻塞调用线程。"""
        with self._cond:
            if self._pending is None and self._active is None:
                outcome = self._last_outcome
                immediate = True
                ticket = None
            else:
                ticket = Future()
                self._waiters.append(ticket)
                immediate = False
                outcome = False
        if immediate:
            done: Future = Future()
            done.set_result(outcome)
            return done
        assert ticket is not None
        return ticket

    def request_stop(self) -> None:
        """让工作线程处理完已提交的最新快照后自行退出；不阻塞。"""
        with self._cond:
            self._stopping = True
            self._cond.notify_all()

    def shutdown(self, timeout: float | None = None) -> bool:
        """写完已提交的最新快照后等待线程退出（供测试与最终收尾调用，不在 UI 线程等待）。"""
        with self._cond:
            self._stopping = True
            self._cond.notify_all()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
            return not thread.is_alive()
        return thread is None or not thread.is_alive()

    def _run(self) -> None:
        while True:
            with self._cond:
                while self._pending is None and not self._stopping:
                    notified = self._cond.wait(self._idle_timeout_s)
                    if not notified and self._pending is None:
                        self._thread = None
                        return
                if self._pending is None:
                    self._thread = None
                    return
                job = self._pending
                self._pending = None
                self._active = job[0]

            _, snapshot, target = job
            ok = False
            try:
                self._write(target, snapshot.to_json())
                ok = True
            except Exception as exc:  # noqa: BLE001 - 后台写失败只记录，不能变成界面未处理异常
                log.warning("设置保存失败：%s", exc)

            waiters: list[Future] = []
            with self._cond:
                self._active = None
                if self._pending is None:
                    self._last_outcome = ok
                    waiters = self._waiters
                    self._waiters = []
            # 在锁外完成 Future：回调里可以安全地再次 submit/flush，不会死锁。
            for waiter in waiters:
                if not waiter.done():
                    waiter.set_result(ok)
