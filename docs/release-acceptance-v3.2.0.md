# v3.2.0 最终交付验收记录

验收对象：`VOCAL2MIDI 3.2.0 · Windows x64 原生桌面版`。

## 发布门禁结论

**技术验收：通过；发布操作：未执行。**

当前工作树仍有未提交修改和删除项，本记录没有执行 commit、tag、push、GitHub
Release 上传或生产部署。根据发布规则，工作树收口和发布授权仍需维护者确认后执行。

## 版本号一致性

已复核：

| 位置 | 值 |
|---|---|
| `CMakeLists.txt` | `project(VOCAL2MIDI VERSION 3.2.0)` |
| `README.md` 标题 | `VOCAL2MIDI 3.2.0` |
| `CHANGELOG.md` 当前正式版本节 | `[3.2.0]`，Windows x64 CPU 版 |
| `native/packaging/native.iss` | `AppVersion=3.2.0` |
| Inno Setup 输出名 | `VOCAL2MIDI-v3.2.0-UMXL-Windows-x64-setup.exe` |
| release notes 索引 | `v3.2.0.md` 对应 Windows x64 CPU 版 |

未发现当前版本号混用 3.1.x 或未定义版本占位符。v3.1.2 及更早版本的版本号仅在
已标记为历史的 CHANGELOG/release notes 中出现。

## 文档与依赖声明

- README 当前入口为 Qt/C++ 原生桌面和原生 CLI，明确不需要 Python、pip、PySide6
  或 PyTorch。
- CHANGELOG 的 v3.2.0 节包含 Python 运行链迁移声明。
- 历史 release notes 和 `docs/legacy-v3.1-desktop.md` 已加历史/旧版警告。
- Python 辅助工具依赖已拆分到：
  `requirements-dev.txt`、`requirements-export-demucs.txt`、
  `requirements-export-umxl.txt`、`requirements-packaging.txt`。
- 根 `requirements.txt` 已删除。
- `docs/python-tools.md` 记录保留工具的用途、归属清单和显式调用方式。

## 构建与测试门禁

无 Python 核心构建目录：`build/spec006-native-mingw`。

```text
cmake configure: 0
cmake build:     0
CTest:           7/7 passed, exit 0
```

通过项目：`umxl_checks`、`provider_report`、`silent_inference`、`segment_checks`、
`pcm_checks`、`split_checks`、`options_checks`。

Qt 原生桌面 smoke：

```text
ctest --test-dir build/native-umxl-rc -R "desktop_smoke|desktop_queue"
2/2 passed, exit 0
```

删除旧 Python 产品后端到端纯人声转换：

```text
samples=3670400 frames=14337 notes=330
exit 0
```

输出目录：`.cache/spec006-e2e/`，生成非空 `vocals.mid` 和 `vocals_notes.csv`。

## 便携包和安装器门禁

现有候选 payload：

`build/native-umxl-installer-3.2.0/portable/VOCAL2MIDI-3.2.0-UMXL`

文件数量：129。

递归排除检查结果：

```text
PAYLOAD_CLEAN
```

未发现 Python 解释器、`site-packages`、`.py` 用户入口、requirements 清单、Torch
或 Demucs 运行资产。

`SHA256SUMS.txt` 全文件复核结果：

```text
MANIFEST_OK
```

关键产物 SHA-256：

| 产物 | SHA-256 |
|---|---|
| 安装器 `VOCAL2MIDI-v3.2.0-UMXL-Windows-x64-setup.exe` | `1069F62C47F2AD239124D7B74F3450157F4AA0BE60A21C2740D80EB239624556` |
| `vocal2midi_native.exe` | `7C9CB17A1532E893C48F62B0E81DDADC7AD6490CE24FB2AA4EB31BAEC4989AF2` |
| `VOCAL2MIDI.exe` | `31EA7027A2E15EA4C653FE1D39D8A05314FA0A853A7418722DFD3D16F49E1084` |
| `onnxruntime.dll` | `AA7737CC5C987286F09F6F12304FA786EA697B11B4CA7AB59A027FF4CE343A9C` |
| `models/swiftf0.onnx` | `6385E8C2EBC387286F09F6F12304FA786EA697B11B4CA7AB59A027FF4CE343A9C` |
| `models/umxl-vocals-core.onnx` | `9F260589163B2417225FD02D56610A35851D3F99B30DDF8AF007E475F18969B6` |

## 许可证和发布内容边界

- 应用源码：MIT。
- Qt：按随包通知及 LGPL 边界处理。
- FFmpeg：精简本地解码器，随第三方通知和对应源码审查材料提供。
- UMX-L 模型：CC BY-NC-SA 4.0，独立于应用源码许可证。
- 当前包是 CPU 版，不包含 CUDA provider/cuBLAS/cuDNN runtime。
- CUDA 仍是显式实验能力，SPEC-003 已证明当前样本比 CPU 慢且输出不字节等价，
  因此不作为 v3.2.0 默认发布能力。

## 未完成/需授权事项

1. 工作树不是干净状态，包含本次迁移的未提交修改和已有用户修改；发布前需要维护者
   审核 `git diff`、决定提交边界并确认是否提交。
2. 未执行 commit、tag、push 或 GitHub Release 上传；这些操作需要单独明确授权。
3. 未在独立干净 Windows 机器执行安装器安装认证；这是项目已知限制，不被本次技术
   验收伪装成已通过。
4. 发布页仍需同时提供便携包 ZIP、安装器、应用源码 ZIP、第三方对应源码/许可材料和
   SHA-256 清单，具体上传动作未执行。

## 可恢复信息

SPEC-006 删除前备份：

`build/spec006-python-runtime-backup.zip`

SHA-256：

`754C6ABC6559AC4FD330601F13984D6624282A8A872AA441F00A773A08899A31`

`git diff --check` 已通过；没有改写 Git 历史。
