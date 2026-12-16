"""安装规划器：三条路的选择只在一处，且不碰磁盘。"""

from __future__ import annotations

import builtins
import sys
from pathlib import Path

import pytest

from vocal2midi.core import installer
from vocal2midi.core.install_plan import FLAVORS, Source, plan_install


def test_ready_when_deps_ready() -> None:
    plan = plan_install(deps_ready=True)
    assert plan.source is Source.READY
    assert plan.steps == ()
    assert "已就绪" in plan.headline()


def test_force_turns_ready_into_mirror() -> None:
    plan = plan_install(deps_ready=True, force=True)
    assert plan.source is Source.MIRROR
    assert "重新安装" in plan.reason


def test_offline_dir_wins_over_mirror() -> None:
    plan = plan_install(deps_ready=False, offline_dir="C:/wheels")
    assert plan.source is Source.OFFLINE
    assert plan.offline_dir == Path("C:/wheels")
    assert "不联网" in plan.headline()


def test_offline_dir_beats_ready() -> None:
    # 依赖已经齐了，用户还是指定了目录：那是「用这些 wheel 重装」，照办。
    # 与 install_dependencies() 的快速通道判断保持一致。
    plan = plan_install(deps_ready=True, offline_dir="C:/wheels")
    assert plan.source is Source.OFFLINE


def test_unknown_flavor_falls_back_to_cpu() -> None:
    plan = plan_install(deps_ready=False, flavor="tpu")
    assert plan.flavor == "cpu"


def test_flavor_table_matches_installer() -> None:
    # 规划器复用安装器的口味表；两边漂了，这里先炸。
    assert FLAVORS == tuple(installer.PYTORCH_FLAVORS)


def test_describe_lists_steps_and_dir() -> None:
    lines = plan_install(deps_ready=False, offline_dir="D:/wheels", flavor="cu128").describe()
    text = "\n".join(lines)
    assert "cu128" in text
    assert "D:" in text.replace("\\", "/")
    assert "自检" in text


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("2.9.1+cu128", "12.8"), ("2.9.1+cu118", "11.8"), ("2.9.1+cu13", "13"), ("2.9.1", None), (None, None)],
)
def test_cuda_tag(raw: str | None, expected: str | None) -> None:
    assert installer._cuda_tag(raw) == expected


def test_torch_state_never_imports_torch(monkeypatch: pytest.MonkeyPatch) -> None:
    """自检不允许 import torch —— 那一下就是首屏假死。"""
    real_import = builtins.__import__

    def guarded(name: str, *args: object, **kwargs: object):
        if name == "torch" or name.startswith("torch."):
            raise AssertionError("torch_state() 不能导入 torch")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "torch", raising=False)
    monkeypatch.setattr(builtins, "__import__", guarded)
    monkeypatch.setattr(installer, "has_nvidia_gpu", lambda: (False, ""))
    state = installer.torch_state()
    assert set(state) == {"installed", "version", "cuda", "gpu", "gpu_name"}


def test_torch_state_reads_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(installer, "_dist_version", lambda _name: "2.9.1+cu128")
    monkeypatch.setattr(installer, "has_nvidia_gpu", lambda: (True, "RTX 5060"))
    state = installer.torch_state()
    assert state["installed"] is True
    assert state["version"] == "2.9.1+cu128"
    assert state["cuda"] == "12.8"
    assert state["gpu"] is True
    assert state["gpu_name"] == "RTX 5060"


def test_torch_state_cpu_build_has_no_cuda(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(installer, "_dist_version", lambda _name: "2.9.1")
    monkeypatch.setattr(installer, "has_nvidia_gpu", lambda: (True, "RTX 5060"))
    state = installer.torch_state()
    assert state["installed"] is True
    assert state["cuda"] is None
    assert state["gpu"] is False
