"""转写输出：弯音时间轴、量化重叠与速度参数。"""

from __future__ import annotations

import mido

from vocal2midi.core.transcription import (
    TranscriptionParams,
    _apply_post_processing,
    _write_midi,
)


def _absolute_events(path):
    now = 0
    events = []
    for message in mido.MidiFile(path).tracks[0]:
        now += message.time
        events.append((now, message))
    return events


def test_pitch_bend_keeps_frame_times_and_reset_comes_after_note_off(tmp_path):
    out = tmp_path / "bend.mid"
    _write_midi([(0.0, 1.0, 61.0, 0.8, [(0.0, 4096), (0.5, 0)])], out, "test")
    events = _absolute_events(out)

    note_on = next(tick for tick, msg in events if msg.type == "note_on")
    note_off = next(tick for tick, msg in events if msg.type == "note_off")
    wheels = [(tick, msg.pitch) for tick, msg in events if msg.type == "pitchwheel"]

    assert note_on == 0
    assert (0, 4096) in wheels
    assert any(0 < tick < note_off and value == 0 for tick, value in wheels)
    # 音高在音符结束前已经回到 0；note_off 同一 tick 的归零只是防御性复位，
    # 排序上排在 note_off 之后。
    in_note_zero_ticks = [tick for tick, value in wheels if value == 0 and 0 < tick < note_off]
    assert in_note_zero_ticks and max(in_note_zero_ticks) < note_off
    state = 0
    for tick, msg in events:
        if msg.type == "pitchwheel":
            state = msg.pitch
        elif msg.type == "note_on" and tick == note_on:
            assert state == 4096
        elif msg.type == "note_off" and tick == note_off:
            assert state == 0


def test_quantization_merges_colliding_same_pitch_notes(tmp_path):
    params = TranscriptionParams(tempo=120, quantize="1/16")
    events = _apply_post_processing(
        [
            (0.064, 0.080, 60.0, 0.5, []),
            (0.112, 0.128, 60.0, 0.5, []),
        ],
        params,
    )
    assert len(events) == 1
    assert events[0][:2] == (0.125, 0.25)

    out = tmp_path / "quantized.mid"
    _write_midi(events, out, "test", params)
    notes = [(tick, msg) for tick, msg in _absolute_events(out) if msg.type in ("note_on", "note_off")]
    assert sum(1 for _tick, msg in notes if msg.type == "note_on") == 1
    assert sum(1 for _tick, msg in notes if msg.type == "note_off") == 1


def test_tempo_is_clamped_and_shared_by_grid_and_midi(tmp_path):
    params = TranscriptionParams(tempo=0, quantize="1/16")
    assert params.tempo == 40

    events = _apply_post_processing([(0.5, 0.6, 60.0, 0.5, [])], params)
    # 40 BPM 的 1/16 网格是 0.375 秒，而不是旧实现里按 1 BPM 算出的 15 秒。
    assert events[0][:2] == (0.375, 0.75)

    out = tmp_path / "tempo.mid"
    _write_midi([], out, "test", params)
    tempo_msg = next(msg for msg in mido.MidiFile(out).tracks[0] if msg.type == "set_tempo")
    assert tempo_msg.tempo == mido.bpm2tempo(40)
