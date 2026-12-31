# SPEC-006 最终交付记录：旧 Python 运行链删除与无 Python 验证

## AC-1：删除前可恢复备份

删除前创建了本地恢复包：

```text
build/spec006-python-runtime-backup.zip
SHA-256 754C6ABC6559AC4FD330601F13984D6624282A8A872AA441F00A773A08899A31
```

备份内容包含删除前的 `src/vocal2midi/` 和 `pytest.ini`。恢复方式：在确认当前
工作树没有同名文件需要保留后，将该 ZIP 解压回仓库根目录；本次没有改写 Git 历史。

## AC-2：旧产品运行链和入口删除

已删除：

- `src/vocal2midi/` 旧 Python/PySide6 产品包及其运行时依赖管理、安装器和 UI；
- `src/vocal2midi/__main__.py` 对应的 `python -m vocal2midi` 入口；
- 根 `pytest.ini`（仅服务于旧 Python 包的 pytest 路径配置）。

保留：

- `native/tools/` 模型导出和 ONNX 检查脚本；
- `native/packaging/` 打包、审查和 CUDA runtime 准备脚本；
- `native/tests/` 原生 CTest/显式辅助检查；
- 历史 release notes、旧版说明和 SPEC-006 恢复 ZIP。

根目录 `tests/` 和 `benchmarks/` 未作为产品运行入口执行；它们仍保留为历史/辅助验证
资产，避免把旧测试资料误删为迁移产物。当前用户入口和默认构建均不引用它们。

## AC-3：无 Python 默认构建与测试

执行了全新的 MinGW 构建目录配置，没有设置 Python 可执行文件：

```powershell
cmake -S . -B build/spec006-native-mingw -G "MinGW Makefiles" `
  -DV2M_BUILD_DESKTOP=OFF -DBUILD_TESTING=ON `
  -DV2M_ENABLE_PYTHON_TESTS=OFF `
  -DV2M_ORT_DLL=<local CPU onnxruntime.dll> `
  -DV2M_ORT_INCLUDE=<local C API include> `
  -DSWIFTF0_MODEL=<local swiftf0.onnx>
cmake --build build/spec006-native-mingw --parallel
ctest --test-dir build/spec006-native-mingw --output-on-failure
```

结果：配置退出 `0`，构建退出 `0`，核心 CTest `7/7 passed`，总耗时 1.61 秒。

另外在已配置的 Qt 原生构建目录执行：

```powershell
ctest --test-dir build/native-umxl-rc -R "desktop_smoke|desktop_queue" --output-on-failure
```

结果：`2/2 passed`，退出 `0`。

## AC-4：payload 静态检查

检查现有便携 payload：

```text
build/native-umxl-installer-3.2.0/portable/VOCAL2MIDI-3.2.0-UMXL
```

递归搜索 Python 解释器、`site-packages`、`.py` 用户入口、requirements 清单和
PyTorch/Demucs 运行资产，结果为：

```text
PAYLOAD_CLEAN
```

payload 只包含原生 EXE/DLL、Qt 插件、FFmpeg、模型、许可证和校验清单。

## AC-5：原生端到端转换

删除后使用新构建的 CLI 和本地授权回归音频：

```text
build/spec006-native-mingw/native/vocal2midi_native.exe
build/gpu-cpu-compare-input.wav
```

输出：

```text
stage:transcribe
samples=3670400 frames=14337 notes=330
stage:export
EXIT=0
```

输出目录：`.cache/spec006-e2e/`

| 文件 | 大小 | SHA-256 |
|---|---:|---|
| `vocals_notes.csv` | 11653 | `4BABF02221C31958B8BD102D11162CD3ED8A4DD728D99A0A95C2749AB1AFF0B8` |
| `vocals.mid` | 3038 | `C21D88EC56C4EFF083DB80120786079595FA1AF291E16A382CFE77C5C7076A7B` |

## AC-6：最终命令与退出状态

| 项目 | 结果 |
|---|---|
| 删除前备份 | ZIP 创建成功；SHA-256 已记录 |
| CMake configure | `0` |
| CMake build | `0` |
| 核心 CTest | `7/7 passed`，退出 `0` |
| 桌面 smoke/queue | `2/2 passed`，退出 `0` |
| CLI 授权音频转换 | 退出 `0`，生成 MIDI/CSV |
| payload 静态检查 | `PAYLOAD_CLEAN` |
| `git diff --check` | 通过，无新增空白错误 |

## AC-7：当前文档边界

README、CHANGELOG、`docs/python-tools.md`、SPEC-004/SPEC-005/SPEC-006 及当前原生
文档均把 Python 限定为开发、导出、打包/审查或显式辅助测试用途。旧版 release notes
和 `docs/legacy-v3.1-desktop.md` 已在文件开头标记为历史/旧版，不适用于当前版本。

当前文档不再把 Python、pip、PySide6 或 `.venv` 作为用户运行或默认原生构建前置条件。

## 交付边界

SPEC-006 完成了主工作树中的旧 Python 产品运行链删除和原生交付验证；历史文档、旧版
回归资产和恢复 ZIP 保留。SPEC-006 不改写 Git 历史，也不删除历史 release notes。
