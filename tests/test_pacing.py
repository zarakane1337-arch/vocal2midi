"""心跳：已用时间、阶段推断、以及「疑似卡住」的自适应判定。

`Pacer` 不读时钟——时间戳由调用方传进来，所以这些用例全部是确定的数字，
不依赖 `time.sleep`，也不会因为机器快慢而抖动。
"""

from __future__ import annotations

import pytest

from vocal2midi.core.pacing import (
    STALL_FLOOR_S,
    STAGE_LABELS,
    Heartbeat,
    Pacer,
    format_duration,
    status_text,
    stage_for,
)
from vocal2midi.core.pipeline import STAGE_WEIGHTS


# ---- 时间格式 ----------------------------------------------------------


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0, "0:00"),
        (0.9, "0:00"),
        (9, "0:09"),
        (72, "1:12"),
        (600, "10:00"),
        (3661, "1:01:01"),
        (-5, "0:00"),
    ],
)
def test_format_duration(seconds, expected):
    assert format_duration(seconds) == expected


# ---- 阶段推断 ----------------------------------------------------------


def test_stage_boundaries_come_from_stage_weights():
    separate_end = STAGE_WEIGHTS["separate"]
    transcribe_end = separate_end + STAGE_WEIGHTS["transcribe"]

    assert stage_for(0.0) == "separate"
    assert stage_for(separate_end - 0.01) == "separate"
    assert stage_for(separate_end) == "transcribe"
    assert stage_for(transcribe_end - 0.01) == "transcribe"
    assert stage_for(transcribe_end) == "write"
    assert stage_for(1.0) == "write"


def test_stage_labels_cover_every_stage():
    for stage in STAGE_WEIGHTS:
        assert stage in STAGE_LABELS
    for fraction in (0.0, 0.7, 1.0):
        assert stage_for(fraction) in STAGE_LABELS


# ---- 已用时间 ----------------------------------------------------------


def test_heartbeat_starts_at_zero():
    pacer = Pacer()
    pacer.begin_track(100.0)
    beat = pacer.heartbeat(100.0)

    assert isinstance(beat, Heartbeat)
    assert beat.elapsed == pytest.approx(0.0)
    assert beat.quiet_for == pytest.approx(0.0)
    assert beat.stalled is False
    assert beat.stage == "separate"
    assert beat.stage_label == "分离"


def test_elapsed_keeps_running_while_nothing_happens():
    pacer = Pacer()
    pacer.begin_track(100.0)

    assert pacer.heartbeat(101.0).elapsed == pytest.approx(1.0)
    assert pacer.heartbeat(160.0).elapsed == pytest.approx(60.0)
    assert pacer.heartbeat(160.0).elapsed_text() == "1:00"


def test_elapsed_never_goes_negative_on_a_backwards_clock():
    pacer = Pacer()
    pacer.begin_track(100.0)
    assert pacer.heartbeat(90.0).elapsed == pytest.approx(0.0)


# ---- 卡住判定 ----------------------------------------------------------


def test_not_stalled_before_the_floor():
    pacer = Pacer()
    pacer.begin_track(0.0)

    assert pacer.heartbeat(STALL_FLOOR_S - 0.5).stalled is False
    assert pacer.heartbeat(STALL_FLOOR_S).stalled is True


def test_progress_clears_the_stall():
    pacer = Pacer()
    pacer.begin_track(0.0)

    assert pacer.heartbeat(20.0).stalled is True
    pacer.observe(21.0, 0.30)
    beat = pacer.heartbeat(21.0)

    assert beat.stalled is False
    assert beat.quiet_for == pytest.approx(0.0)


def test_slow_machine_gets_a_larger_threshold():
    """分离一段可能要好几十秒：阈值要跟着实际心跳间隔走，不能误报。"""
    pacer = Pacer()
    pacer.begin_track(0.0)
    for step in range(1, 5):
        pacer.observe(step * 5.0, step * 0.1)

    assert pacer.threshold() == pytest.approx(15.0)
    # 最后一次心跳在 t=20，安静时间从这里算起
    assert pacer.heartbeat(34.0).stalled is False
    assert pacer.heartbeat(35.0).stalled is True


def test_threshold_never_drops_below_the_floor():
    pacer = Pacer()
    pacer.begin_track(0.0)
    for step in range(1, 6):
        pacer.observe(step * 0.01, step * 0.1)

    assert pacer.threshold() == pytest.approx(STALL_FLOOR_S)


def test_one_interval_is_not_enough_for_adaptation():
    pacer = Pacer()
    pacer.begin_track(0.0)
    pacer.observe(30.0, 0.5)

    assert pacer.threshold() == pytest.approx(STALL_FLOOR_S)


