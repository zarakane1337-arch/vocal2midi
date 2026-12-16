"""依赖安装引擎（setup.exe 与「修复依赖」共用）。

流程：
    1. 测速选出最快的国内镜像（真实吞吐，见 core.mirrors）
    2. 检测 NVIDIA 显卡决定 torch 变体（cpu / cu128）
    3. 用多连接下载器从 PyTorch 镜像预先取回 torch / torchaudio 大轮子
       （它们不在 PyPI 简单索引里，必须单独取）
    4. 用 pip 的 `--dry-run --report` 解析出完整依赖闭包与精确 wheel URL
    5. 用 core.net 的多连接下载器把 wheel 并发拉到本地缓存（比 pip 单流快数倍）
    6. `pip install --no-index --find-links <缓存>` 离线装配
    7. 准备 ffmpeg（优先取 imageio-ffmpeg 轮子里的二进制）
    8. 全量导入自检，写 marker

任何一步失败都会切换到次快镜像重试；进度与日志通过回调 + 进度文件双通道输出，
后者供安装器轮询显示。
"""

from __future__ import annotations

import importlib.metadata
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import unquote

from .. import paths
from . import mirrors, net

log = logging.getLogger("vocal2midi.installer")

# ---------------------------------------------------------------------------
# 依赖清单
# ---------------------------------------------------------------------------

TORCH_VERSION = "2.9.1"
TORCHAUDIO_VERSION = "2.9.1"
PYTORCH_FLAVORS = ("cpu", "cu128")

# torch / torchaudio 的 +cpu / +cu128 轮子不在任何 PyPI 简单索引里（PyPI 上只有
# 不带本地版本号的 2.9.1），只存在于 PyTorch 官方下载站及其国内镜像。
# 实测阿里云是唯一提供「扁平目录列表」且速度可用的国内镜像（上交、华为的
# /pytorch-wheels/ 目录页是 JS 界面/包名索引，不能当 --find-links 用）。
PYTORCH_WHEEL_BASE = "https://mirrors.aliyun.com/pytorch-wheels"

# pip 单流拉 194MB / 2.7GB 的大轮子很慢，这里用多连接下载器直取，
# 再以本地 --find-links 喂给 pip，避免 pip 为了读元数据把 2.7GB 重下一遍。
TORCH_WHEEL_CONNECTIONS = 8


def _core_specs(flavor: str) -> list[str]:
    suffix = f"+{flavor}"
    return [
        f"torch=={TORCH_VERSION}{suffix}",
        f"torchaudio=={TORCHAUDIO_VERSION}{suffix}",
        "demucs==4.1.0",
        "swift-f0[audio,midi]==0.3.0",
        "onnxruntime>=1.19",
        "soundfile",
        "soxr",
        "mido",
        "PySide6-Essentials==6.9.3",
        "imageio-ffmpeg==0.6.0",
    ]


# 自检用的导入名 → 友好名
IMPORT_CHECKS: tuple[tuple[str, str], ...] = (
    ("torch", "PyTorch"),
    ("torchaudio", "TorchAudio"),
    ("demucs.api", "Demucs"),
    ("swift_f0", "SwiftF0"),
    ("onnxruntime", "ONNX Runtime"),
    ("soundfile", "soundfile"),
    ("soxr", "soxr"),
    ("mido", "mido"),
    ("numpy", "NumPy"),
    ("PySide6.QtWidgets", "PySide6"),
)

FFMPEG_WHEEL_GLOB = "ffmpeg-win64-*.exe"

# 子进程一律不弹黑窗：安装器与自检跑在界面旁边，闪一个控制台很难看。
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ---------------------------------------------------------------------------
# 进度总线
# ---------------------------------------------------------------------------


_PROGRESS_WRITE_INTERVAL = 0.1


