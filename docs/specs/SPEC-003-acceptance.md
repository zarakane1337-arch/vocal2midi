# SPEC-003 验收记录：CPU/CUDA 对照与失败回退

## 1. 固定环境与证据位置

- 平台：Windows x64，本机 NVIDIA CUDA 运行时可用。
- CPU 可执行文件：`build/native-cpu-qt-fix/native/vocal2midi_native.exe`。
- CUDA 可执行文件：`build/native-cuda-rc/native/vocal2midi_native.exe`。
- SwiftF0 与 UMX-L 模型：便携构建目录下的本地 `models/swiftf0.onnx` 与
  `models/umxl-vocals-core.onnx`。
- 输入素材：`C:\Users\zarak\v2m-gpu-evidence-20261226-104339\wav\track01.wav`
  ～ `track03.wav`，3 首本地授权 WAV。每首 CPU/CUDA 各重复 2 次，固定
  `--umxl ... --device cpu|cuda` 参数和独立的新输出目录。
- 原始证据目录：
  [`.cache/spec003-evidence`](C:\Users\zarak\Desktop\vocal2midi\.cache\spec003-evidence)
  - `matrix.csv` / `matrix.json`：12 次运行的设备、退出状态、耗时、峰值工作集、
    音符数与产物哈希
  - `comparison-summary.csv`：每首音频 CPU/CUDA 汇总及 PCM 差异
  - `trackNN-{cpu,cuda}-rN.log.stdout.txt/.stderr.txt`：逐次原始日志
  - `providers-cpu.log`、`providers-cuda.log`：provider 报告
  - `strict-cuda-missing-provider.log`、`auto-fallback.log`、
    `strict-cuda-cpu-dll-*.log`：故障注入原始日志

## 2. Provider 实测

| 运行时目录 | `--providers` 输出 | 结论 |
|---|---|---|
| CPU | `AzureExecutionProvider, CPUExecutionProvider` | 没有 CUDA provider |
| CUDA | `TensorrtExecutionProvider, CUDAExecutionProvider, CPUExecutionProvider` | CUDA provider 可用 |

## 3. AC-1/AC-2：重复对照矩阵

下表为每首 2 次运行的平均耗时；峰值工作集为 12 次运行中单次轮询到的最大值。
每次运行均退出 `0`，每次均生成非空 MIDI、CSV 和 44.1 kHz PCM16 WAV。

| 素材 | CPU 秒（平均） | CUDA 秒（平均） | CPU 音符 | CUDA 音符 | CPU 峰值工作集 | CUDA 峰值工作集 | PCM 最大绝对差 (LSB) | PCM RMS (LSB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| track01 | 4.860 | 19.705 | 474 | 479 | 1,531,269,120 | 1,488,392,192 | 32 | 1.8197 |
| track02 | 3.837 | 17.965 | 307 | 305 | 1,154,220,032 | 1,160,830,976 | 4 | 0.4286 |
| track03 | 5.598 | 19.128 | 721 | 723 | 1,692,229,632 | 1,670,430,720 | 19 | 0.8650 |

峰值工作集是进程 Working Set 轮询的近似值，不是 GPU 显存峰值；本机没有把
GPU 显存监控结果伪装成进程内存数据。

每首的 MIDI/CSV/WAV SHA-256 均已写入 `comparison-summary.csv`。关键结论是：
CUDA 三首均比 CPU 慢约 3.4～5.1 倍，CPU/CUDA 的 MIDI、CSV、WAV 哈希均不同，
但 PCM 差异处于上表的可量化范围；这不是字节等价证据，也不能作为 GPU 加速宣传。

## 4. AC-3：严格 CUDA 失败

### provider 缺失

使用 CPU 运行时目录执行严格 CUDA：

```text
--device cuda
Conversion failed: CUDA execution provider is not installed; available providers: AzureExecutionProvider, CPUExecutionProvider
退出状态：1
```

### CUDA DLL 缺失/不匹配

复制 CUDA 构建 EXE，但只放入 CPU `onnxruntime.dll` 的隔离目录：

```text
--providers -> AzureExecutionProvider, CPUExecutionProvider
--device cuda
Conversion failed: CUDA execution provider is not installed; available providers: AzureExecutionProvider, CPUExecutionProvider
退出状态：1
```

严格模式没有静默改用 CPU。

## 5. AC-4：`auto` 回退

在同一个无 CUDA provider 的 CPU 运行时目录执行 `--device auto`：

```text
stage:CUDA unavailable; CUDA execution provider is not installed; available providers: AzureExecutionProvider, CPUExecutionProvider; using CPU
samples=3670400 frames=14337 notes=474
stage:export
退出状态：0
```

日志先记录 provider 缺失原因，再回退 CPU 并完成转换；输出目录中生成完整 MIDI、
CSV 和 WAV。

## 6. AC-5：CPU 隔离

- CPU 运行目录的 provider 报告只有 `AzureExecutionProvider, CPUExecutionProvider`。
- `build/native-cpu-qt-fix/native` 中没有 `onnxruntime_providers_cuda.dll`、
  cuBLAS 或 cuDNN DLL。
- 上述 6 次 CPU 转换均成功，且不依赖 CUDA DLL。

## 7. AC-6：发布决策

本次 3 首 × 2 次重复证据支持以下决策：

1. **不把 CUDA 作为 v3.2.1 默认加速路径发布**：CUDA 平均耗时明显高于 CPU，
   没有达到“加速”证据门槛。
2. **不宣称 CPU/CUDA 字节等价**：三首素材的 MIDI、CSV、WAV SHA-256 均不同，
   PCM 最大绝对差为 4～32 LSB。
3. **保留显式 CUDA 实验入口**：provider 可用时严格 CUDA 能完成 6 次转换；
   provider/DLL 缺失时严格模式明确失败，`auto` 明确记录原因后回退 CPU。
4. **v3.2.0 CPU 包保持不带 CUDA runtime**；CUDA runtime、许可证和体积边界
   应在未来单独的发布任务中重新审查。

本规格完成的是验收记录和发布决策，不为后续版本预设未确认的速度、音符偏差或
PCM 误差阈值。
