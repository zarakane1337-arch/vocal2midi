# SPEC-004 验收记录：Python 辅助工具隔离与依赖清单重组

## 已实现

- 删除根目录旧 `requirements.txt`，不再保留一个容易被解释为产品运行时入口的混合清单。
- 新增并按用途拆分：
  - `requirements-dev.txt`：显式 Python CTest、音频/MIDI 数值断言与本地 SwiftF0/ORT 辅助检查。
  - `requirements-export-demucs.txt`：Demucs checkpoint 导出与 ONNX 检查。
  - `requirements-export-umxl.txt`：Open-Unmix/UMX-L checkpoint 导出。
  - `requirements-packaging.txt`：图标及打包/审查辅助环境（Pillow）。
- 新增 [docs/python-tools.md](../python-tools.md)，逐一列出脚本归属、用途和显式调用方式。
- 更新原生 CLI、分离和打包文档，使 Python 依赖安装必须显式选择用途清单。

## AC-1：旧 requirements 不再是产品入口

验证：

```powershell
Test-Path requirements.txt
```

结果：`False`。默认 CMake、`native/src`、Qt GUI 和打包脚本中没有读取或安装
`requirements.txt` 的逻辑。`requirements` 仅在历史 release note 或历史产品说明中
保留为历史记录，不作为当前入口。

## AC-2：用途清单明确分离

四个清单均存在且内容与实际 import 分类对应。模型导出工具依赖 Torch/ONNX，开发测试
依赖 pytest/Qt/音频断言，打包辅助仅额外需要 Pillow；原生打包脚本本身使用标准库，
不会把这些清单装进 payload。

## AC-3：脚本映射和显式调用

映射和调用示例已集中在 [docs/python-tools.md](../python-tools.md)：

- `native/tools/export_demucs.py`、`check_demucs.py`、`check_whole.py`、
  `diagnose_demucs_precision.py`、`probe_demucs_conv_layout.py` →
  `requirements-export-demucs.txt`。
- `native/tools/export_umxl.py` → `requirements-export-umxl.txt`。
- `native/tests/*.py`、显式 Python CTest → `requirements-dev.txt`（主要使用标准库，音频断言可选 `soundfile`/`numpy`）；根目录 `tests/` 与 `benchmarks/` 仅保留为依赖已移除 `src/vocal2midi/` 的 v3.1.x 历史归档资产。
- `native/packaging/*.py` 和 `tools/make_icon.py` →
  `requirements-packaging.txt`（其余打包脚本仅使用标准库）。

## AC-4：默认构建/桌面/安装器不读取清单

检查结果：

- `native/CMakeLists.txt` 只在显式 `V2M_ENABLE_PYTHON_TESTS=ON` 时查找 Python，默认
  为 `OFF`。
- GUI 入口是 `VOCAL2MIDI.exe`，转换由原生 `vocal2midi_native.exe`、Qt `QProcess`
  和显式本地 FFmpeg 完成。
- `native/packaging/build_portable.py` 只复制显式传入的原生二进制、Qt、FFmpeg、
  模型和许可文件，不解析 requirements 文件。
- 默认原生构建此前已用 `V2M_ENABLE_PYTHON_TESTS=OFF` 完成 CMake/CTest 验收；本次
  未改变该默认边界。

## AC-5：便携包/安装器 payload 无 Python

对现有便携 payload
`build/native-umxl-installer-3.2.0/portable/VOCAL2MIDI-3.2.0-UMXL` 执行递归静态检查：

```powershell
Get-ChildItem $payload -Recurse -Force |
  Where-Object { $_.FullName -match '(?i)(python|site-packages|\.py$|requirements-)' }
```

结果：`PAYLOAD_CLEAN`。payload 未发现 Python 解释器、`site-packages`、`.py` 文件或
requirements 清单；只包含原生 EXE/DLL、Qt 插件、FFmpeg、模型、许可和校验清单。

## 复核与限制

- `git diff --check` 已执行，无空白错误；仅报告既有文件的行尾转换提示。
- 本次没有安装新的 Python 环境，也没有把任何 Python 依赖复制进用户 payload。
- 历史版本文档中的 `requirements.txt`、`pythonw` 等内容保留为历史记录，后续
  SPEC-005 负责进一步标注历史边界；它们不代表当前产品入口。