@dataclass
class Progress:
    """安装进度。既回调给界面，也落盘给安装器轮询。"""

    progress_file: Path | None = None
    on_progress: Callable[[float, str], None] | None = None
    on_log: Callable[[str], None] | None = None
    log_file: Path | None = None
    _started: float = field(default_factory=time.time)
    _last_write: float = 0.0
    _last_state: str = ""
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def log(self, message: str) -> None:
        log.info(message)
        if self.on_log:
            self.on_log(message)
        self._append_log(message)
        self._write(state="running", message=message)

    def _append_log(self, message: str) -> None:
        """把日志逐行追加到文件，供安装界面实时滚动显示。"""
        if not self.log_file:
            return
        try:
            stamp = time.strftime("%H:%M:%S")
            with self.log_file.open("a", encoding="utf-8") as fh:
                fh.write(f"[{stamp}] {message}\n")
        except OSError:
            pass

    def update(self, fraction: float, message: str) -> None:
        fraction = max(0.0, min(1.0, float(fraction)))
        if self.on_progress:
            self.on_progress(fraction, message)
        self._write(state="running", percent=round(fraction * 100, 1), message=message)

    def finish(self, message: str, ok: bool = True) -> None:
        if self.on_progress:
            self.on_progress(1.0 if ok else 0.0, message)
        self._append_log(("完成：" if ok else "失败：") + message)
        self._write(state="done" if ok else "failed", percent=100 if ok else 0, message=message)

    def _write(self, state: str, percent: float | None = None, message: str = "") -> None:
        """把进度落盘（安装器/托盘轮询读它）。

        下载回调来自多个分片线程：这里既做节流（running 状态最多 10 Hz），
        也用锁护住 `tmp → replace`，否则两个线程会同时写同一个 `.tmp`。
        终态（done / failed）不节流，必须立刻落盘。
        """
        if not self.progress_file:
            return
        with self._lock:
            now = time.monotonic()
            if (
                state == "running"
                and self._last_state == "running"
                and now - self._last_write < _PROGRESS_WRITE_INTERVAL
            ):
                return
            self._last_write = now
            self._last_state = state
            payload = {
                "state": state,
                "percent": percent,
                "message": message,
                "elapsed": round(time.time() - self._started, 1),
            }
            try:
                tmp = self.progress_file.with_suffix(".tmp")
                tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, self.progress_file)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# 环境探测
# ---------------------------------------------------------------------------


