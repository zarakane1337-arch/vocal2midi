# SPEC-005 验收记录：当前文档与 Python 历史边界

## AC-1：当前 README 只描述原生用户入口

已在 [README.md](../../README.md) 增加当前入口声明：

- 用户入口是 `VOCAL2MIDI.exe` 和原生 CLI；
- 当前用户不需要 Python、pip、PySide6 或 PyTorch；
- Python 只用于模型导出、打包/审查和显式辅助测试；
- 模型导出和开发工具统一链接到 `docs/python-tools.md`。

README 的“开始转换”只包含 Qt/C++ 桌面操作，构建段只要求 Windows x64、CMake、
C++17、Qt、ONNX Runtime 和本地模型/FFmpeg。

## AC-2：默认开发流程不要求 Python

README 已明确：默认配置、原生编译和核心 CTest 不查找或调用 Python，也不要求 `.venv`。
Python CTest 只能通过显式 `V2M_ENABLE_PYTHON_TESTS=ON` 配置，且文档标明这是开发验证，
不是用户安装步骤。

原生分离技术文档在首段标注为“开发/历史边界”，其中的 Python Demucs 命令不再被描述为
当前用户运行流程。

## AC-3：当前 CHANGELOG 已声明迁移结果

`CHANGELOG.md` 的 v3.2.0 版本节开头新增运行链迁移声明，明确：

- 当前入口为 Qt/C++ 原生桌面和 CLI；
- 旧 Python/PySide6 启动、pip 安装和自动权重下载仅是历史记录；
- Python 当前只服务于开发、模型导出、打包/审查和显式辅助测试。

## AC-4：历史文档已显式标注

已在文件开头加历史/旧版警告：

- `docs/legacy-v3.1-desktop.md`
- `docs/release-notes/v1.0.0.md`
- `docs/release-notes/v2.0.0.md`
- `docs/release-notes/v3.0.0.md`
- `docs/release-notes/v3.1.0.md`
- `docs/release-notes/v3.1.1.md`
- `docs/release-notes/v3.1.2.md`

这些文件中的 Python、pip、PySide6、torch 和旧安装流程均保留为历史事实，警告明确说明
不适用于当前版本；没有删除历史版本记录。

## AC-5：当前文档扫描

对当前 README、CHANGELOG、`docs/`、`native/docs/` 和 `native/packaging/` 执行了
Python/pip/PySide6/torch/requirements 引用扫描。扫描结果中：

- 当前入口声明均指向原生 Qt/C++；
- `docs/python-tools.md`、SPEC-004 验收记录和技术说明中的 Python 引用均处于
  “开发工具/历史边界”上下文；
- 旧启动或旧安装示例只出现在已标记的历史 release notes、旧版文档或明确的迁移/ADR
  历史说明中；
- 当前 README 没有未标注的 `python -m vocal2midi`、`pythonw` 或 pip 用户安装步骤。

## 文件与验证记录

本次实际修改：README、CHANGELOG、`native/docs/separation.md`、旧版说明和 6 个历史
release notes、SPEC-005 文件、规格索引，以及新增的本验收记录。

执行：

```powershell
git diff --check
rg -n "python -m|pythonw|pip install|requirements\.txt|PySide6|torch|demucs" \
  README.md CHANGELOG.md docs native --glob '*.md'
```

`git diff --check` 无新增空白错误；扫描结果已人工按当前/开发/历史上下文复核。
