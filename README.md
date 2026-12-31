# VOCAL2MIDI 3.2.1 · Windows x64 原生桌面版

把有权处理的本地录音转成单声部人声 MIDI。输入可以是混音，也可以是已分离的人声。当前桌面入口是 **VOCAL2MIDI.exe（Qt 6 / C++17）**；它调用随包 FFmpeg 解码、ONNX Runtime CPU 推理，不需要 Python、pip 或 PyTorch。v3.2.1 为 Windows x64 纯 CPU 版（已舍弃 CUDA 版本），提供便携包与 `setup.exe` 安装器；安装器会自动检测 Microsoft Visual C++ v14 x64 运行库，缺少或过旧时提示并从微软官方地址自动下载安装。新版便携与安装器均使用自编译的精简 LGPL FFmpeg 9.0.3，配对第三方对应源码与许可通知。

## 源码发布与本地模型

本项目源码沿用 MIT 许可证，项目定位为个人使用、非商业研究与学习；第三方模型及依赖的许可另行适用。

如从源码构建，必须自行准备与工程匹配且有权使用的 SwiftF0 ONNX、UMX-L 人声频谱 ONNX 及本地 FFmpeg。默认混音后端是完整原生 UMX-L（C++ STFT／ONNX Runtime／C++ 残差 Wiener 与 iSTFT）；选择纯人声模式不需要任何分离模型。Demucs 仅作显式选择的研究兼容后端，用户须自行提供有权使用的本地 alt2 ONNX；新包不包含 Demucs 权重。启动界面后可分别定位模型与解码器。UMX-L 权重及转换图适用 CC BY-NC-SA 4.0，与自有 MIT 代码许可独立，详见[模型署名与许可](native/docs/umxl-model.md)。程序没有模型或运行时自动下载行为。发布源码不代表有权再分发上游模型权重。安装或使用当前 CPU ORT 构建前需要 Windows 10/11 x64 与当前 Microsoft Visual C++ v14 x64 Redistributable（[微软官方说明](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist)）。

新版 Windows x64 便携审查包包含现成依赖（不附 Demucs），并准备了配对的精确第三方对应源码（Qt/MSYS2 历史包、精简 FFmpeg）和应用源码 ZIP；公开时必须一同提供。源码候选本身不包含第三方编译后二进制、任何模型或音频。详见[打包说明](native/packaging/README.md)、[对应源码检查](docs/release-notes/v3.2.1-third-party-sources.md)、[再分发审查](docs/release-notes/v3.2.1-redistribution-audit.md)。

## 开始转换（本地验收包）

> **当前入口声明**：本版本只支持 Qt/C++ 原生桌面程序和原生 CLI。Python、
> `pythonw`、PySide6、pip 和旧 Python 应用不属于当前用户安装或运行步骤；模型导出、
> 打包和显式辅助测试的 Python 工具见 [Python 辅助工具依赖边界](docs/python-tools.md)。

1. 使用完整便携目录，或安装 Windows x64 本地候选安装包，然后打开 `VOCAL2MIDI.exe`。便携目录中的 DLL、models、plugins 和工作程序不能单独移走。
2. 在「模型与参数」选「混音：先分离人声」或「纯人声：跳过分离」。UMX-L 为默认混音后端，随本地包提供；Demucs 可在下拉框显式切换并填合法本地路径，无模型不会偷偷切换。旧原生 Demucs 路径配置单独保留，默认选 UMX-L；SwiftF0 设置及队列状态不变。输出默认在系统音乐目录的 VOCAL2MIDI 子目录，可自行更改。
3. 将 MP3、FLAC、WAV、M4A、AAC、OGG、OPUS 或 WMA 拖进「转换队列」，按需调整顺序，点「开始队列」。窗口显示解码、UMX-L STFT/模型/Wiener/iSTFT（Demucs 模式为分离窗口数）、转写和导出阶段；仅接受受支持的本地音频容器，不跟随播放列表；解码错误会终止该曲目。失败项不阻塞下一首；双击失败项看原因。
4. 完成后双击条目打开目录。`vocals.mid` 可拖入 DAW；`vocals_notes.csv` 记录起止、时长、音高、力度及起始弯音；混音模式另有 `vocals.wav`。无音符时不生成假结果，不补写缺失音符。

只允许一个交互式窗口，防止多个实例覆盖持久化队列。队列与参数按 Windows 用户保存，重启后能恢复顺序与状态。上次被中断的处理项回到待处理。可以取消并停队、重试失败项，也可选中条目重新转换。每次成功才一次性发布新目录，重名自动编号，不覆盖旧输出。此版本不会自动复用先前的人声轨；若要跳过重复分离，可将已有的 vocals.wav 作为纯人声输入。

## 参数与默认值

