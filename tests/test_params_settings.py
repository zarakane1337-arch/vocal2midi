"""文本参数与设置文件的容错。"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import FrozenInstanceError

import pytest

from vocal2midi.core import settings as settings_mod
from vocal2midi.core.params import normalize, parse_custom_params
from vocal2midi.core.settings import Settings, SettingsWriter


def test_colon_example_with_space_is_parsed():
    result = parse_custom_params("tempo: 96")
    assert result.ok is True
    assert result.values == {"tempo": 96}
    assert result.errors == []


def test_numeric_params_reject_non_finite_and_clamp_range():
    assert normalize({"tempo": 0})["tempo"] == 40
    assert normalize({"frame_threshold": float("nan")})["frame_threshold"] == 0.3
    assert normalize({"frame_threshold": float("inf")})["frame_threshold"] == 0.3

    result = parse_custom_params("tempo=1e309 frame_threshold=nan")
    assert result.ok is False
    assert len(result.errors) == 2
    assert "tempo=999" not in result.values


def test_settings_load_rejects_wrong_json_top_level(tmp_path):
    for index, text in enumerate(("[]", "null", "42", '"text"')):
        path = tmp_path / f"bad-{index}.json"
        path.write_text(text, encoding="utf-8")
        settings = Settings.load(path)
        assert settings.queue == []


def test_settings_load_normalises_bad_field_types(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(
        '{"window_width": [], "recent_files": 5, "params": "bad", "queue": "bad"}',
        encoding="utf-8",
    )
    settings = Settings.load(path)
    assert settings.window_width == 980
    assert settings.recent_files == []
    assert settings.params == {}
    assert settings.queue == []


def test_relative_output_dir_is_resolved_to_absolute(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    settings = Settings(output_dir="relative-out")
    resolved = settings.resolved_output_dir()
    assert resolved.is_absolute()
    assert resolved == tmp_path / "relative-out"


def test_settings_snapshot_is_deeply_immutable_and_isolated_from_ui_mutation():
    settings = Settings(
        theme="light",
        params={"choice": "a", "nested": {"items": [1, 2]}},
        recent_files=["one.mp3"],
        queue=[{"path": "one.mp3", "status": "done", "midi_path": "one.mid"}],
        custom_params="tempo=96",
    )
    snapshot = settings.snapshot()

    settings.theme = "dark"
    settings.params["choice"] = "b"
    settings.params["nested"]["items"].append(3)
    settings.recent_files.append("two.mp3")
    settings.queue[0]["status"] = "failed"
    settings.queue[0]["midi_path"] = ""
    settings.custom_params = "tempo=120"

    assert snapshot.theme == "light"
    assert snapshot.params["choice"] == "a"
    assert snapshot.params["nested"]["items"] == (1, 2)
    assert snapshot.recent_files == ("one.mp3",)
    assert snapshot.queue[0]["status"] == "done"
    assert snapshot.queue[0]["midi_path"] == "one.mid"
    assert snapshot.custom_params == "tempo=96"
    with pytest.raises(FrozenInstanceError):
        snapshot.theme = "dark"

    thawed = snapshot.to_mapping()
    thawed["queue"][0]["status"] = "changed"
    thawed["params"]["nested"]["items"].append(99)
    assert snapshot.to_mapping()["queue"][0]["status"] == "done"
    assert snapshot.to_mapping()["params"]["nested"]["items"] == [1, 2]


def test_writer_serializes_and_writes_off_the_calling_thread_without_blocking(tmp_path, monkeypatch):
    real_dumps = settings_mod.json.dumps
    started = threading.Event()
    release = threading.Event()
    serializing_threads = []
    caller = threading.get_ident()

    def slow_dumps(obj, *args, **kwargs):
        serializing_threads.append(threading.get_ident())
        started.set()
        if not release.wait(3.0):
            raise TimeoutError("测试未放行序列化")
        return real_dumps(obj, *args, **kwargs)

    monkeypatch.setattr(settings_mod.json, "dumps", slow_dumps)
    path = tmp_path / "settings.json"
    writer = SettingsWriter(path=path)
    try:
        snapshot = Settings(theme="dark", queue=[{"path": "a.mp3"}]).snapshot()
        begin = time.perf_counter()
        ticket = writer.submit(snapshot)
        call_ms = (time.perf_counter() - begin) * 1000.0
        # 行为测试只验证调用端没有等待慢序列化；毫秒预算由独立基准验收。
        assert call_ms < 1500.0
        assert started.wait(1.0)
        assert serializing_threads and serializing_threads[0] != caller
        assert not ticket.done()
        release.set()
        assert ticket.result(timeout=2.0) is True
        persisted = json.loads(path.read_text(encoding="utf-8"))
        assert persisted["theme"] == "dark"
        assert persisted["queue"] == [{"path": "a.mp3"}]
    finally:
        release.set()
        assert writer.shutdown(timeout=2.0) is True


def test_settings_save_keeps_previous_file_and_cleans_temp_when_atomic_replace_fails(
    tmp_path, monkeypatch, caplog
):
    path = tmp_path / "settings.json"
    original = '{"theme": "light"}'
    path.write_text(original, encoding="utf-8")

    def fail_replace(_source, _target):
        raise OSError("注入的原子替换失败")

    monkeypatch.setattr(settings_mod.os, "replace", fail_replace)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="vocal2midi.settings"):
        Settings(theme="dark").save(path)

    assert path.read_text(encoding="utf-8") == original
    assert "设置保存失败" in caplog.text and "原子替换失败" in caplog.text
    assert [entry.name for entry in tmp_path.iterdir()] == ["settings.json"]


def test_atomic_replace_retries_a_transient_windows_sharing_violation(
    tmp_path, monkeypatch
):
    path = tmp_path / "settings.json"
    path.write_text('{"theme": "light"}', encoding="utf-8")
    real_replace = settings_mod.os.replace
    calls = []

    def flaky_replace(source, target):
        calls.append((source, target))
        if len(calls) == 1:
            error = PermissionError(13, "sharing violation")
            error.winerror = 5
            raise error
        return real_replace(source, target)

    monkeypatch.setattr(settings_mod.os, "replace", flaky_replace)
    Settings(theme="dark").save(path)

    assert len(calls) == 2
    assert json.loads(path.read_text(encoding="utf-8"))["theme"] == "dark"
    assert [entry.name for entry in tmp_path.iterdir()] == ["settings.json"]
