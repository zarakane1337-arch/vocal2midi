"""心跳：等待期间回答「跑了多久」和「它还活着吗」。

3.1.0 的决定是**不给剩余时间估算**（见 `docs/adr/0003-honest-heartbeat-no-eta.md`）：
单首曲目的耗时由分离阶段主导（`pipeline.STAGE_WEIGHTS` 里占 62%），而分离
时长取决于音频长度、设备与模型，在第一首跑完之前没有任何可信的分母。给出
一个会跳的假精度，比不给更伤口碑。

所以这里只回答两个用户真正会问的问题：这首先在跑了多久、它是不是卡住了。
**这里不读时钟**：时间戳由调用方传入，测试才能复现。
"""

from __future__ import annotations

import statistics
from collections import deque
from dataclasses import dataclass
from typing import Deque

# 「疑似卡住」的判定：超过这么久没有任何进度变化，状态文字就从「进度」
# 切成「它还活着」。慢机器上分离一段音频可能要好几十秒，所以阈值不能写死，
# 用最近几次心跳的间隔中位数自适应；样本不足时退回下限。
STALL_FLOOR_S = 10.0
STALL_INTERVAL_FACTOR = 3.0

# 参与自适应计算的最近心跳数。太多会让阈值反应迟钝，太少会被一次抖动带偏。
_INTERVAL_WINDOW = 8

STAGE_LABELS = {
    "separate": "分离",
    "transcribe": "转写",
    "write": "写盘",
}


def stage_for(fraction: float) -> str:
    """按单首曲目内部的进度比例反推阶段。边界只在 `pipeline.STAGE_WEIGHTS` 定义一次。"""
    from .pipeline import STAGE_WEIGHTS

    separate_end = STAGE_WEIGHTS["separate"]
    transcribe_end = separate_end + STAGE_WEIGHTS["transcribe"]
    fraction = max(0.0, min(1.0, float(fraction)))
    if fraction >= transcribe_end:
        return "write"
    if fraction >= separate_end:
        return "transcribe"
    return "separate"


def status_text(
    *,
    index: int,
    total: int,
    name: str,
    heartbeat: Heartbeat,
) -> str:
    """界面状态行的唯一来源：除了百分比，等待中要看的三件事都在这一行里。

    正常时「第 3/8 首 · 分离中 · 歌名 · 已用 1:12」；超过阈值没有新的进度就
    换成「第 3/8 首 · 仍在分离 · 歌名 · 已 2:31」，不假装百分比还在动。

    百分比不在这里出现：它印在进度条里（`ui.widgets.ProgressBar`），紧挨着
    这一行，同一屏上重复两遍数字只会让人多看两眼。
    """
    head = f"第 {index + 1}/{total} 首"
    if heartbeat.stalled:
        return f"{head} · 仍在{heartbeat.stage_label} · {name} · 已 {heartbeat.elapsed_text()}"
    return f"{head} · {heartbeat.stage_label}中 · {name} · 已用 {heartbeat.elapsed_text()}"


def format_duration(seconds: float) -> str:
    """把秒数写成 `1:12` / `1:02:03`，给人看的，不补零到小时。"""
    total = int(max(0.0, float(seconds)))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


@dataclass(frozen=True)
class Heartbeat:
    """某一刻的心跳快照。UI 只读它，不自己算时间。"""

    elapsed: float
    """当前这首曲目已用秒数。"""

    quiet_for: float
    """距上次真实进度变化过了多少秒。"""

    threshold: float
    """这一刻生效的「疑似卡住」阈值。"""

    stage: str
    """`separate` / `transcribe` / `write`。"""

    stalled: bool
    """是否已经超过阈值——真的没有一条进度信号进来。"""

    @property
    def stage_label(self) -> str:
        return STAGE_LABELS.get(self.stage, self.stage)

    def elapsed_text(self) -> str:
        return format_duration(self.elapsed)


class Pacer:
    """跟着一个批次的进度信号走，随时回答「跑了多久、还活着吗」。

    用法：每首曲目开始时 `begin_track(now)`；每收到一条进度信号
    `observe(now, fraction)`；界面每秒刷一次 `heartbeat(now)` 画出来。
    """

    def __init__(self, *, floor_s: float = STALL_FLOOR_S, factor: float = STALL_INTERVAL_FACTOR) -> None:
        self._floor = float(floor_s)
        self._factor = float(factor)
        self._started_at: float | None = None
        self._last_change: float | None = None
        self._last_fraction = 0.0
        self._stage = "separate"
        self._changes: Deque[float] = deque(maxlen=_INTERVAL_WINDOW)

    # ---- 输入 ---------------------------------------------------------
    def begin_track(self, now: float, *, stage: str = "separate") -> None:
        """新的一首开始：已用时间归零，卡住判定重新积累样本。"""
        self._started_at = float(now)
        self._last_change = float(now)
        self._last_fraction = 0.0
        self._stage = stage
        self._changes.clear()

    def observe(self, now: float, fraction: float, *, stage: str | None = None) -> None:
        """收到一条进度信号。只有「真的往前走了」才算心跳。"""
        if self._started_at is None:
            self.begin_track(now)
        now = float(now)
        fraction = max(0.0, min(1.0, float(fraction)))
        new_stage = stage or stage_for(fraction)
        if new_stage != self._stage:
            # 换阶段后旧阶段的节奏不能代表新阶段；回到下限，保留已经安静的时长。
            self._stage = new_stage
            self._changes.clear()
        # 阶段切换时批次报出的比例可能短暂回退；回退不该把「安静了多久」清零。
        if fraction > self._last_fraction + 1e-9:
            if self._last_change is not None and now > self._last_change:
                self._changes.append(now - self._last_change)
            self._last_fraction = fraction
            self._last_change = now

    # ---- 输出 ---------------------------------------------------------
    def threshold(self) -> float:
        """自适应的卡住阈值：最近心跳间隔中位数的 3 倍，不低于下限。"""
        gaps = [gap for gap in self._changes if gap > 0]
        if len(gaps) < 2:
            return self._floor
        return max(self._floor, self._factor * statistics.median(gaps))

    def heartbeat(self, now: float) -> Heartbeat:
        if self._started_at is None:
            return Heartbeat(elapsed=0.0, quiet_for=0.0, threshold=self._floor, stage=self._stage, stalled=False)
        threshold = self.threshold()
        quiet = max(0.0, float(now) - (self._last_change if self._last_change is not None else self._started_at))
        return Heartbeat(
            elapsed=max(0.0, float(now) - self._started_at),
            quiet_for=quiet,
            threshold=threshold,
            stage=self._stage,
            stalled=quiet >= threshold,
        )

    def reset(self) -> None:
        """整批结束或取消：回到什么都没发生的状态。"""
        self._started_at = None
        self._last_change = None
        self._last_fraction = 0.0
        self._stage = "separate"
        self._changes.clear()
