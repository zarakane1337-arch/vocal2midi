# 原生命令行：开发、模型导出和诊断

这是桌面程序的配套命令行引擎。仅运行桌面包不需要安装 Python。

### 构建与准备模型

从仓库根目录执行。需要 Windows x64、CMake 3.21 或更新版本、能构建 Windows x64 程序的 C++17 编译器。以下示例使用 PATH 中的 MinGW-w64 `g++` 和 `mingw32-make`：

1. 准备 ONNX Runtime CPU DLL 和 SwiftF0 模型。示例从 `.venv` 读取；若没有该环境，先执行 `py -3.12 -m venv .venv`。已有对应版本的包时可跳过安装。

   ```powershell
   .\.venv\Scripts\python.exe -m pip install "onnxruntime==1.31.0" "swift-f0==0.3.0"
   $swift = ".\.venv\Lib\site-packages\swift_f0\model.onnx"
   ```

2. 配置并构建 CLI。默认使用上述环境的 `onnxruntime.dll`；CMake 会下载或复用缓存的 1.31.0 C API 头文件并核对 SHA-256。离线且没有缓存时，配置时传入 `-DV2M_ORT_INCLUDE=<匹配版本的 C API 头文件目录>`；DLL 在别处时传 `-DV2M_ORT_DLL=<DLL 路径>`。保持头文件与 Windows x64 CPU DLL 版本匹配。

   ```powershell
   cmake -S native -B .cache/native-build -G "MinGW Makefiles" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF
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

成功时纯人声及两种混音后端都在新目录写 `vocals.mid` 和 `vocals_notes.csv`；混音后端另写 44.1 kHz 立体声 PCM16 `vocals.wav`。未检测到音符时返回退出码 `3` 且不写文件。默认不写 pitch bend；需要保留检测到的滑音时传入 `--bend-range 2`。常用选项还有 `--transpose -2`、`--quantize 16`、`--tempo 120`、`--fmin 70 --fmax 900`，及 `--device cpu|cuda|auto`。

**混音模式的限制**：UMX-L 使用整曲双向上下文，最大10分钟、受可用内存限制，输入≤2048采样不支持；不截断。推荐入口 --umxl，或 --mix ... --backend umxl；可加 --umxl-threads 1..16（默认按硬件最多16）。旧 Demucs 模式 `--mix` 不施加 Python 默认的随机位移；严格数值对拍尚未通过。不能把 CLI 能产出文件等同于分离质量与性能已经完成验收。日常转换可使用 Qt 原生桌面；也可将已有的本地人声 WAV 直接交给 CLI，跳过分离。[分离方案、对拍结果和已知问题](separation.md)