def has_nvidia_gpu() -> tuple[bool, str]:
    """用 nvidia-smi 判断是否有可用 NVIDIA 显卡，返回 (是否可用, 显卡名)。"""
    exe = shutil.which("nvidia-smi")
    if not exe:
        candidates = [
            Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "NVIDIA Corporation" / "NVSMI" / "nvidia-smi.exe",
        ]
        exe = next((str(c) for c in candidates if c.exists()), None)
    if not exe:
        return False, ""
    try:
        out = subprocess.run(
            [exe, "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return False, ""
    name = (out.stdout or "").strip().splitlines()[0].strip() if (out.stdout or "").strip() else ""
    return out.returncode == 0 and bool(name), name


def choose_torch_flavor(requested: str = "auto") -> tuple[str, str]:
    """返回 (flavor, 说明)。requested 为 auto/cpu/cu128。"""
    requested = (requested or "auto").strip().lower()
    if requested in PYTORCH_FLAVORS:
        return requested, f"已指定 {requested} 版本"
    ok, name = has_nvidia_gpu()
    if ok:
        return "cu128", f"检测到 NVIDIA 显卡（{name}），安装 CUDA 加速版本"
    return "cpu", "未检测到 NVIDIA 显卡，安装 CPU 版本"


def _dist_version(name: str) -> str | None:
    """只问包元数据，不 import：装没装、什么版本，这里就够了。"""
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _cuda_tag(version: str | None) -> str | None:
    """从 torch 的本地版本号里读出 CUDA 版本：`2.9.1+cu128` → `12.8`。

    Windows 的 CUDA 轮子带 `+cuXXX`；PyPI 的 CPU 轮子不带后缀或带 `+cpu`。
    """
    match = re.search(r"\+cu(\d+)", version or "")
    if not match:
        return None
    digits = match.group(1)
    if len(digits) == 3:
        return f"{digits[:2]}.{digits[2]}"
    return digits


def torch_state() -> dict[str, object]:
    """当前环境里 torch 的安装情况。**不导入 torch。**

    以前这里 `import torch` 取版本号和 CUDA 状态：导入一次要几秒（连带一整套
    CUDA 运行库），而自检是在首屏跑 —— 用户看到的就是一个假死窗口。版本号问
    包元数据就行，CUDA 口味看版本后缀；真正能不能用 CUDA 由 torch 在分离时
    自己确认（docs/adr/0004-offline-first-install.md）。
    """
    state: dict[str, object] = {"installed": False, "version": None, "cuda": None, "gpu": False, "gpu_name": ""}
    version = _dist_version("torch")
    cuda = _cuda_tag(version)
    has_gpu, gpu_name = has_nvidia_gpu()
    if version is None:
        state["gpu_name"] = gpu_name if has_gpu else ""
        return state
    state["installed"] = True
    state["version"] = version
    state["cuda"] = cuda
    # 「装了 CUDA 版 torch」+「机器上有 NVIDIA 显卡」才敢说可用；其余都算 CPU。
    state["gpu"] = bool(cuda and has_gpu)
    state["gpu_name"] = gpu_name if state["gpu"] else ""
    return state


def missing_modules() -> list[tuple[str, str]]:
    """返回缺失的 (导入名, 友好名)。"""
    import importlib.util

    missing = []
    for module, label in IMPORT_CHECKS:
        try:
            if importlib.util.find_spec(module) is None:
                missing.append((module, label))
        except (ImportError, ValueError):
            missing.append((module, label))
    return missing


def deps_ready() -> bool:
    """依赖是否齐全（不实际导入，只查 spec + 标记）。"""
    if not paths.deps_marker().exists():
        return False
    return not missing_modules()


def mark_ready(flavor: str = "") -> None:
    marker = paths.deps_marker()
    paths.ensure_dir(marker.parent)
    marker.write_text(
        json.dumps(
            {
                "installed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "torch_flavor": flavor,
                "python": sys.version.split()[0],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# pip 辅助
# ---------------------------------------------------------------------------


def _pip_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    env["PIP_NO_INPUT"] = "1"
    env.pop("PYTHONHOME", None)
    return env


def _pip_base(python: Path, mirror: mirrors.Mirror, cache_dir: Path, find_links: Iterable[Path] = ()) -> list[str]:
    args = [
        str(python),
        "-m",
        "pip",
        "install",
        "--no-input",
        "--disable-pip-version-check",
        "--no-warn-script-location",
        "--index-url",
        mirror.index_url,
        "--cache-dir",
        str(cache_dir / "pip-cache"),
    ]
    for link in find_links:
        args += ["--find-links", str(link)]
    return args


def ensure_pip(python: Path, mirror: mirrors.Mirror, progress: Progress) -> None:
    """确保解释器里有 pip；没有就从一个 pip 轮子直接解包（免 get-pip.py）。"""
    probe = subprocess.run(
        [str(python), "-m", "pip", "--version"],
        capture_output=True,
        text=True,
        timeout=120,
        env=_pip_env(),
        creationflags=_NO_WINDOW,
    )
    if probe.returncode == 0:
        progress.log("pip 已就绪：" + (probe.stdout or "").strip().splitlines()[0])
        return
    progress.log("解释器缺少 pip，正在从镜像安装 pip…")

    index_url = mirror.index_url.rstrip("/") + "/pip/"
    req = net._request(index_url, method="GET", timeout=25)  # noqa: SLF001 - 同包内复用
    html = req.read().decode("utf-8", "ignore")
    names = re.findall(r'<a href="([^"#]+)[^"]*"[^>]*>([^<]+\.whl)</a>', html)
    wheels = [href for href, name in names if re.match(r"pip-\d[\w.]*-py3-none-any\.whl$", name)]
    if not wheels:
        raise RuntimeError("镜像上没有可用的 pip 轮子")
    url = wheels[-1]
    if not url.startswith("http"):
        # 镜像的轮子链接是相对 /simple/<pkg>/ 的路径，用 urljoin 解析（不要用 normpath，会吃掉 //）
        from urllib.parse import urljoin

        url = urljoin(index_url, url)
    bootstrap_dir = cache_dir_download_dir() / ("pip-bootstrap-" + uuid.uuid4().hex[:8])
    paths.ensure_dir(bootstrap_dir)
    target = bootstrap_dir / url.rsplit("/", 1)[-1]
    site = paths.site_packages()
    paths.ensure_dir(site)
    try:
        net.download(url, target, connections=4)
        with zipfile.ZipFile(target) as zf:
            zf.extractall(site)
    finally:
        shutil.rmtree(bootstrap_dir, ignore_errors=True)
    progress.log(f"pip 已安装到 {site}")


def ensure_pip_offline(python: Path, wheel_dir: Path, progress: Progress) -> None:
    """全新内嵌运行时没有 pip：离线时从包内 pip wheel 引导，不触网。"""
    probe = subprocess.run(
        [str(python), "-m", "pip", "--version"],
        capture_output=True,
        text=True,
        timeout=120,
        env=_pip_env(),
        creationflags=_NO_WINDOW,
    )
    if probe.returncode == 0:
        return
    pip_wheels = sorted(wheel_dir.glob("pip-*.whl"))
    if not pip_wheels:
        raise RuntimeError("离线包缺少 pip-*.whl，无法为全新运行时引导 pip")
    site = paths.site_packages()
    paths.ensure_dir(site)
    try:
        with zipfile.ZipFile(pip_wheels[-1]) as zf:
            zf.extractall(site)
    except (OSError, zipfile.BadZipFile) as exc:
        raise RuntimeError(f"离线引导 pip 失败：{exc}") from exc
    progress.log("已从离线包引导 pip")


def _torch_wheel_names(flavor: str) -> list[str]:
    return [
        _wheel_filename("torch", TORCH_VERSION, flavor),
        _wheel_filename("torchaudio", TORCHAUDIO_VERSION, flavor),
    ]


def _torch_digest_file(dest: Path) -> Path:
    return dest.with_name(dest.name + ".sha256")


def _torch_cache_valid(dest: Path) -> bool:
    """缓存的 torch 轮子必须有上次下载后记下的 SHA-256。"""
    digest_file = _torch_digest_file(dest)
    try:
        expected = digest_file.read_text(encoding="ascii").strip().lower()
        if len(expected) != 64:
            return False
        return net._sha256(dest).lower() == expected
    except OSError:
        return False


def _clear_torch_cache(dest: Path) -> None:
    dest.unlink(missing_ok=True)
    _torch_digest_file(dest).unlink(missing_ok=True)
    shutil.rmtree(dest.parent / (dest.name + ".parts"), ignore_errors=True)


def _wheel_archive_valid(dest: Path) -> bool:
    """缓存命中和落盘时都确认它仍是一个可读的 wheel（zip），不只是“够大”。"""
    try:
        with zipfile.ZipFile(dest) as zf:
            names = zf.namelist()
    except (OSError, zipfile.BadZipFile):
        return False
    return any(name.endswith(".dist-info/METADATA") for name in names)


def _wheel_filename(name: str, version: str, flavor: str) -> str:
    """拼出 cp312/win_amd64 轮子文件名。本地版本号里的 + 在 URL 里要写成 %2B。"""
    import sys as _sys

    tag = f"cp{_sys.version_info.major}{_sys.version_info.minor}"
    local = f"+{flavor}" if flavor else ""
    return f"{name}-{version}{local}-{tag}-{tag}-win_amd64.whl"


def prefetch_torch(
    flavor: str,
    cache_dir: Path,
    progress: Progress,
    on_progress_span: tuple[float, float] = (0.05, 0.2),
) -> Path:
    """把 torch / torchaudio 的大轮子用多连接下载器预先拉到本地目录。

    返回可作为 pip --find-links 的目录。这样 pip 解析时能在本地看到它们，
    不会为了读取 METADATA 而单流重下 194MB / 2.7GB。
    """
    target_dir = paths.ensure_dir(cache_dir / "torch-wheels")
    items = [
        ("torch", TORCH_VERSION, flavor),
        ("torchaudio", TORCHAUDIO_VERSION, flavor),
    ]
    base = f"{PYTORCH_WHEEL_BASE.rstrip('/')}/{flavor}/"
    lo, hi = on_progress_span
    for index, (name, version, local) in enumerate(items):
        filename = _wheel_filename(name, version, local)
        dest = target_dir / filename
        if dest.exists():
            if dest.stat().st_size > 1048576 and _torch_cache_valid(dest):
                progress.log(f"已缓存并通过校验 {filename}")
                continue
            # 没有摘要或摘要不符的旧缓存不能仅凭“大于 1MB”复用。
            _clear_torch_cache(dest)
        else:
            _torch_digest_file(dest).unlink(missing_ok=True)
        url = base + filename.replace("+", "%2B")
        progress.log(f"下载 {name} {version}+{flavor}（多连接）…")

        def report(done: int, size: int, _name=name, _i=index) -> None:
            span = (hi - lo) / len(items)
            frac = lo + span * _i + span * (done / size if size else 0)
            progress.update(frac, f"下载 {_name}（{done / 1048576:.0f}/{size / 1048576:.0f} MB）")

        try:
            net.download(url, dest, connections=TORCH_WHEEL_CONNECTIONS, on_progress=report, min_size=1048576)
        except net.DownloadError as exc:
            raise RuntimeError(f"torch 轮子下载失败（{flavor}）：{exc}") from exc
        if not _wheel_archive_valid(dest):
            _clear_torch_cache(dest)
            raise RuntimeError(f"torch 轮子不是有效的 wheel：{filename}")
        try:
            _torch_digest_file(dest).write_text(net._sha256(dest), encoding="ascii")
        except OSError as exc:
            log.warning("无法写入 torch 轮子摘要：%s", exc)
    progress.update(hi, "torch 轮子已就绪")
    return target_dir


def cache_dir_download_dir() -> Path:
    path = paths.user_cache_dir() / "wheels"
    paths.ensure_dir(path)
    return path


def resolve_wheels(
    python: Path,
    mirror: mirrors.Mirror,
    flavor: str,
    specs: Iterable[str],
    cache_dir: Path,
    progress: Progress,
    find_links: Iterable[Path] = (),
) -> list[dict]:
    """用 pip 的 --dry-run --report 解析依赖闭包，返回 wheel 清单。"""
    report = cache_dir / "report.json"
    report.unlink(missing_ok=True)
    args = _pip_base(python, mirror, cache_dir, find_links) + [
        "--ignore-installed",
        "--dry-run",
        "--report",
        str(report),
        "--only-binary",
        ":all:",
        *specs,
    ]
    progress.log("解析依赖闭包…")
    result = subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
        env=_pip_env(),
        creationflags=_NO_WINDOW,
    )
    if result.returncode != 0 or not report.exists():
        tail = (result.stderr or result.stdout or "").strip().splitlines()[-6:]
        raise RuntimeError("依赖解析失败：" + " / ".join(tail))
    payload = json.loads(report.read_text(encoding="utf-8"))
    wheels = []
    for item in payload.get("install", []):
        info = item.get("download_info") or {}
        url = info.get("url")
        if not url:
            continue
        meta = item.get("metadata") or {}
        archive = info.get("archive_info") or {}
        hashes = archive.get("hashes") or {}
        sha = hashes.get("sha256") or (archive.get("hash", "").split("=")[-1] if archive.get("hash") else None)
        # 轮子文件名里的本地版本号在 URL 中是 %2B（torch-2.9.1%2Bcpu-...whl），
        # 落盘前必须解码，否则 pip 认不出这是轮子（Invalid wheel filename）。
        filename = unquote(url.rsplit("/", 1)[-1].split("#")[0])
        wheels.append(
            {
                "name": meta.get("name", "?"),
                "version": meta.get("version", "?"),
                "url": url,
                "sha256": sha,
                "filename": filename,
            }
        )
    progress.log(f"依赖闭包共 {len(wheels)} 个轮子")
    return wheels


def fetch_wheels(
    wheels: list[dict],
    cache_dir: Path,
    progress: Progress,
    on_progress_span: tuple[float, float] = (0.25, 0.8),
    target_dir: Path | None = None,
) -> Path:
    """并发多连接下载本次解析清单里的轮子，返回隔离的目标目录。"""
    if target_dir is None:
        target_dir = cache_dir / "downloads" / ("run-" + uuid.uuid4().hex[:8])
    target_dir = paths.ensure_dir(target_dir)
    total = len(wheels)
    if total == 0:
        return target_dir
    for index, wheel in enumerate(wheels, start=1):
        dest = target_dir / wheel["filename"]
        lo, hi = on_progress_span
        base_fraction = lo + (hi - lo) * (index - 1) / total
        span = (hi - lo) / total
        progress.log(f"[{index}/{total}] {wheel['name']} {wheel['version']} · {wheel['filename']}")

        url = wheel["url"]
        if url.startswith("file:"):
            # pip 从本地 --find-links 目录解析出来的（torch/torchaudio 大轮子），
            # 已经在磁盘上，直接复制过去即可。
            from urllib.parse import unquote, urlparse

            source = Path(unquote(urlparse(url).path.lstrip("/")))
            if not source.exists():
                raise RuntimeError(f"本地 wheel 不存在：{source}")
            try:
                os.link(source, dest)
            except OSError:
                shutil.copy2(source, dest)
            progress.update(base_fraction + span, f"已就绪 {wheel['filename']}")
            continue

        def report(done: int, size: int, _base=base_fraction, _span=span, _name=wheel["filename"]) -> None:
            frac = _base + (_span * (done / size if size else 0))
            progress.update(frac, f"下载 {_name}（{done / 1048576:.0f}/{size / 1048576:.0f} MB）")

        try:
            net.download(
                url,
                dest,
                connections=8,
                on_progress=report,
                expected_sha256=wheel.get("sha256"),
                min_size=128,
            )
        except net.DownloadError as exc:
            raise RuntimeError(f"下载失败 {wheel['filename']}：{exc}") from exc
    return target_dir


def install_from_dir(
    python: Path,
    wheel_dir: Path,
    progress: Progress,
    *,
    force: bool = False,
    wheel_names: Iterable[str] | None = None,
) -> None:
    """离线装配已下载的轮子。"""
    progress.update(0.82, "安装依赖（离线装配）")
    args = [
        str(python),
        "-m",
        "pip",
        "install",
        "--no-input",
        "--disable-pip-version-check",
        "--no-index",
        "--find-links",
        str(wheel_dir),
        "--no-warn-script-location",
    ]
    if force:
        args.append("--force-reinstall")
    selected = (
        [wheel_dir / name for name in wheel_names]
        if wheel_names is not None
        else sorted(wheel_dir.glob("*.whl"))
    )
    result = subprocess.run(
        args + [str(p) for p in selected],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=3600,
        env=_pip_env(),
        creationflags=_NO_WINDOW,
    )
    if result.returncode != 0:
        tail = (result.stderr or result.stdout or "").strip().splitlines()[-8:]
        raise RuntimeError("离线安装失败：" + " / ".join(tail))
    progress.log("依赖装配完成")


def setup_ffmpeg(python: Path, progress: Progress) -> Path | None:
    """准备 ffmpeg：优先从 imageio-ffmpeg 的轮子里取，失败则用系统 ffmpeg。"""
    target = paths.bin_dir() / "ffmpeg.exe"
    if target.exists() and target.stat().st_size > 1024:
        progress.log(f"ffmpeg 已就绪：{target}")
        return target
    probe = subprocess.run(
        [str(python), "-c", "import imageio_ffmpeg,sys;print(imageio_ffmpeg.get_ffmpeg_exe())"],
        capture_output=True,
        text=True,
        timeout=120,
        env=_pip_env(),
        creationflags=_NO_WINDOW,
    )
    if probe.returncode == 0:
        candidate = Path((probe.stdout or "").strip())
        if candidate.exists():
            paths.ensure_dir(target.parent)
            shutil.copy2(candidate, target)
            progress.log(f"ffmpeg 已复制到 {target}")
            return target
    fallback = paths.ffmpeg_exe()
    if fallback:
        progress.log(f"使用系统 ffmpeg：{fallback}")
        return fallback
    progress.log("警告：未找到 ffmpeg，部分音频格式可能无法读取")
    return None


def self_check(python: Path, progress: Progress) -> tuple[bool, list[str]]:
    """逐项导入自检，返回 (是否全部通过, 失败项)。"""
    script = (
        "import importlib, json, sys\n"
        "mods = json.loads(sys.argv[1])\n"
        "bad = []\n"
        "for m in mods:\n"
        "    try:\n"
        "        importlib.import_module(m)\n"
        "    except Exception as exc:\n"
        "        bad.append(f'{m}: {exc.__class__.__name__}: {exc}')\n"
        "print(json.dumps(bad, ensure_ascii=False))\n"
    )
    mods = [m for m, _ in IMPORT_CHECKS]
    result = subprocess.run(
        [str(python), "-c", script, json.dumps(mods)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
        env=_pip_env(),
        creationflags=_NO_WINDOW,
    )
    if result.returncode != 0:
        return False, [(result.stderr or result.stdout or "").strip()[-400:]]
    try:
        bad = json.loads((result.stdout or "[]").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return False, ["自检输出无法解析"]
    return not bad, bad


def _candidate_mirrors(
    force_mirror: str | None,
    progress: Progress,
    *,
    action: str,
    measure_fraction: float,
) -> list[mirrors.Mirror]:
    """按用户指定或实时测速给出前三个候选镜像（在线安装与制包共用）。"""
    if force_mirror:
        chosen = mirrors.get_mirror(force_mirror)
        ranking = mirrors.MirrorRanking(scores=[mirrors.MirrorScore(chosen, 0.0, 1.0)])
        progress.log(f"按指定镜像{action}：{chosen.name}")
    else:
        progress.update(measure_fraction, "正在测速国内镜像…")
        ranking = mirrors.get_ranking(seconds=2.5, on_log=progress.log, force=True)
    return ranking.ordered[:3] if ranking.scores else list(mirrors.MIRRORS[:3])


def _finalize_install(python: Path, flavor: str, progress: Progress) -> None:
    """依赖装配完成后的共同收尾：ffmpeg、自检、就绪标记。"""
    progress.update(0.88, "配置 ffmpeg")
    setup_ffmpeg(python, progress)
    progress.update(0.95, "自检依赖")
    ok, bad = self_check(python, progress)
    if not ok:
        raise RuntimeError("自检未通过：" + "；".join(bad[:3]))
    mark_ready(flavor)


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------


def _install_offline(
    python: Path,
    wheel_dir: Path,
    flavor: str,
    progress: Progress,
    *,
    force: bool = False,
) -> bool:
    """从本地 wheel 目录装全套依赖。不测速、不下载、不解析——这些才最容易失败。"""
    progress.update(0.05, "离线安装：检查本地 wheel 目录")
    if not wheel_dir.is_dir():
        progress.finish(f"离线目录不存在：{wheel_dir}", ok=False)
        return False
    wheels = sorted(wheel_dir.glob("*.whl"))
    if not wheels:
        progress.finish(f"离线目录里没有 wheel 文件：{wheel_dir}", ok=False)
        return False
    progress.log(f"本地 wheel 数量：{len(wheels)}")
    try:
        # 全新内嵌运行时没有 pip；从包内引导后再用 --no-index 装配。
        ensure_pip_offline(python, wheel_dir, progress)
        runtime_wheels = [
            wheel.name
            for wheel in wheels
            if not (wheel.name.lower().startswith("pip-") and wheel.suffix.lower() == ".whl")
        ]
        install_from_dir(
            python,
            wheel_dir,
            progress,
            force=force,
            wheel_names=runtime_wheels,
        )
        _finalize_install(python, flavor, progress)
        progress.log("离线安装完成")
        progress.finish("依赖安装完成")
        return True
    except Exception as exc:  # noqa: BLE001 - 原因要带回界面，不能只写日志
        log.exception("离线安装失败")
        progress.finish(f"离线安装失败：{exc}", ok=False)
        return False


def make_offline_bundle(
    dest_dir: str | Path,
    *,
    flavor: str = "auto",
    force_mirror: str | None = None,
    progress: Progress | None = None,
) -> Path:
    """把全部依赖下载成一个能拷走的目录（离线包）。

    产物形状与 `install_dependencies(offline_dir=...)` 期望的一致：一个目录，
    里面躺着一堆 `*.whl`。生成侧联网一次，使用侧从此不碰网络。
    """
    progress = progress or Progress()
    python = paths.python_exe(windowed=False)
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)

    chosen_flavor, reason = choose_torch_flavor(flavor)
    progress.log(reason)

    cache_dir = paths.ensure_dir(paths.user_cache_dir() / "install")
    progress.update(0.02, "下载 torch（用于离线包）")
    torch_dir = prefetch_torch(chosen_flavor, cache_dir, progress, on_progress_span=(0.02, 0.45))

    candidates = _candidate_mirrors(
        force_mirror,
        progress,
        action="解析",
        measure_fraction=0.5,
    )

    # 离线包必须自带 pip wheel：目标机可能是刚解压、完全没有 pip 的内嵌运行时。
    specs = _core_specs(chosen_flavor) + ["pip"]
    wheels: list[dict] = []
    last_error = ""
    for mirror in candidates:
        try:
            ensure_pip(python, mirror, progress)
            wheels = resolve_wheels(python, mirror, chosen_flavor, specs, cache_dir, progress, (torch_dir,))
            break
        except Exception as exc:  # noqa: BLE001 - 换源重试
            last_error = f"{mirror.name}: {exc}"
            progress.log(f"镜像 {mirror.name} 解析失败：{exc}")
    if not wheels:
        raise RuntimeError("没有任何镜像能解析依赖：" + last_error)
    if not any(wheel["filename"].lower().startswith("pip-") for wheel in wheels):
        raise RuntimeError("依赖解析结果缺少 pip 轮子，无法生成可在全新运行时使用的离线包")

    staging = cache_dir / "bundle-staging" / uuid.uuid4().hex[:8]
    try:
        source = fetch_wheels(
            wheels,
            cache_dir,
            progress,
            on_progress_span=(0.55, 0.9),
            target_dir=staging,
        )
        # 重建目标目录的 wheel 集合：旧版本、旧 flavor 的残留不能混进新离线包。
        for stale in dest.glob("*.whl"):
            stale.unlink()
        copied = 0
        for wheel in wheels:
            item = source / wheel["filename"]
            if not item.is_file():
                raise RuntimeError(f"本次解析的 wheel 未落入暂存目录：{wheel['filename']}")
            shutil.copy2(item, dest / item.name)
            copied += 1
        # 正常情况下 file: URL 的 torch/torchaudio 已在 wheels 清单里；这里只补
        # 当前 flavor 的两个精确文件名，不把 torch-wheels 缓存里的其它版本一起带走。
        for name in _torch_wheel_names(chosen_flavor):
            target = dest / name
            cached = torch_dir / name
            if not target.exists() and cached.is_file():
                shutil.copy2(cached, target)
                copied += 1
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    progress.finish(f"离线包已生成：{copied} 个 wheel → {dest}")
    return dest


def install_dependencies(
    *,
    flavor: str = "auto",
    progress_file: str | Path | None = None,
    log_file: str | Path | None = None,
    on_progress: Callable[[float, str], None] | None = None,
    on_log: Callable[[str], None] | None = None,
    force_mirror: str | None = None,
    force: bool = False,
    offline_dir: str | Path | None = None,
) -> bool:
    """安装全部依赖。返回是否成功。

    `offline_dir` 指向一个装着 `*.whl` 的本地目录（用户从网盘/U 盘搬来的
    离线包）：给了它就全程走 `--no-index`，一个网络请求都不发。
    """
    from .install_plan import Source, plan_install
    python = paths.python_exe(windowed=False)
    log_path = Path(log_file) if log_file else None
    if log_path is not None:
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text("", encoding="utf-8")
        except OSError:
            log_path = None
    progress = Progress(
        progress_file=Path(progress_file) if progress_file else None,
        on_progress=on_progress,
        on_log=on_log,
        log_file=log_path,
    )
    progress.update(0.01, "检查运行环境")

    chosen_flavor, reason = choose_torch_flavor(flavor)
    plan = plan_install(
        deps_ready=deps_ready(),
        flavor=chosen_flavor,
        offline_dir=offline_dir,
        force=force,
    )
    if plan.source is Source.READY:
        progress.log("依赖已全部就绪，无需安装")
        for line in plan.describe():
            progress.log(line)
        progress.finish("依赖已就绪")
        return True

    progress.log(reason)
    for line in plan.describe():
        progress.log(line)

    # 离线：用户给了 wheel 目录，全程不联网。torch 与其余依赖都在里面，
    # 不需要测速、不需要解析、不需要逐个下载——这三步正是最容易失败的部分。
    if plan.source is Source.OFFLINE and plan.offline_dir is not None:
        return _install_offline(python, plan.offline_dir, chosen_flavor, progress, force=force)

    candidates = _candidate_mirrors(
        force_mirror,
        progress,
        action="安装",
        measure_fraction=0.03,
    )

    progress.log(f"torch 版本：{TORCH_VERSION}+{chosen_flavor}")

    specs = _core_specs(chosen_flavor)
    cache_dir = paths.ensure_dir(paths.user_cache_dir() / "install")

    # torch / torchaudio 只存在于 PyTorch 官方镜像，与「最快 PyPI 镜像」是两件事：
    # 先用多连接把两个大轮子拉到本地，后面所有 pip 操作都带上这个本地 find-links。
    try:
        progress.update(0.05, f"下载 torch（{chosen_flavor}）")
        torch_dir = prefetch_torch(chosen_flavor, cache_dir, progress, on_progress_span=(0.05, 0.2))
    except Exception as exc:  # noqa: BLE001 - 这一步失败就没有继续的意义
        log.exception("torch 轮子下载失败")
        progress.finish(f"torch 轮子下载失败：{exc}", ok=False)
        return False
    find_links: tuple[Path, ...] = (torch_dir,)

    last_error = ""

    for attempt, mirror in enumerate(candidates, start=1):
        progress.log(f"使用镜像：{mirror.name}（{mirror.index_url}）")
        attempt_dir = cache_dir / "staging" / uuid.uuid4().hex[:8]
        try:
            ensure_pip(python, mirror, progress)
            progress.update(0.22, "解析依赖")
            wheels = resolve_wheels(python, mirror, chosen_flavor, specs, cache_dir, progress, find_links)
            progress.update(0.28, f"开始下载 {len(wheels)} 个依赖包")
            wheel_dir = fetch_wheels(
                wheels,
                cache_dir,
                progress,
                on_progress_span=(0.28, 0.8),
                target_dir=attempt_dir,
            )
            install_from_dir(python, wheel_dir, progress, force=force)
            _finalize_install(python, chosen_flavor, progress)
            progress.log("全部依赖安装完成")
            progress.finish("依赖安装完成")
            return True
        except Exception as exc:  # noqa: BLE001 - 换源重试
            last_error = f"{mirror.name}: {exc}"
            log.exception("镜像 %s 安装失败", mirror.name)
            progress.log(f"镜像 {mirror.name} 安装失败：{exc}")
            if attempt < len(candidates):
                progress.log("切换到下一个镜像重试…")
        finally:
            shutil.rmtree(attempt_dir, ignore_errors=True)

    progress.finish(f"依赖安装失败：{last_error}", ok=False)
    return False


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="vocal2midi-installer", description="vocal2midi 依赖安装引擎")
    parser.add_argument("--install", action="store_true", help="安装缺失依赖")
    parser.add_argument("--check", action="store_true", help="只检查依赖状态")
    parser.add_argument("--flavor", default="auto", choices=("auto", "cpu", "cu128"), help="torch 变体")
    parser.add_argument("--mirror", default=None, help="强制使用某个镜像（key）")
    parser.add_argument("--progress-file", default=None, help="进度 JSON 文件路径（供安装器轮询）")
    parser.add_argument("--log-file", default=None, help="日志文件路径（供安装器滚动显示）")
    parser.add_argument("--force", action="store_true", help="即使已就绪也重新安装")
    parser.add_argument("--offline-dir", default=None, help="从本地 wheel 目录安装（全程不联网）")
    parser.add_argument("--make-bundle", default=None, metavar="DIR", help="把全部依赖下载到 DIR，做成可拷走的离线包")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    if args.check:
        state = torch_state()
        print(json.dumps({"ready": deps_ready(), "torch": state, "missing": missing_modules()}, ensure_ascii=False, indent=2))
        return 0 if deps_ready() else 1

    if not args.install and not args.make_bundle:
        parser.print_help()
        return 0

    if args.make_bundle:
        progress = Progress(
            progress_file=Path(args.progress_file) if args.progress_file else None,
            on_progress=lambda frac, text: print(f"[{frac * 100:5.1f}%] {text}", flush=True),
            on_log=lambda text: print(text, flush=True),
        )
        try:
            make_offline_bundle(args.make_bundle, flavor=args.flavor, force_mirror=args.mirror, progress=progress)
        except Exception as exc:  # noqa: BLE001 - CLI 要把原因打出来
            log.exception("生成离线包失败")
            progress.finish(f"生成离线包失败：{exc}", ok=False)
            return 1
        return 0

    ok = install_dependencies(
        flavor=args.flavor,
        progress_file=args.progress_file,
        log_file=args.log_file,
        force_mirror=args.mirror,
        force=args.force,
        offline_dir=args.offline_dir,
        on_progress=lambda frac, text: print(f"[{frac * 100:5.1f}%] {text}", flush=True),
        on_log=lambda text: print(text, flush=True),
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
