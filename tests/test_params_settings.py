"""文本参数与设置文件的容错。"""

from __future__ import annotations

from vocal2midi.core.params import normalize, parse_custom_params
from vocal2midi.core.settings import Settings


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
