# vocal2midi 基准夹具与版本化基线（v3.1.2 工单 01）

本目录把规划轮的一次性探针固化成仓库内可重复运行的夹具，并在 **v3.1.1 打包运行时** 上记录基线。
它不修改任何产品代码；后续工单 02–06 用同一套夹具和固定预算对比候选版本。

## 文件

| 路径 | 作用 |
|---|---|
| `budgets.py` | 规格固定预算（`SPEC_BUDGETS`）；只从 spec 抄录，不从测量回改 |
| `stats.py` | 最近秩 p95、中位数、最大值口径 |
| `qt_fixture.py` | 唯一的离屏 QApplication、窗口边界替身、消息框桩、假 worker、持久化等待 |
| `deterministic.py` | 确定性夹具：状态切换、批量加歌、进度洪峰、退出确认、真实 PipelineDeps 取消残留 |
| `e2e.py` | 真实短音频 + 真实 Demucs/SwiftF0 的端到端基线；默认 `quantize=1/16`，并采集默认 `off` 缺陷证据 |
| `record.py` | 机器/运行时/产品源码摘要采集，记录读写 |
| `compare.py` | 固定预算评估、同口径对比与可读输出 |
| `cli.py` / `run.py` / `__main__.py` | CLI；`run.py` 供内嵌 `._pth` 解释器显式把仓库根加入 `sys.path` |
| `fixtures/e2e_short_speech.wav`（仅本地，可选） | 历史端到端原始样本（325,438 字节，SHA-256 `a6df8411…508475`）；不随 v3.2.0 仓库或源码发行 |
| `records/v3.1.1-installed-windows11.json` | v3.1.1 打包运行时的确定性基线原始记录 |
| `records/v3.1.1-e2e-windows11.json` | v3.1.1 真实模型端到端基线原始记录与既有缺陷说明 |

## 参考环境与安装版运行时（记录于基线 JSON）

- 参考机：Windows 11 专业版 x64（10.0.26300），AMD Ryzen 9 8940HX（16 核 / 32 线程），32 GB 内存，
  NVIDIA GeForce RTX 5060 Laptop GPU + AMD Radeon 610M。
- 安装包：`vocal2midi-3.1.1-setup.exe`，11,390,384 字节，
  SHA-256 `e921e08deae8ade831289b5a61c77a2e1a4e261a9d456592860c015ab1249f21`（历史仓库曾跟踪的
  `vocal2midi-V3.1.1.exe` 与发布说明中的校验值一致）。
- 参考机上没有找到已安装的 v3.1.1 程序目录，无法注入冻结启动入口。按工单允许的等价方式：
  1. 把主工作树 `build/installer/payload` **原样复制** 到本 worktree 的
     `.cache/installed-runtime/`（含 `app/vocal2midi` 与 `runtime/python/python.exe`）；主工作树 payload 未改动。
  2. 使用复制出的原版内嵌解释器 `python.exe`：CPython **3.12.10** [MSC v.1943 64 bit (AMD64)]。
  3. 按 `requirements.txt` / `installer.py` 清单锁定版本，把 `PySide6-Essentials==6.9.3` 与
     `shiboken6==6.9.3`（Qt **6.9.3**）安装到复制运行时的 `Lib/site-packages`。
     开发 venv 的 PySide6 6.12.0 与运行时清单存在漂移，确定性基线不使用它。
  4. 加载复制的 v3.1.1 打包应用源码 `app/vocal2midi`（与仓库 v3.1.1 源文件按 LF 归一后逐文件一致）。
  5. 端到端基线使用同一个复制解释器与打包应用源码；torch 2.9.1+cu128、torchaudio 2.9.1+cu128、
     demucs 4.1.0、swift-f0 0.3.0、onnxruntime 1.31.0、numpy 2.5.4、soundfile 0.14.0 从本机开发
     venv 的 `site-packages` 经复制运行时里的 `dev-heavy.pth` 挂载（版本与安装器清单一致，未下载/升级）。
     Demucs 5 个 `.th` 权重来自 `%LOCALAPPDATA%\vocal2midi\cache\torch\hub\checkpoints` 已有缓存；
     `device=auto` 解析为 `cuda`。

复现采集命令（在 worktree 根；`<RT>` 指复制出的运行时根）：

