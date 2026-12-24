"""基准记录文件读写与运行环境采集。"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import struct
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import budgets

SCHEMA_VERSION = 1

SOURCE_DIGEST_METHOD = (
    "sha256 over sorted posix relative paths of *.py files + NUL + "
    "LF-normalized file bytes + NUL (line endings and __pycache__ ignored)"
)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def digest_source_tree(source: str | Path) -> str:
    """对应用源码做对换行不敏感的稳定摘要。"""
    root = Path(source)
    digest = hashlib.sha256()
    files = sorted(
        (p for p in root.rglob("*.py") if "__pycache__" not in p.parts and p.is_file()),
        key=lambda p: p.relative_to(root).as_posix(),
    )
    for path in files:
        rel = path.relative_to(root).as_posix()
        data = path.read_bytes().replace(b"\r\n", b"\n")
        digest.update(rel.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(data)
        digest.update(b"\x00")
    return digest.hexdigest()


def file_info(path: str | Path, *, text_preview: bool = False) -> dict:
    """文件的大小、SHA-256，可选附一小段可读内容（用于确认残留内容）。"""
    target = Path(path)
    info = {"path": str(target), "bytes": target.stat().st_size, "sha256": sha256_file(target)}
    if text_preview:
        info["preview"] = target.read_bytes()[:200].decode("utf-8", "replace")
    return info


def _run_powershell_json(script: str, timeout: int = 30) -> dict:
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.decode("utf-8", "replace")[:300])
    raw = completed.stdout.decode("utf-8-sig", "replace").strip()
    if not raw:
        raise RuntimeError("PowerShell 没有返回机器信息")
    data = json.loads(raw)
    if isinstance(data, list):
        data = data[0]
    return data


def collect_machine() -> dict:
    """CPU / GPU / 内存 / OS 版本（失败时退回 platform 的保守信息）。"""
    fallback = {
        "os_caption": platform.platform(),
        "os_version": platform.version(),
        "os_arch": platform.machine(),
        "cpu_name": platform.processor() or "unknown",
        "cpu_physical_cores": None,
        "cpu_logical_processors": os.cpu_count(),
        "total_ram_bytes": None,
        "gpus": [],
    }
    if os.name != "nt":
        return fallback
    script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
        "$cpu=Get-CimInstance Win32_Processor | Select-Object -First 1;"
        "$os=Get-CimInstance Win32_OperatingSystem;"
        "$cs=Get-CimInstance Win32_ComputerSystem;"
        "$gpus=@(Get-CimInstance Win32_VideoController | ForEach-Object {"
        " @{name=[string]$_.Name; adapter_ram_bytes=if($_.AdapterRAM){[int64]$_.AdapterRAM}else{$null};"
        " driver_version=[string]$_.DriverVersion} });"
        "@{os_caption=[string]$os.Caption; os_version=[string]$os.Version;"
        " os_build=[string]$os.BuildNumber; os_arch=[string]$os.OSArchitecture;"
        " cpu_name=([string]$cpu.Name).Trim(); cpu_physical_cores=[int]$cpu.NumberOfCores;"
        " cpu_logical_processors=[int]$cpu.NumberOfLogicalProcessors;"
        " total_ram_bytes=[int64]$cs.TotalPhysicalMemory; gpus=$gpus}"
        " | ConvertTo-Json -Depth 4 -Compress"
    )
    try:
        return _run_powershell_json(script)
    except Exception as exc:  # noqa: BLE001 - 采集失败不阻断基准，只记录原因
        result = dict(fallback)
        result["collect_error"] = f"{type(exc).__name__}: {exc}"
        return result


def collect_runtime() -> dict:
    """解释器 / PySide6 / Qt / 是否内置嵌入运行时。"""
    exe_path = Path(sys.executable)
    embedded_pth = exe_path.with_name(
        f"python{sys.version_info.major}{sys.version_info.minor}._pth"
    )
    python_info = {
        "executable": sys.executable,
        "version": platform.python_version(),
        "full_version": sys.version.replace("\n", " "),
        "implementation": platform.python_implementation(),
        "compiler": platform.python_compiler(),
        "architecture_bits": struct.calcsize("P") * 8,
        "platform": sys.platform,
        "embedded_pth": embedded_pth.exists(),
        "embedded_pth_file": str(embedded_pth) if embedded_pth.exists() else None,
    }
    pyside = None
    qt = None
    shiboken = None
    errors: list[str] = []
    try:
        import PySide6  # type: ignore
        from PySide6 import QtCore  # type: ignore

        pyside = getattr(PySide6, "__version__", None)
        qt = QtCore.qVersion()
    except Exception as exc:  # noqa: BLE001
        errors.append(f"PySide6: {type(exc).__name__}: {exc}")
    try:
        import shiboken6  # type: ignore

        shiboken = getattr(shiboken6, "__version__", None)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"shiboken6: {type(exc).__name__}: {exc}")
    return {
        "python": python_info,
        "pyside6": {"version": pyside, "shiboken6": shiboken},
        "qt": {"version": qt},
        "qt_platform": os.environ.get("QT_QPA_PLATFORM", "unknown"),
        "qt_errors": errors,
    }


def collect_environment(*, include_machine: bool = True, runtime_note: str = "") -> dict:
    runtime = collect_runtime()
    env = {
        "platform": platform.platform(),
        "system": platform.system(),
        "release": platform.release(),
        "machine_platform": platform.machine(),
        "runtime_note": runtime_note,
        **runtime,
    }
    if include_machine:
        env["machine"] = collect_machine()
    return env


def collect_product(source: str | Path, *, app_version: str | None = None) -> dict:
    src = Path(source).resolve()
    version = app_version
    if version is None:
        try:
            import vocal2midi  # type: ignore

            version = getattr(vocal2midi, "__version__", None)
        except Exception:  # noqa: BLE001
            version = None
    return {
        "name": "vocal2midi",
        "version": version,
        "source_path": str(src),
        "source_digest_sha256": digest_source_tree(src),
        "source_digest_method": SOURCE_DIGEST_METHOD,
    }


def collect_installer(path: str | Path | None) -> dict | None:
    if not path:
        return None
    target = Path(path)
    if not target.is_file():
        return {"file": target.name, "path": str(target), "bytes": None, "sha256": None, "error": "not found"}
    return {
        "file": target.name,
        "path": str(target),
        "bytes": target.stat().st_size,
        "sha256": sha256_file(target),
    }


def build_deterministic_record(
    *,
    label: str,
    scenarios: dict,
    app_src: str | Path,
    installer_path: str | Path | None = None,
    runtime_note: str = "",
    notes: str = "",
    include_machine: bool = True,
) -> dict:
    return {
        "schema": SCHEMA_VERSION,
        "kind": "deterministic",
        "label": label,
        "recorded_at": utc_now(),
        "notes": notes,
        "product": collect_product(app_src),
        "installer": collect_installer(installer_path),
        "environment": collect_environment(include_machine=include_machine, runtime_note=runtime_note),
        "budgets": budgets.fixed_budgets(),
        "scenarios": scenarios,
    }


def build_e2e_record(
    *,
    label: str,
    app_src: str | Path,
    installer_path: str | Path | None = None,
    runtime_note: str = "",
    fixture: dict,
    conversion: dict,
    runs: list[dict],
    summary: dict,
    known_defects: list[dict] | None = None,
    notes: str = "",
    include_machine: bool = True,
) -> dict:
    return {
        "schema": SCHEMA_VERSION,
        "kind": "real-e2e",
        "label": label,
        "recorded_at": utc_now(),
        "notes": notes,
        "product": collect_product(app_src),
        "installer": collect_installer(installer_path),
        "environment": collect_environment(include_machine=include_machine, runtime_note=runtime_note),
        "budgets": budgets.fixed_budgets(),
        "fixture": fixture,
        "conversion": conversion,
        "runs": runs,
        "summary": summary,
        "known_defects": known_defects or [],
    }


def write_record(record: dict, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def load_record(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))
