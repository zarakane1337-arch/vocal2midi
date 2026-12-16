"""安装器的离线引导、强制重建与隔离下载目录。"""

from __future__ import annotations

import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from vocal2midi import paths
from vocal2midi.core import installer
from vocal2midi.core.installer import Progress


def test_install_from_dir_force_and_selected_wheels(tmp_path, monkeypatch):
    (tmp_path / "a-1.0-py3-none-any.whl").write_bytes(b"a")
    (tmp_path / "b-1.0-py3-none-any.whl").write_bytes(b"b")
    calls = []

    def fake_run(args, **_kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(installer.subprocess, "run", fake_run)
    installer.install_from_dir(
        Path("python.exe"),
        tmp_path,
        Progress(),
        force=True,
        wheel_names=["a-1.0-py3-none-any.whl"],
    )
    command = calls[0]
    assert "--force-reinstall" in command
    assert "--no-index" in command
    assert any(part.endswith("a-1.0-py3-none-any.whl") for part in command)
    assert not any(part.endswith("b-1.0-py3-none-any.whl") for part in command)


def test_ensure_pip_offline_extracts_bundled_wheel(tmp_path, monkeypatch):
    wheel = tmp_path / "pip-24.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as zf:
        zf.writestr("pip/__init__.py", "__version__ = '24.0'\n")
    site = tmp_path / "site"
    monkeypatch.setattr(
        installer.subprocess,
        "run",
        lambda *_a, **_kw: SimpleNamespace(returncode=1, stdout="", stderr="No module named pip"),
    )
    monkeypatch.setattr(paths, "site_packages", lambda: site)

    installer.ensure_pip_offline(Path("python.exe"), tmp_path, Progress())
    assert (site / "pip" / "__init__.py").is_file()


def test_ensure_pip_offline_reports_missing_bootstrap(tmp_path, monkeypatch):
    monkeypatch.setattr(
        installer.subprocess,
        "run",
        lambda *_a, **_kw: SimpleNamespace(returncode=1, stdout="", stderr="No module named pip"),
    )
    with pytest.raises(RuntimeError, match="pip-.*whl"):
        installer.ensure_pip_offline(Path("python.exe"), tmp_path, Progress())


def test_offline_install_bootstraps_pip_and_excludes_it_from_runtime_wheels(tmp_path, monkeypatch):
    (tmp_path / "pip-24.0-py3-none-any.whl").write_bytes(b"pip")
    (tmp_path / "torch-2.9.1-cp312-cp312-win_amd64.whl").write_bytes(b"torch")
    calls = {}

    monkeypatch.setattr(installer, "ensure_pip_offline", lambda *_a, **_kw: calls.setdefault("boot", True))

    def fake_install(python, wheel_dir, progress, *, force=False, wheel_names=None):
        calls["install"] = (force, list(wheel_names or []))

    monkeypatch.setattr(installer, "install_from_dir", fake_install)
    monkeypatch.setattr(installer, "setup_ffmpeg", lambda *_a, **_kw: None)
    monkeypatch.setattr(installer, "self_check", lambda *_a, **_kw: (True, []))
    monkeypatch.setattr(installer, "mark_ready", lambda *_a, **_kw: None)

    ok = installer._install_offline(Path("python.exe"), tmp_path, "cpu", Progress(), force=True)
    assert ok is True
    assert calls["boot"] is True
    force, names = calls["install"]
    assert force is True
    assert names == ["torch-2.9.1-cp312-cp312-win_amd64.whl"]


def test_plan_ready_short_circuits_without_network(monkeypatch):
    monkeypatch.setattr(installer, "deps_ready", lambda: True)
    monkeypatch.setattr(
        installer,
        "prefetch_torch",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("ready 不应触发下载")),
    )
    assert installer.install_dependencies(flavor="cpu") is True


def test_make_bundle_replaces_stale_wheels_and_includes_pip(tmp_path, monkeypatch):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    dest = tmp_path / "bundle"
    dest.mkdir()
    (dest / "old-1.0-py3-none-any.whl").write_bytes(b"old")
    seen = {}

    monkeypatch.setattr(installer.paths, "python_exe", lambda **_kw: Path("python.exe"))
    monkeypatch.setattr(installer.paths, "user_cache_dir", lambda: cache_dir)
    monkeypatch.setattr(installer, "choose_torch_flavor", lambda _flavor: ("cpu", "测试"))

    def fake_prefetch(flavor, cache, progress, on_progress_span=None):
        torch_dir = cache / "torch-wheels"
        torch_dir.mkdir(parents=True, exist_ok=True)
        return torch_dir

    monkeypatch.setattr(installer, "prefetch_torch", fake_prefetch)
    monkeypatch.setattr(installer, "ensure_pip", lambda *_a, **_kw: None)

    def fake_resolve(python, mirror, flavor, specs, cache, progress, find_links=()):
        seen["specs"] = list(specs)
        return [
            {
                "name": "pip",
                "version": "24.0",
                "filename": "pip-24.0-py3-none-any.whl",
                "url": "https://example.invalid/pip.whl",
                "sha256": "",
            },
            {
                "name": "soundfile",
                "version": "0.12",
                "filename": "soundfile-0.12-py3-none-any.whl",
                "url": "https://example.invalid/soundfile.whl",
                "sha256": "",
            },
        ]

    monkeypatch.setattr(installer, "resolve_wheels", fake_resolve)

    def fake_fetch(wheels, cache, progress, on_progress_span=(0.0, 1.0), target_dir=None):
        target_dir.mkdir(parents=True, exist_ok=True)
        for wheel in wheels:
            (target_dir / wheel["filename"]).write_bytes(wheel["filename"].encode())
        return target_dir

    monkeypatch.setattr(installer, "fetch_wheels", fake_fetch)
    installer.make_offline_bundle(dest, force_mirror="aliyun", progress=Progress())

    files = sorted(p.name for p in dest.glob("*.whl"))
    assert files == ["pip-24.0-py3-none-any.whl", "soundfile-0.12-py3-none-any.whl"]
    assert "pip" in seen["specs"]
