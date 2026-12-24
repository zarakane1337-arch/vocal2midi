"""真实短音频 + 真实模型端到端基线（与确定性夹具分开记录）。"""

from __future__ import annotations

import shutil
import statistics
import tempfile
import time
import traceback
import wave
from pathlib import Path

from .record import sha256_file, utc_now

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "e2e_short_speech.wav"
DEFAULT_MODEL = "htdemucs_ft"
DEFAULT_DEVICE = "auto"
# v3.1.1 的默认 quantize="off" 在非空音符时会触发转录后处理 NameError（既有缺陷，
# 见 known_defects）。端到端基线显式选合法值 1/16，保证完整成功链路可测量。
DEFAULT_PARAMS_OVERRIDES = {"quantize": "1/16"}
FIXTURE_ORIGIN = (
    "Windows SAPI (System.Speech) Microsoft Zira Desktop TTS, 22.05kHz mono 16-bit PCM; "
    "spoken text: \"La la la, sing a simple melody for me. "
    "Hold each note, and let the music rise and fall.\""
)
DEFECT_ID = "v3.1.1-default-quantize-postprocess-nameerror"


def _display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def audio_fixture_info(path: str | Path | None = None) -> dict:
    target = Path(path) if path is not None else DEFAULT_FIXTURE
    if not target.is_file():
        raise FileNotFoundError(f"找不到本地端到端音频样本：{target}；历史样本不随 v3.2.0 分发，请通过 --audio 提供有权使用的本地文件")
    with wave.open(str(target), "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        rate = handle.getframerate()
        frames = handle.getnframes()
    duration_s = round(frames / float(rate), 6) if rate else None
    return {
        "path": _display_path(target),
        "bytes": target.stat().st_size,
        "sha256": sha256_file(target),
        "origin": FIXTURE_ORIGIN,
        "format": {
            "container": "WAV",
            "channels": channels,
            "sample_width_bytes": width,
            "sample_rate_hz": rate,
            "frames": frames,
            "duration_s": duration_s,
        },
    }


def summarize_e2e_runs(runs: list[dict]) -> dict:
    durations = sorted(float(run["elapsed_ms"]) for run in runs if run.get("elapsed_ms") is not None)
    if not durations:
        return {"run_count": 0, "median_ms": None, "min_ms": None, "max_ms": None}
    return {
        "run_count": len(durations),
        "median_ms": round(statistics.median(durations), 3),
        "min_ms": round(min(durations), 3),
        "max_ms": round(max(durations), 3),
    }


def probe_default_quantize_defect(audio_path: str | Path | None = None) -> dict:
    """在原始短音频上直接跑真实 SwiftF0 转写 + 默认参数，记录 NameError 证据。

    只调用转写层，不跑 Demucs，几秒内可重复复现；用于把 v3.1.1 既有缺陷与
    端到端基线一起版本化记录，不修改产品代码。
    """
    from vocal2midi.core import transcription

    audio = Path(audio_path).resolve() if audio_path is not None else DEFAULT_FIXTURE.resolve()
    work = Path(tempfile.mkdtemp(prefix="v2m-defect-probe-"))
    result = {
        "audio": _display_path(audio),
        "params": {"quantize": "off", "note": "TranscriptionParams() 产品默认值"},
        "reproduced": False,
        "exception_type": None,
        "exception_message": None,
        "traceback": None,
        "events": None,
        "out_midi_bytes": None,
    }
    try:
        params = transcription.TranscriptionParams()
        result["params"]["quantize"] = params.quantize
        out_mid = work / "defect_probe_vocals.mid"
        midi_path, events = transcription.transcribe_file(audio, out_mid, params)
        result["events"] = len(events)
        result["out_midi_bytes"] = Path(midi_path).stat().st_size if Path(midi_path).exists() else None
    except Exception as exc:  # noqa: BLE001 - 缺陷探针要把异常类型与调用栈作为证据
        result["reproduced"] = True
        result["exception_type"] = type(exc).__name__
        result["exception_message"] = str(exc)
        text = traceback.format_exc()
        root_text = str(ROOT)
        text = text.replace(root_text + "\\", "<repo>\\").replace(root_text, "<repo>")
        text = text.replace(str(ROOT.parent), "<repo-parent>")
        result["traceback"] = text.strip()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return result


def _known_defect_entry(audio: str | Path | None) -> dict:
    return {
        "id": DEFECT_ID,
        "status": "open-existing-defect-recorded-not-fixed-in-ticket-01",
        "summary": (
            "v3.1.1 在默认 quantize='off' 且 SwiftF0 检出非空音符时，"
            "_apply_post_processing 的提前返回分支引用未定义变量 b，抛 NameError: name 'b' is not defined。"
        ),
        "location": "src/vocal2midi/core/transcription.py:279 (_apply_post_processing, quantize='off' 分支)",
        "conditions": [
            "SwiftF0 经置信度与最短时长过滤后至少留下一个音符（events 非空）",
            "TranscriptionParams.quantize == 'off'（产品默认值）",
        ],
        "why_e2e_uses_quantize_1_16": (
            "显式传合法的 quantize='1/16' 会走量化分支，不进入抛 NameError 的提前返回；"
            "端到端基线因此能完整运行真实 htdemucs_ft 分离 + 真实 SwiftF0 转写 + 真实 MIDI/CSV 写出，"
            "得到可用于 5% 中位回退判断的成功耗时。该选择已由 lead 同意，并原样记录在 conversion.params。"
        ),
        "disposition": (
            "既有缺陷，仅记录与复现，留待单独确认/修复；工单 01 不修改产品代码、不扩围。"
        ),
        "reproduce_function": "benchmarks.e2e.probe_default_quantize_defect",
        "reproduction_result": probe_default_quantize_defect(audio),
    }


def run_e2e_scenario(
    *,
    audio_path: str | Path | None = None,
    runs: int = 5,
    model: str = DEFAULT_MODEL,
    device: str = DEFAULT_DEVICE,
    params_overrides: dict | None = None,
    work_root: str | Path | None = None,
    progress=None,
) -> dict:
    """同音频、同参数、同设备重复完整批次转换并保存每次原始耗时与产物摘要。"""
    from vocal2midi.core import separation
    from vocal2midi.core.batch import BatchOptions, PipelineDeps, run_batch
    from vocal2midi.core.queue import QueueItem, TrackStatus
    from vocal2midi.core.transcription import TranscriptionParams

    if int(runs) <= 0:
        raise ValueError("runs 必须为正整数")
    audio = Path(audio_path).resolve() if audio_path is not None else DEFAULT_FIXTURE.resolve()
    fixture = audio_fixture_info(audio)
    overrides = dict(DEFAULT_PARAMS_OVERRIDES if params_overrides is None else params_overrides)
    params = TranscriptionParams.from_mapping(overrides)
    resolved_device = separation.resolve_device(device)

    base = Path(work_root) if work_root is not None else Path(tempfile.gettempdir())
    base.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="v2m-bench-e2e-", dir=str(base)))
    run_records: list[dict] = []
    try:
        for index in range(int(runs)):
            run_out = root / f"run-{index}"
            item = QueueItem(path=str(audio))
            options = BatchOptions(
                out_dir=run_out,
                model=model,
                device=device,
                overwrite=False,
                write_csv=True,
                params=params,
                vocals_only=False,
            )
            started_at = utc_now()
            t0 = time.perf_counter()
            error: str | None = None
            result = None
            try:
                result = run_batch([item], options, deps=PipelineDeps())
            except Exception as exc:  # noqa: BLE001 - 单次失败如实记进原始样本
                error = f"{type(exc).__name__}: {exc}"
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            products: dict[str, dict | None] = {}
            for key, attr in (("vocals", "vocals_path"), ("midi", "midi_path"), ("csv", "csv_path")):
                value = getattr(item, attr, "")
                path = Path(value) if value else None
                if path is not None and path.is_file():
                    products[key] = {"bytes": path.stat().st_size, "sha256": sha256_file(path)}
                else:
                    products[key] = None

            failed_reason = ""
            if result is not None and result.failed:
                failed_reason = result.failed[0].reason
            if item.error:
                failed_reason = item.error
            exception_error = error
            error_text = exception_error if exception_error is not None else failed_reason
            ok = bool(
                exception_error is None
                and result is not None
                and result.ok_count == 1
                and result.failed_count == 0
                and result.cancelled is False
                and item.track_status is TrackStatus.DONE
                and products["midi"] is not None
                and products["csv"] is not None
            )
            record = {
                "index": index,
                "started_at": started_at,
                "elapsed_ms": round(elapsed_ms, 3),
                "result_elapsed_ms": round(result.elapsed_s * 1000.0, 3) if result is not None else None,
                "ok": ok,
                "ok_count": result.ok_count if result is not None else 0,
                "failed_count": result.failed_count if result is not None else 0,
                "cancelled": bool(result.cancelled) if result is not None else False,
                "item_status": item.track_status.value,
                "error": error_text,
                "products": products,
            }
            run_records.append(record)
            if progress is not None:
                progress(record)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    conversion = {
        "model": model,
        "device_requested": device,
        "device_resolved": resolved_device,
        "write_csv": True,
        "overwrite": False,
        "vocals_only": False,
        "params": params.as_mapping(),
        "params_overrides": overrides,
        "pipeline": "run_batch + PipelineDeps (real separation + real SwiftF0 transcription + real MIDI/CSV writes)",
    }
    return {
        "fixture": fixture,
        "conversion": conversion,
        "runs": run_records,
        "summary": summarize_e2e_runs(run_records),
        "known_defects": [_known_defect_entry(audio)],
    }
