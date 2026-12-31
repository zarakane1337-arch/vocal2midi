# 原生命令行：开发、模型导出和诊断

这是桌面程序的配套命令行引擎。仅运行桌面包不需要安装 Python。

### 构建与准备模型

从仓库根目录执行。需要 Windows x64、CMake 3.21 或更新版本、能构建 Windows x64 程序的 C++17 编译器。以下示例使用 PATH 中的 MinGW-w64 `g++` 和 `mingw32-make`：

1. 准备本地 ONNX Runtime 1.31.0 Windows x64 CPU DLL（及匹配的 C API 头文件）与有权使用的本地 `swiftf0.onnx`。默认构建与运行原生 CLI **不需要 Python 或 `.venv`**。

   ```powershell
   $ortDll = "C:\path\to\onnxruntime.dll"
   $ortInclude = "C:\path\to\ort\include"   # 离线构建或无缓存时显式传入
   $swift = "C:\path\to\swiftf0.onnx"
   ```

   如需运行可选的 Python 辅助测试（`-DV2M_ENABLE_PYTHON_TESTS=ON`）或模型导出脚本，才需要按 [Python 辅助工具依赖边界](../../docs/python-tools.md) 显式准备对应可选清单。

2. 配置并构建 CLI。通过 `-DV2M_ORT_DLL` 传入匹配的 Windows x64 CPU DLL；CMake 会在未传 `-DV2M_ORT_INCLUDE` 时下载或复用缓存的 1.31.0 C API 头文件并核对 SHA-256，离线且无缓存时显式传入 `-DV2M_ORT_INCLUDE`。

   ```powershell
   cmake -S native -B .cache/native-build -G "MinGW Makefiles" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF "-DV2M_ORT_DLL=$ortDll" "-DV2M_ORT_INCLUDE=$ortInclude"
   cmake --build .cache/native-build --parallel
   $cli = ".\.cache\native-build\vocal2midi_native.exe"
   ```

   CMake 会把 `onnxruntime.dll` 复制到 exe 同目录。运行时需要 DLL 和显式传入的本地 ONNX 文件，不需要 Python、PyTorch 或 ffmpeg，也不会下载模型。

3. **仅混音模式需要**准备 UMX-L ONNX（默认），见 [模型导出及许可](umxl-model.md)。可选的研究兼容路径另行导出 HTDemucs 人声 ONNX。开发侧需 Python、Demucs、PyTorch 和 `onnx`（参考组合与离线准备见[原生分离技术说明](separation.md)）。导出使用现有 Python 默认 `htdemucs_ft` 的人声子模型 checkpoint `04573f0d-f3cf25b2.th`，不是整个微调模型组；脚本默认在 `~/.cache/torch/hub/checkpoints/` 查找，也可加 `--checkpoint` 指向可信的本地文件。CLI 不直接加载 `.th`，普通 `htdemucs` 和 `mdx_extra_q` 权重也不是这个导出工件的替代品。

   ```powershell
   $demucs = ".\.cache\native-models\htdemucs-vocals.onnx"
   .\.venv\Scripts\python.exe native/tools/export_demucs.py $demucs
   ```

### 转写人声轨或混音

将示例中的 WAV 路径替换为有权处理的本地文件。两种模式均支持 RIFF/WAVE PCM 16 / 24 / 32 位与 IEEE float32；CLI 不直接解码 MP3 或 FLAC。指定的输出目录必须不存在，父目录必须已存在。为了不覆盖旧结果，重跑时请选新目录。

```powershell
# 已有人声轨：跳过分离，自动转为 16 kHz 单声道后转写。
& $cli $swift "C:\path\to\vocals.wav" ".cache\native-vocals-out"

# 默认推荐的原生 UMX-L 混音分离（44.1 kHz 单/双声道 WAV）
$umxl = "C:/path/to/umxl-vocals-core.onnx"
& $cli --umxl $umxl $swift "C:\path\to\mix.wav" ".cache\native-umxl-out"

# 兼容旧 CLI：--mix 未指定后端仍使用 Demucs，避免误解旧脚本的模型。
& $cli --mix $demucs $swift "C:\path\to\mix.wav" ".cache\native-demucs-out" --backend demucs

```

成功时纯人声及两种混音后端都在新目录写 `vocals.mid` 和 `vocals_notes.csv`；混音后端另写 44.1 kHz 立体声 PCM16 `vocals.wav`。未检测到音符时返回退出码 `3` 且不写文件。默认不写 pitch bend；需要保留检测到的滑音时传入 `--bend-range 2`。常用选项还有 `--transpose -2`、`--quantize 16`、`--tempo 120`、`--fmin 70 --fmax 900` 与 `--device cpu`。

用 `vocal2midi_native.exe --providers` 可在不加载模型的情况下查看随旁运行时实际提供的 ONNX Runtime execution providers。当前版本为纯 CPU 构建（已移除 CUDA 路径），仅支持 CPU 推理；传入非 `cpu` 的 `--device` 参数会直接报错。

**混音模式的限制**：UMX-L 使用整曲双向上下文，最大10分钟、受可用内存限制，输入≤2048采样不支持；不截断。推荐入口 --umxl，或 --mix ... --backend umxl；可加 --umxl-threads 1..16（默认按硬件最多16）。旧 Demucs 模式 `--mix` 不施加 Python 默认的随机位移；严格数值对拍尚未通过。不能把 CLI 能产出文件等同于分离质量与性能已经完成验收。日常转换可使用 Qt 原生桌面；也可将已有的本地人声 WAV 直接交给 CLI，跳过分离。[分离方案、对拍结果和已知问题](separation.md)
