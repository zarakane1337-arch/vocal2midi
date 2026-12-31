# v3.2.1 纯 CPU 版最终发布验收记录

## 发布结论

v3.2.1 定位为 **Windows x64 纯 CPU 正式版**。由于实测重复矩阵表明 CUDA 对 CPU 并无性能优势（约慢 3.4～5.1 倍）且输出不字节等价，v3.2.1 已**正式舍弃 CUDA 版本**，从 C++ 引擎、Qt 界面、CMake 与打包脚本中移除全部 CUDA 路径；同时清理了仓库中失效的旧 Python 测试/基准（`tests/`、`benchmarks/`）及冗余构建缓存，并使用 Inno Setup 6.7.3 构建了带 VC++ 运行库自动检查与官方下载安装能力的 `setup.exe`。

## 版本收口与清理

- **版本号统一为 `3.2.1`**：`CMakeLists.txt`、`README.md`、`CHANGELOG.md`、`native/gui/main.cpp`、`native/packaging/native.iss`、`build_source.py`、`build_review_bundle.py`、`THIRD-PARTY-NOTICES.txt`、`docs/release-notes/v3.2.1*.md`。
- **舍弃 CUDA 路径**：
  - `native/src/provider.hpp`、`main.cpp`、`pitch.cpp`、`umxl.cpp`、`umxl.hpp`、`demucs.cpp`、`demucs.hpp`、`v2m.hpp` 移除 CUDA provider 初始化与回退代码，仅支持 CPU 推理（传入非 `cpu` 的 `--device` 明确退出 `1`）。
  - `native/gui/main.cpp` 移除推理设备下拉框。
  - `native/cmake/Ort.cmake` 移除 `V2M_CUDA_RUNTIME_DIR` 与 CUDA 候选路径。
  - 删除 `native/packaging/prepare_cuda_runtime.py`、`native/docs/cuda.md`、`docs/release-acceptance-v3.2.1-cuda.md` 与 `docs/summary/`。
- **清理失效仓库资产**：删除已因 `src/vocal2midi/` 移除而全部失效的 `tests/`、`benchmarks/`，清理空的 `src/`、`data/`、`.worktrees/` 以及旧临时构建与 CUDA wheel 缓存（保留 `out/`、`presentation/`、`.scratch/`、Qt/ORT SDK 缓存与第三方审查材料）。

## 构建与核心测试

构建目录：`build/v3.2.1-build`（无 Python PATH，`-DV2M_BUILD_DESKTOP=ON -DBUILD_TESTING=ON -DV2M_ENABLE_PYTHON_TESTS=OFF`）。

```text
cmake configure: 0
cmake build:     0 (零警告)
CTest:           9/9 passed, exit 0
```

通过项目：`umxl_checks`、`provider_report`、`silent_inference`、`segment_checks`、`pcm_checks`、`split_checks`、`options_checks`、`desktop_smoke`、`desktop_queue`。

## 发布资产与 SHA-256（`build/v3.2.1-release/`）

由 `native/packaging/build_review_bundle.py`、`build_source.py` 与 Inno Setup 6.7.3（`native/packaging/native.iss`）组装并校验：

| 文件 | 大小 (字节) | SHA-256 |
|---|---:|---|
| `VOCAL2MIDI-v3.2.1-UMXL-Windows-x64-setup.exe` | 140,809,340 | `207952772d14b4f1a13a50cd43242e61fb375d060f20eb296e01cc849b04ddae` |
| `VOCAL2MIDI-v3.2.1-UMXL-Windows-x64-audio-portable.zip` | 148,149,599 | `33939746cfdbdc5535f6acc97bc553fe6777715f12d3ca66af347c81e638021d` |
| `VOCAL2MIDI-v3.2.1-UMXL-third-party-sources.zip` | 307,493,134 | `4413a6fe9861f1fe5ca15d5a5d8a3307e554ff54c5d59d8b6f631d60c5c0af03` |
| `VOCAL2MIDI-v3.2.1-UMXL-source.zip` | 165,192 | `f806666d447aa9c3eb298fd9400a5328e65433a4e4f4170dfb2d1ad8d3e4108e` |

关键运行文件（`build/v3.2.1-release/portable/`）SHA-256：

| 文件 | SHA-256 |
|---|---|
| `VOCAL2MIDI.exe` | `4DF21534BA39721C35F0F6A31BCF703E66F16D449750883F7E409AE143BE8AE2` |
| `vocal2midi_native.exe` | `7393885C2AF150FF5F3177537FF2654C360B13A5997F9A37A375D3F9B619C59D` |
| `onnxruntime.dll` | `AA7737CC5C987286F09F6F12304FA786EA697B11B4CA7AB59A027FF4CE343A9C` |
| `ffmpeg.exe` | `3A3E43EE02DCB524FD500C8B7AF3E915D7E0FA9C06A331C4001C51829BB7075F` |
| `models/swiftf0.onnx` | `6385E8C2EBC3872E82C9FF5946228DE44CD3BE77A750EA53698B7DBFE94B0A22` |
| `models/umxl-vocals-core.onnx` | `9F260589163B2417225FD02D56610A35851D3F99B30DDF8AF007E475F18969B6` |

## 便携负载与安装器核验

- **Payload 纯净度**：递归扫描 `build/v3.2.1-release/portable/` 无 Python、`site-packages`、`.py`、requirements、PyTorch、Demucs、CUDA、cuBLAS、cuDNN 或 TensorRT 文件（`PAYLOAD_CLEAN`）。
- **隔离 PATH 实测**（仅 `C:\Windows\System32;C:\Windows`）：
  - `VOCAL2MIDI.exe --ui-smoke -platform offscreen` 退出 `0`；
  - `VOCAL2MIDI.exe --queue-smoke -platform offscreen` 退出 `0`；
  - `vocal2midi_native.exe --providers` 退出 `0`，报告 `AzureExecutionProvider, CPUExecutionProvider`；
  - `vocal2midi_native.exe ... --device cuda` 明确退出 `1`（`This CPU-only build only supports --device cpu`）；
  - `vocal2midi_native.exe --umxl ... build/gpu-cpu-compare-input.wav ... --device cpu` 退出 `0`，产出 475 音符，MIDI / CSV / WAV 与 SPEC-002 基线逐字节一致。
- **安装器环境检查与自动下载（`native/packaging/native.iss`）**：
  - 安装前校验 `HKLM64\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64`（`Installed=1` 且版本 `>=14.30`）及 `{sys}` 下的 `msvcp140.dll`、`msvcp140_1.dll`、`vcruntime140.dll`、`vcruntime140_1.dll`；
  - 缺失或过旧时弹窗确认，通过 Inno Setup 6 `TDownloadWizardPage` 带进度条从微软官方地址 `https://aka.ms/vs/17/release/vc_redist.x64.exe` 下载，并以 `ShellExec('runas', ..., '/install /passive /norestart')` 触发 UAC 提权安装，兼容 `0` / `3010`（需重启）/ `1638` 返回码并在安装后复检；
  - 提供可选桌面快捷方式与安装完成后立即启动选项。

## 发布前待维护者确认动作

- 独立干净 Windows 机器实测未执行（维护者已明确接受此限制）。
- 当前工作树改动尚未执行 `git commit`、`git tag`、`git push` 或 GitHub Release 上传；经维护者确认后即可提交并上传 `build/v3.2.1-release/` 中的全部 4 个发布资产及 `RELEASE-ASSET-SHA256.txt`。
- `git diff --check` 退出 `0`，无空白错误。