```powershell
$py = "<RT>\runtime\python\python.exe"
$note = "按 README 的 payload 复制 + PySide6-Essentials==6.9.3 说明"
& $py benchmarks\run.py record-deterministic `
  --out benchmarks\records\v3.1.1-installed-windows11.json `
  --label v3.1.1-installed-baseline --app-src "<RT>\app" `
  --installer <setup.exe 路径> --runtime-note $note
& $py benchmarks\run.py record-e2e `
  --out benchmarks\records\v3.1.1-e2e-windows11.json `
  --label v3.1.1-installed-e2e-baseline --app-src "<RT>\app" `
  --installer <setup.exe 路径> --runtime-note $note --runs 5
```

开发 venv 也可直接 `python -m benchmarks ...`（`record` 默认加载本 worktree `src/`，用于快速自检；
最终验收数据取安装版运行时记录）。普通测试用 `python -m pytest -q`，不会运行真实模型。

## 确定性夹具口径（不依赖真实模型、网络、GPU）

所有界面场景使用真实 `MainWindow`/`QueuePanel` 与离屏 Qt；只替换明确的边界：启动时的后台环境探测与
产物磁盘校验、跑批状态下的假 worker、退出时的消息框桩。所用样本与原始间隔均保存在记录 JSON 中。

| 场景 | 做法 | 记录 |
|---|---|---|
| 状态切换 | 20/200/1000/5000 首队列，每档预热 5 次后记录 30 个样本；样本用公开状态迁移改一首曲目（运行中 / 完成带用时 / 失败带阶段与原因 / 待转换），调用产品的曲目变更处理并推进事件循环，计时含刷新与同步保存 | 每档 `samples_ms`、中位数、p95、最大值、样本数；计时区外核对行文本与计数标签；最后等待最新队列写入设置文件 |
| 跑批中批量加歌 | 空队列处于跑批锁定状态（`_set_running(True)` + 可控假 worker），对真实存在的 200/1000/5000 个音频路径调用一次 `add_paths`；每档 3 次；10ms PreciseTimer 观察事件循环与可见反馈 | `first_feedback_ms`、`total_ms`、原始 `event_loop_gaps_ms` 与 p95/max、`progress_feedback_count`、接受/拒绝数、顺序、最终总数、设置落盘 |
| 高频进度洪峰 | 真实窗口进入跑曲目状态；一个 QThread 发送 40,000 个进度信号（20,000 `progress` + 20,000 `trackProgress`），经主线程 Gate 按发出顺序交付给真实进度槽（确保事件循环处理完全部信号才退出）；10ms PreciseTimer 采样；先跑一次未记录的 4,000 信号预热，再记录 3 次 | 每次 `gaps_ms`、p95、最大间隔、耗时、信号数/交付数 |
| 退出确认 | 真实窗口 `show()` + 不响应 `cancel()` 的假 QThread；`QMessageBox` 桩自动回答 Yes/Ok；`close()` 后测调用阻塞、窗口可见性、worker 状态、状态文本、弹窗；worker 未释放时再推进 200ms 事件循环；随后释放 worker 等自动关窗与保存 | `close_call_ms`、`visible_at_return`、`worker_running_at_return`、`dialogs`、`blocking_notice_dialogs`、`post_return_ticks`/`post_return_gaps_ms`、`auto_closed`、`auto_close_ms`、`settings_persisted` |
| 取消残留 | 真实 `run_batch` + 真实 `PipelineDeps`；只把 `transcription.transcribe_file` 换成写出目标 `.mid` 后立即置取消事件的假模型；真实临时文件系统 | 取消/曲目状态、记录的产物路径、正式命名 MIDI/CSV 残留及内容 SHA-256/预览、输出目录全部文件 |

## 固定预算（`budgets.SPEC_BUDGETS`，来源 spec「数值预算」）

- 普通交互反馈 ≤ **100 ms**。
- 界面线程连续阻塞：预热后 ≥ **30** 个样本，p95 ≤ **50 ms**，最大 ≤ **100 ms**；状态切换覆盖 20/200/1000/5000 档。
- 批量加歌：立即反馈正在处理（首反馈 ≤100 ms）、持续处理事件（事件循环最大间隔 ≤100 ms，原始 gap 与 p95 仍记录供对比）、有可见进度更新（≥1 次）、全部接受且顺序/落盘正确；**不设固定总耗时毫秒门槛**。
- 高频进度信号 40,000 个：10 ms 定时器采样，p95 ≤ **50 ms**，最大间隔 ≤ **100 ms**。
- 退出确认：确认后 `close()` 调用 ≤100 ms 返回、worker 仍在跑、窗口保持可见、发出取消、无阻塞性提示弹窗、等待期间事件循环持续响应；释放 worker 后自动关窗且最新队列已保存。
- 取消：不得残留本次尝试的正式命名 MIDI/CSV，曲目退回待转换、记录产物路径为空。
- 真实端到端：同机、同音频、同参数、同设备下重复运行，候选中位耗时相对基线回退 ≤ **5%**。

