# SPEC-002 验收记录：原生桌面与 CLI 功能边界

## 验收环境与固定材料

- 平台：Windows x64；构建目录：`build/native-umxl-rc`。
- 配置：Release、`V2M_BUILD_DESKTOP=ON`、`BUILD_TESTING=ON`、
  `V2M_ENABLE_PYTHON_TESTS=OFF`。
- 构建命令：

  ```powershell
  cmake -S . -B build/native-umxl-rc `
    -DV2M_ORT_DLL="$PWD/build/native-umxl-rc/native/onnxruntime.dll" `
    -DV2M_ORT_INCLUDE="$PWD/.cache/native-ort/include" `
    -DV2M_BUILD_DESKTOP=ON -DBUILD_TESTING=ON -DV2M_ENABLE_PYTHON_TESTS=OFF
  cmake --build build/native-umxl-rc --parallel
  ```

- 构建结果：退出状态 `0`；CLI SHA-256
  `8C307209856B6075577028D3C7025FFEF69A6378BD767ED09B1BFB7B8FA530CA`；
  GUI SHA-256 `A565F468EFF836DC1C0DE9BA4F965FC00F8C26382F67C31E4EAE93C78CD155A3`。
- 回归输入：`build/gpu-cpu-compare-input.wav`，本地 WAV，44.1 kHz、立体声、
  PCM16（由 FFmpeg 流信息确认）。这是仓库内已有、获授权用于回归的本地音频，
  未联网下载音频或模型。
- 模型：便携构建中已审查的本地
  `build/native-umxl-installer-3.2.0/portable/VOCAL2MIDI-3.2.0-UMXL/models/`
  下的 `swiftf0.onnx` 与 `umxl-vocals-core.onnx`。

## AC-1：桌面启动与 smoke

命令：

```powershell
ctest --test-dir build/native-umxl-rc --output-on-failure
```

结果：8/8 通过（退出状态 `0`），其中 `desktop_smoke` 与 `desktop_queue`
均通过。`desktop_smoke` 使用 Qt offscreen 启动原生 Qt GUI；没有启动 Python
解释器。

## AC-2：队列、取消/重试、失败隔离、设置持久化

- `desktop_queue` 通过：覆盖队列重排、设置写入/重新打开后的读取、缺失
  FFmpeg 失败项、失败项重试和移除；测试过程不会发布伪造输出。
- 取消路径使用 GUI 的同一 `Runner` 入口执行：

  ```text
  VOCAL2MIDI.exe --batch-check ffmpeg.exe swiftf0.onnx - <input.wav> <out> cancel
  result=cancelled 已取消
  ```

  退出输出为 `result=cancelled 已取消`，取消后没有发布结果目录。
- `Runner` 的失败项隔离和发布保护由 `desktop_queue` 及
  `native/gui/runner.cpp` 的临时目录、非覆盖重命名路径共同验证。

## AC-3：纯人声与 UMX-L 混音

使用当前构建的 `vocal2midi_native.exe`，均显式指定 `--device cpu`（未把本项
当作 SPEC-003 的 GPU 验收）：

```powershell
vocal2midi_native.exe swiftf0.onnx input.wav .cache/spec002-current/pure
vocal2midi_native.exe --umxl umxl-vocals-core.onnx swiftf0.onnx input.wav \
  .cache/spec002-current/mix --device cpu
```

两条命令退出状态均为 `0`。纯人声输出 `samples=3670400 frames=14337 notes=330`；
UMX-L 输出 `samples=3670400 frames=14337 notes=475`，并记录了
`stage:UMXL STFT/session/inference/Wiener/inverse STFT`。

## AC-4：MIDI、CSV、混音 WAV 产物

输出目录：`.cache/spec002-current/pure` 与 `.cache/spec002-current/mix`。

| 模式 | 文件 | 大小 | SHA-256 |
|---|---|---:|---|
| 纯人声 | `vocals_notes.csv` | 11653 | `4BABF02221C31958B8BD102D11162CD3ED8A4DD728D99A0A95C2749AB1AFF0B8` |
| 纯人声 | `vocals.mid` | 3038 | `C21D88EC56C4EFF083DB80120786079595FA1AF291E16A382CFE77C5C7076A7B` |
| UMX-L 混音 | `vocals_notes.csv` | 16682 | `31E05111038BFC71ED2F17E8EAE254E2A8C3987FC5777D2B7FDD89960283B872` |
| UMX-L 混音 | `vocals.mid` | 4309 | `9280DFC4F60B094B0230F9355B839989670835B332A6CB98627F2AE62F7388BF` |
| UMX-L 混音 | `vocals.wav` | 40466204 | `5EB33CE4BD29C0F850EF431E1144F14B0E4E1FA265431661018368BFAA442479` |

表中每个文件均为非空普通文件；混音模式同时写出 44.1 kHz 立体声 PCM16
`vocals.wav`。

## AC-5：原生入口不拉起 Python/pip/自动下载

- `native/src/main.cpp`、`native/gui/runner.cpp` 的运行链只调用原生 CLI、
  Qt `QProcess` 和用户显式选择的本地 FFmpeg；不包含 Python、pip 或下载调用。
- `ctest` 本次以 `V2M_ENABLE_PYTHON_TESTS=OFF` 运行，8 个原生测试全部通过。
- `--providers` 实测退出状态 `0`，报告 `AzureExecutionProvider,
  CPUExecutionProvider`；该查询不加载转写模型。运行期间未执行 Python/pip，
  模型和输入均来自上述本地路径。

## 范围边界

本记录证明 SPEC-002 的功能边界，不证明 SPEC-003 的 CPU/CUDA 数值对照、CUDA
缺失时的严格失败/auto 回退，也不证明独立干净 Windows 安装认证；这些仍由后续
规格负责。