def test_stage_switch_drops_the_old_stage_cadence():
    pacer = Pacer()
    pacer.begin_track(0.0)
    for step in range(1, 6):
        pacer.observe(step * 10.0, step * 0.05)  # 分离阶段间隔 10s，阈值 30s
    assert pacer.threshold() == pytest.approx(30.0)

    pacer.observe(51.0, STAGE_WEIGHTS["separate"] + 0.01)  # 进入转写
    assert pacer.heartbeat(51.0).stage == "transcribe"
    assert pacer.threshold() == pytest.approx(STALL_FLOOR_S)


def test_threshold_uses_eight_most_recent_intervals():
    """窗口装的是间隔本身：8 个间隔都要参与中位数。"""
    pacer = Pacer()
    pacer.begin_track(0.0)
    now = 0.0
    for gap in (9.0, 1.0, 1.0, 1.0, 1.0, 9.0, 9.0, 9.0):
        now += gap
        pacer.observe(now, pacer._last_fraction + 0.01)
    # 8 个间隔排序后中位数为 5，阈值 = max(10, 3 * 5) = 15。
    assert pacer.threshold() == pytest.approx(15.0)


def test_a_backwards_fraction_is_not_progress():
    """阶段切换时批次报出的比例可能短暂回退，那不叫「还活着」。"""
    pacer = Pacer()
    pacer.begin_track(0.0)
    pacer.observe(1.0, 0.40)

    pacer.observe(11.0, 0.20)
    assert pacer.heartbeat(11.0).quiet_for == pytest.approx(10.0)


def test_stage_switches_with_the_fraction():
    pacer = Pacer()
    pacer.begin_track(0.0)
    separate_end = STAGE_WEIGHTS["separate"]

    pacer.observe(1.0, separate_end)
    assert pacer.heartbeat(1.0).stage == "transcribe"

    pacer.observe(2.0, 0.95)
    assert pacer.heartbeat(2.0).stage == "write"


def test_explicit_stage_wins_over_the_fraction():
    pacer = Pacer()
    pacer.begin_track(0.0)
    pacer.observe(1.0, 0.10, stage="write")

    assert pacer.heartbeat(1.0).stage == "write"


# ---- 生命周期 ----------------------------------------------------------


def test_new_track_resets_the_clock():
    pacer = Pacer()
    pacer.begin_track(0.0)
    assert pacer.heartbeat(30.0).stalled is True

    pacer.begin_track(30.0)
    beat = pacer.heartbeat(30.0)

    assert beat.elapsed == pytest.approx(0.0)
    assert beat.stalled is False


def test_reset_returns_to_a_blank_state():
    pacer = Pacer()
    pacer.begin_track(0.0)
    pacer.observe(5.0, 0.5)
    pacer.reset()

    beat = pacer.heartbeat(99.0)
    assert beat.elapsed == pytest.approx(0.0)
    assert beat.quiet_for == pytest.approx(0.0)
    assert beat.stalled is False


def test_observing_without_beginning_starts_the_track():
    pacer = Pacer()
    pacer.observe(50.0, 0.25)

    beat = pacer.heartbeat(52.0)
    assert beat.elapsed == pytest.approx(2.0)
    assert beat.stage == "separate"


def test_fraction_is_clamped():
    pacer = Pacer()
    pacer.begin_track(0.0)
    pacer.observe(1.0, 5.0)
    assert pacer.heartbeat(1.0).stage == "write"

    pacer.begin_track(2.0)
    pacer.observe(3.0, -1.0)
    assert pacer.heartbeat(3.0).stage == "separate"


# ---- 状态行 ------------------------------------------------------------


def _beat(elapsed=0.0, *, stage="separate", stalled=False) -> Heartbeat:
    return Heartbeat(elapsed=elapsed, quiet_for=0.0, threshold=10.0, stage=stage, stalled=stalled)


def test_status_text_shows_where_why_how_long():
    text = status_text(index=2, total=8, name="a.mp3", heartbeat=_beat(65.0, stage="transcribe"))
    assert text == "第 3/8 首 · 转写中 · a.mp3 · 已用 1:05"
    # 百分比印在进度条里，状态行不再重复一遍
    assert "%" not in text


def test_status_text_switches_to_alive_when_stalled():
    text = status_text(index=2, total=8, name="a.mp3", heartbeat=_beat(151.0, stalled=True))
    # 卡住时不假装百分比还在动，也不写「已用」——那是给正常进度的
    assert text == "第 3/8 首 · 仍在分离 · a.mp3 · 已 2:31"
    assert "%" not in text