| 设置 | 默认 | 调整的结果 |
|---|---:|---|
| 基频下限 / 上限 | 70 / 900 Hz | 约束 SwiftF0 的音域；下限需小于上限。 |
| 音符置信度 / 最短时长 / 保持时间 | 0.30 / 50 ms / 30 ms | 调整弱音过滤、短音过滤及分割敏感度。 |
| 力度下限比例 | 0 | 提高较弱音符的导出力度。 |
| 移调 | 0 半音 | –24 至 +24；超出 MIDI 0–127 的音符不导出。 |
| 速度 / 网格 | 120 BPM / 关闭 | 可按 1/4、1/8、1/16、1/32 网格对齐。 |
| 弯音范围 | 0（关闭） | 1–24 半音。根据检测到的音高轨迹写 pitch wheel 与弯音灵敏度。 |
| 分离后端 | UMX-L | Demucs 仅显式研究兼容；两者音符结果不是同一模型。 |
| 推理设备 | CPU | 纯 CPU 版（已移除 CUDA 路径）；`--providers` 可查看运行时实际 provider。 |

SwiftF0 及 MIDI 后处理默认值保持原验收设置。UMX-L 使用整曲双向 LSTM，自动最多16 CPU线程；完整输入上限10分钟且受实时可用内存限制，过短（≤2048采样）或超过安全限额时明确失败，不截断或偷改后端。长曲可由用户自行分段（分段与整曲上下文不等价）。连续不少于20ms的双声道精确数字静音原位置保持全零；以发布的 PCM16 人声作转写输入。八首本地研究录音的同4线程试验：原生UMX-L全链总46.42秒、alt2总871.66秒，约18.78倍快；对官方UMX-L共同有音高帧平均99.97%一致。两种分离模型不是等价质量测量，无真值不能断言准确率；详见[UMX-L集成验收](docs/release-notes/v3.2.1-umxl.md)。转写适用于单声部人声，并非多声部扒谱或原曲还原器。本次没有独立干净 Windows 机器实测；维护者已决定不将其作为 v3.2.1 发布阻断条件，不能视为通过。由于实测 CUDA 对 CPU 无性能优势且不字节等价，v3.2.1 已舍弃 CUDA 版本，仅提供纯 CPU 版。安装器自动检测 VC v14 x64 依赖；缺少时从微软官方地址下载并安装。旧 Python 产品源码及旧测试已从主工作树移除；历史说明和可恢复备份仅用于迁移审查，不进入发行包。

## 开发与验证

随包 FFmpeg 精简为 3.35 MiB，仅本地音频解码、PCM16 输出及重采样；不含 Gyan full build、网络协议或 GPL/nonfree 组件。界面「关于 / 第三方许可」提供通知，用户可以自行替换兼容 FFmpeg 或 Qt 动态库。开发环境：Windows x64，CMake 3.21+、C++17、Qt 6 Widgets SDK、对应工具链、匹配的 ONNX Runtime C API 头文件和 DLL。**默认配置、原生编译和核心 CTest 不查找或调用 Python，也不要求 `.venv`。** 需要 `soundfile`、FFmpeg 或 Python 脚本的辅助回归时，显式传入 `-DV2M_ENABLE_PYTHON_TESTS=ON`（CTest 会将这些用例标为 `python`）；这属于开发验证，不是用户运行时依赖。以 MSYS2 UCRT64 / PowerShell 为例，先把 SDK 和工具链的 bin 放入 PATH：

```powershell
$qt = 'C:/path/to/qt-prefix'
$env:Path = "$qt/bin;C:/msys64/ucrt64/bin;$env:Path"
$env:QT_PLUGIN_PATH = "$qt/share/qt6/plugins"
cmake -S . -B build/native-rc -G "MinGW Makefiles" -DCMAKE_BUILD_TYPE=Release "-DCMAKE_PREFIX_PATH=$qt" "-DV2M_ORT_INCLUDE=C:/path/to/ort/include" "-DV2M_ORT_DLL=C:/path/to/onnxruntime.dll" "-DSWIFTF0_MODEL=C:/path/to/swiftf0.onnx" "-DUMXL_MODEL=C:/path/to/umxl-vocals-core.onnx"
cmake --build build/native-rc --parallel
ctest --test-dir build/native-rc --output-on-failure
```

仅在需要 Python 辅助测试时重新配置（不会改变产品运行负载；这不是用户安装步骤）：

```powershell
cmake -S . -B build/native-python-tests -DV2M_ENABLE_PYTHON_TESTS=ON `
  "-DSWIFTF0_MODEL=C:/path/to/swiftf0.onnx" "-DUMXL_MODEL=C:/path/to/umxl-vocals-core.onnx"
ctest --test-dir build/native-python-tests -L python --output-on-failure
```

- [本地便携版和安装器构建](native/packaging/README.md) · [命令行引擎与 ONNX 模型](native/docs/cli-guide.md)
- [历史数值验收和已知偏差](native/docs/core-acceptance.md) · [分离技术说明](native/docs/separation.md)
- [更新日志](CHANGELOG.md) · [v3.2.1 PR 草稿](docs/pull-requests/native-onnx.md) · [旧版桌面文档（仅回归参考）](docs/legacy-v3.1-desktop.md)
