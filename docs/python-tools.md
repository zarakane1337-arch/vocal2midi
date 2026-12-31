# Python 辅助工具依赖边界

Python 不是当前产品的运行时。Qt/C++ 桌面程序、原生 CLI、默认 CMake 和安装器
不读取任何 `requirements-*.txt`，也不安装 Python、pip 或 site-packages。

## 可选清单

| 清单 | 用途 | 主要入口 |
|---|---|---|
| `requirements-dev.txt` | 显式 Python CTest、音频/MIDI 数值断言与本地 SwiftF0/ORT 辅助检查 | 配置 CMake 时显式传 `-DV2M_ENABLE_PYTHON_TESTS=ON`，运行 `ctest -L python` |
| `requirements-export-demucs.txt` | Demucs checkpoint → ONNX 及数值检查 | `python native/tools/export_demucs.py OUT.onnx`；`check_demucs.py`、`check_whole.py`、`diagnose_demucs_precision.py`、`probe_demucs_conv_layout.py` |
| `requirements-export-umxl.txt` | Open-Unmix/UMX-L checkpoint → ONNX | `python native/tools/export_umxl.py CHECKPOINT OUT.onnx` |
| `requirements-packaging.txt` | 图标生成和可选打包/审查辅助环境 | `python tools/make_icon.py ...`；`native/packaging/*.py` 的入口见 `native/packaging/README.md` |

## 工具归属与调用约束

- `native/tools/export_demucs.py` 及其 `check_*`、`diagnose_*`、`probe_*`：
  `requirements-export-demucs.txt`。这些脚本只处理显式本地 checkpoint/ONNX，
  不属于桌面或 CLI 启动链。
- `native/tools/export_umxl.py`：`requirements-export-umxl.txt`，只做显式模型导出。
- `native/packaging/build_portable.py`、`build_source.py`、`build_review_bundle.py`：
  打包/审查清单；入口参数必须显式提供构建目录、模型、FFmpeg 和审查材料。
- `tools/make_icon.py`：`requirements-packaging.txt` 的 Pillow；只生成静态图标。
- `native/tests/*.py`：不属于产品运行链。CLI/FFmpeg 辅助检查主要使用标准库，
  `pcm_soundfile.py` 等音频断言可选使用 `requirements-dev.txt` 中的 `soundfile`/`numpy`；
  只有显式启用 `-DV2M_ENABLE_PYTHON_TESTS=ON` 时才会注册到 CTest。
  （旧版 v3.1.x 的 `tests/` 与 `benchmarks/` 已随旧 Python 运行链一并从主工作树清理，历史记录保留在 Git 历史中。）

## 验证边界

安装器 payload 只允许原生 EXE、DLL、Qt 插件、FFmpeg、模型、许可和审查清单允许的
文件；不得包含 Python 解释器、`site-packages`、`.py` 旧产品启动器或 requirements
清单。默认构建仍使用 `V2M_ENABLE_PYTHON_TESTS=OFF`。