评估按上述固定门槛逐项给出 `PASS/FAIL`；v3.1.1 基线里已知的同步阻塞/取消残留会如实显示失败。
对比候选时预算仍取同一份 `SPEC_BUDGETS`，不会按基线测量值或候选表现回改。

## 真实端到端基线

- 样本：`benchmarks/fixtures/e2e_short_speech.wav`，Windows SAPI（Zira）朗读短句生成的 7.378 s、22.05 kHz 单声道 16-bit PCM；记录保存字节数、SHA-256、格式与原始来源说明。
- 流程：真实 `run_batch` + 真实 `PipelineDeps` + 真实 `htdemucs_ft` 分离（CUDA）+ 真实 SwiftF0 转写 + 真实 MIDI/CSV 写出；每次重复使用全新输出目录与 `PipelineDeps`，记录每次外部墙钟耗时、批次内部耗时、产物摘要与是否成功；共 5 次，取中位数。结果单独写入 `records/v3.1.1-e2e-windows11.json`，不混入确定性夹具。

### v3.1.1 既有缺陷（默认 `quantize="off"` 的 NameError）

- 位置：`src/vocal2midi/core/transcription.py:279`，`_apply_post_processing` 在 `quantize="off"`（产品默认值）且 SwiftF0 过滤后音符非空时，提前返回写成 `return [(s, e, p, a, b) for s, e, p, a, _, _ in shifted]`，其中 `b` 未定义。
- 复现：对短样本直接调用真实 SwiftF0 `transcribe_file(..., TranscriptionParams())`（`quantize="off"`）→ `NameError: name 'b' is not defined`；完整调用栈见 `v3.1.1-e2e-windows11.json` 的 `known_defects[0].reproduction_result`。现有 184 项测试未覆盖该分支。
- 端到端基线显式使用合法值 `quantize="1/16"`（走量化分支），保证真实分离+转写+写出链路成功、得到可用于 5% 回退判断的耗时；该选择经 lead 同意并原样写入 `conversion.params`。
- 处理：仅记录、不修复、不在工单 01 扩围；留待单独确认。

## 指向候选版本对比

在同一仓库的候选 worktree 用安装版运行时解释器（或开发 venv）运行同一 `benchmarks` 代码，指定候选 `--app-src`：

```powershell
& $py <candidate>\benchmarks\run.py record-deterministic --app-src <candidate>\src --out candidate-det.json --label v3.1.2-candidate
& $py <candidate>\benchmarks\run.py record-e2e --app-src <candidate>\src --out candidate-e2e.json --label v3.1.2-candidate --runs 5
& $py <candidate>\benchmarks\run.py compare benchmarks\records\v3.1.1-installed-windows11.json candidate-det.json
& $py <candidate>\benchmarks\run.py compare benchmarks\records\v3.1.1-e2e-windows11.json candidate-e2e.json
```

`compare` 输出可读的同口径差值（中位/p95/最大/耗时/原始指标）与候选固定预算 `PASS/FAIL`；`--json` 另存
机器可读结果，`--strict` 在候选未达全部预算时返回非零。E2E 对比会先核对样本 SHA-256/字节数、
参数、模型与解析设备完全一致，再按 5% 中位回退判定。记录里的 `product.source_digest_sha256` 用于识别候选源码版本。

## v3.2.0 源码发布说明

历史 SAPI WAV 与旧版本打包 EXE 不再随当前 Git 快照分发；既有开发机本地文件、以往提交、基线数据均保留。真实模型的旧基准需自备有权处理的本地样本（--audio 或 --fixture）；要复核严格历史对拍需自行提供与记录 SHA-256 相同的样本。未提供样本不会伪称已运行历史端到端测试。历史记录中的本机绝对路径已匿名化，不修改测量值。