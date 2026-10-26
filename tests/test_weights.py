"""权重的完整性判定：只看字节数，不看「文件像是存在」。"""

from __future__ import annotations

from pathlib import Path

import pytest

from vocal2midi.core import weights
from vocal2midi.core.weights import ModelFile, missing_files

_TINY = ModelFile("tiny.th", 16)


@pytest.fixture
def checkpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "checkpoints"
    root.mkdir()
    monkeypatch.setattr(weights, "checkpoints_dir", lambda: root)
    # 用小文件顶替 84MB 的真权重：判据只看字节数，与文件多大无关。
    monkeypatch.setattr(weights, "MODEL_FILES", {"tiny": (_TINY,)})
    return root


def _write(path: Path, size: int) -> None:
    path.write_bytes(b"\0" * size)


def test_empty_dir_means_missing(checkpoints: Path) -> None:
    assert missing_files("tiny") == [_TINY]


def test_exact_size_is_complete(checkpoints: Path) -> None:
    _write(checkpoints / _TINY.filename, _TINY.size_bytes)
    assert missing_files("tiny") == []


def test_truncated_file_is_incomplete(checkpoints: Path) -> None:
    # 半截文件也可能远超旧的 1 KB 门槛 —— 旧判定会把它当成好的。
    _write(checkpoints / _TINY.filename, _TINY.size_bytes // 2)
    assert missing_files("tiny") == [_TINY]


def test_oversized_file_is_incomplete(checkpoints: Path) -> None:
    _write(checkpoints / _TINY.filename, _TINY.size_bytes + 1)
    assert missing_files("tiny") == [_TINY]


def test_is_complete_handles_missing_file(checkpoints: Path) -> None:
    assert weights._is_complete(checkpoints / "nope.th", _TINY) is False


def test_real_table_still_lists_htdemucs_ft() -> None:
    assert len(weights.MODEL_FILES["htdemucs_ft"]) == 5
    assert all(item.size_bytes > 84_000_000 for item in weights.MODEL_FILES["htdemucs_ft"])
