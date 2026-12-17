# 更新日志

本项目的所有重要变更都记录在此文件。

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。


## [3.1.1] - 2026-12-16

**摘要：这是 3.1.0 之后的可靠性补丁版，界面与操作方式不变。修复转写时间轴与弯音边界、
队列和设置数据容错、下载与离线安装链路，以及依赖对话框和主题切换的生命周期问题。**

### 修复

- **转写时间轴**：保留弯音的真实帧时间戳，在 `note_off` 前复位，并在量化后把弯音重新映射到
  新音符时间轴；同音高重叠合并为一个音，不同音高保持单声部顺序。统一 `tempo` 的合法范围，
  使量化网格与实际写入 MIDI 的速度一致。
- **参数与设置**：自定义参数支持 `tempo: 96` 这种冒号后带空白的写法；拒绝 NaN / 无穷大并
  把越界值夹到范围边界。设置文件损坏、顶层不是对象或字段类型异常时安全回退。
- **批次与分离**：产物主名冲突检测改为不区分大小写，原子创建批次目录，失败记录保留真实
  阶段与耗时；按 RIFF `data` 块核对 WAV 数据完整性；多个 Demucs 子模型的进度连续累计，
  切换阶段时重置心跳阈值。
- **安装与下载**：校验 HTTP Range / Content-Range，并清理失败的分片；缓存与模型权重按
  SHA-256 校验；隔离每次安装的依赖闭包，确保强制重装生效。离线包携带 pip，能在全新的
  内置运行时上引导安装。
- **界面**：依赖安装不再自动联网，安装期间阻止关闭与重复进入；模型权重下载保持单飞并可
  取消等待；输出路径统一解析为绝对路径；切回「跟随系统」主题时清除显式配色覆盖。

### 测试

- 新增 `tests/test_installer.py`、`tests/test_net.py`、`tests/test_params_settings.py`、
  `tests/test_transcription.py`，并扩充批次、分离、心跳与权重测试，共 184 项。

### 升级注意

- 从 3.1.0 可直接覆盖安装，队列与设置文件沿用原位置。
- 版本号升到 3.1.1，安装包使用 `installer/build_installer.ps1` 重新编译，启动器与安装包
  版本资源均由 `src/vocal2midi/__init__.py` 的 `__version__` 派生。

## [3.1.0] - 2026-10-27

**摘要：让等待可读，也让等待不再骗人。进度条里内嵌百分比，状态行同时给出「第几首 /
哪一步 / 这一首的百分比 / 曲目名 / 已用多久」；进度长时间不动时，状态行自己换成
「仍在分离 · 已 2:31」，并往日志静默追加一行。程序不猜剩余时间——分离占整体进度的
62%，第一首没跑完之前没有可信的分母。同时修掉三处「界面假装在工作」的线程问题，
补上离线包安装、人声轨与模型权重的完整性校验，以及三个一直绕不过去的死角。**

### 新增

- **可读的等待**：百分比印在进度条里（压在填充块与轨道上都能看清），状态行同时给出
  `第 3/8 首 · 分离中 · a.mp3 · 已用 1:05`。每首曲目记下自己的用时与停在哪一步，
  队列行因此能显示 `完成 · 用时 3:12`、`失败 · 停在分离`。
- **卡住看得见**：`core/pacing.py` 用「最近八次心跳间隔的中位数 × 3，且不低于 10 秒」
  判定卡住；判定成立时状态行换成 `第 3/8 首 · 仍在分离 · a.mp3 · 已 2:31`，日志里静默
  多一行，不弹窗、不自动展开日志面板。理由见 `docs/adr/0003-honest-heartbeat-no-eta.md`。
- **离线安装**：安装器先做一次规划（`core/install_plan.py`），有本地 wheel 目录时走
  `pip --no-index --find-links`，全程不联网；命令行新增 `--make-bundle DIR`，在联网的
  机器上生成一次、拷到离线机器使用。程序内不再替用户开始下载。
- **重新转换**：已完成的曲目右键可「重新转换」；全是完成时再点「开始转换」会问一句，
  然后把它们放回队列，写回各自原来的批次目录并覆盖上一批产物（人声轨已分离好的直接
  复用，不必重跑最慢的那一步）。
- **可复制的失败原因**：失败原因换成只读文本对话框并带「复制」按钮，不再是选不了字的
  消息框。
- **测试**：新增 `tests/test_pacing.py`、`tests/test_install_plan.py`、
  `tests/test_install_progress.py`、`tests/test_weights.py` 等，用例从 94 增到 159。

### 变更

- **首屏不再同步探测环境**：`environment.inspect()` 移到后台线程，窗口先画出来、徽章
  显示「检测中…」；依赖对话框复用这次自检的结果，不再自己再探一遍。
- **依赖自检不再 `import torch`**：版本号与 CUDA 口味改读包元数据，「能不能用上 CUDA」
  交给分离真正开跑时回答。
- **权重下载更严格**：按 `ModelFile.size_bytes` 校验到字节，下载写临时文件再原子替换，
  缓存摘要只在三个文件都完整时才算就绪。
- **下载与写盘不再互相拖**：进度回调移出锁外并按 10 Hz 节流；安装进度文件同样节流，
  不再每收一个数据块就重写一次。
- **人声轨写出改为原子写**：先写 `<stem>_vocals.part.wav`，成功才替换成正式文件名。

### 修复

- **权重下载的进度与完成回调永远到不了界面**：`_post` 靠 `QTimer.singleShot`，而调用它
  的是普通线程（没有 Qt 事件循环），定时器永不触发。改为跨线程信号。
- **退出时线程还在跑就去存档**：`wait()` 的返回值被丢掉，线程没停就关窗会触发
  `QThread: Destroyed while thread is still running`。现在等不到就提示并阻止关闭。
- **半截的人声 wav 被当成品**：进程被杀留下「头完整、数据不全」的文件，而复用判定只看
  大小，重试时不再重新分离、转写拿到残缺音频。现在复用前核对 wav 头声明的帧数。
- **权重文件只按 1 KB 判存在**：截断的模型会让「权重就绪」误判为真。
- **已完成的曲目是死路**：以前只回一句「先删除再重新添加」，删了再加会丢批次目录与
  产物主名。
- **删除与清空没有确认**：现在会问一句，并说清楚产物不会被删。

### 升级注意

- 首次启动只做检查，不再自动下载依赖：缺依赖时请在依赖对话框里选择「在线安装」或
  「使用离线包目录」。
- 人声轨复用判定变严：3.1.0 之前留下的、读不出完整帧数的 `*_vocals.wav` 会被重新分离
  一次，这是有意的。
- 版本号升到 3.1.0，安装包需要重新编译（`installer/build_installer.ps1`）。

### 计划中

- 分离阶段的音轨拆分（保留伴奏 / 鼓 / 贝斯）
- 3.2：队列快捷键、右键「在资源管理器显示」、参数脏值 clamp、等待子进程时的黑框、
  清理 `core/pipeline.py` 里已不被界面使用的单首入口

## [3.0.0] - 2026-10-21

**摘要：从「一次一首」变成「一次一批」。首屏的单文件输入框换成队列：多选导入、
多文件拖入、上移下移、清空，每首单独记录状态与产物，整批跑完给出成功 / 失败与原因；
队列跨重启存续，再点「开始转换」只处理待转换与失败的。重试只跑失败那一首并复用已有
人声轨，整个批次复用一个 `Separator`。分离层接上分段回调，取消不必再等整首跑完。
输出改为 `<时间戳>` 批次子目录，同批重名不再互相覆盖；同时补上 pytest 测试地基与
两份 ADR。**

### 新增

- **批量转换**：一次可以排入多首歌曲，让它们自己跑完。界面首屏从单文件输入框换成了
  队列列表：支持多选导入、多文件拖入、删除、清空、上移下移，以及一键「打开批次目录」
  （优先打开选中曲目的目录，没选中时回退到队列里最近一个批次）。
- **队列跨重启存续**：队列本身、顺序、每首的状态与产物位置都写进 `settings.json`；
  已完成的曲目重启后不会重跑，再点一次「开始转换」只处理待转换与失败的。
- **整体进度**：进度条按「已完成曲目数 + 当前曲目内部进度」推进，并显示
  `第 3/8 首 · 分离中` 这样的文字；整批结束给出成功 / 失败与失败原因的汇总。
- **失败不中断**：某一首出异常只会把它自己标成失败并带着原因，剩下的照跑；
  「查看失败原因」直接读记录下来的原因，不再去找一个不存在的产物。
- **测试地基**：`tests/` 下 4 个文件、94 个用例，覆盖队列状态机、批次编排、
  流水线阶段与分离层纯逻辑。测试**不需要 torch / demucs / 权重**：分离层用
  `FakeTensor` / `FakeSeparator` 顶替，`conftest.py` 只替换 `tmp_path` 以适配
  仅允许 `0o755` 目录的环境。开发依赖见 `requirements-dev.txt`，`pytest.ini` 固定测试路径。
- **领域文档**：`GLOSSARY.md` 统一「曲目 / 批次 / 队列 / 阶段」等术语；
  `docs/adr/0001-queue-outlives-batch.md` 与
  `docs/adr/0002-serial-batch-with-one-separator.md` 记录「队列比批次活得久」
  「串行批次共用一个 Separator」两个决定及其代价。

### 变更

- **输出目录结构**：每次「开始转换」在输出根目录下新建一个 `<时间戳>` 子目录，
  全批产物都落在里面（哪怕只有一首）。以前的产物平铺在 `out/` 下；旧文件不会被
  迁移或删除，但新版本不再往那里写。
- **取消可在分离中途生效**：接上了 demucs 的分段回调，取消不再等整首跑完；
  被打断的那一首退回「待转换」（不是失败，也不弹错误框），已完成的保持不动。
- **重试复用已有人声轨**：失败曲目重跑时回到它自己那个批次目录，人声轨还在就只重跑转写，
  分离是整条流水线里最贵的一步。
- **模型只加载一次**：整个批次复用一个 `Separator`，不再每首歌重载四份 `htdemucs_ft` 权重。
- **阶段边界集中定义**：进度权重收敛到 `pipeline.STAGE_WEIGHTS`，写盘阶段也真正出现在
  进度与阶段文案里；产物命名收敛到 `core.names`，不再三处各拼一遍。
- **仓库整理**：`.gitignore` 重排为六节，去掉从未生效的 `pip-*/` 与 `plugins/` 规则；
  清掉探针残留、过期构建物与编辑器锁文件。

### 移除

- 主窗口的单文件输入框与「最近」菜单（曲目直接从队列里选）。

### 修复

- 同一批次里两首同名歌曲不再互相覆盖产物：后一首的产物主名追加序号，两份都保留。
- 「完成」不再只靠找旧产物推断：状态记在队列条目上，产物被删时启动或开跑前会降级为待转换。
- 进程被杀后不再留下永远「转换中」的曲目：启动时把落盘的 `running` 恢复为待转换。
- 拖入不支持的文件不再静默吞掉，给出拒绝原因。
- 整批汇总带上失败原因；取消时状态文字不再重复「已取消」。

### 升级注意

- 主界面不再有单文件输入框，转换统一从队列发起（单首也是排进队列再开始）。
- 产物改为落到 `out/<时间戳>/`；旧的 `out/*.mid` 不迁移、不删除，也不会被新版本重写。
- 队列存在 `%APPDATA%\vocal2midi\settings.json` 里，删掉该文件等于清空队列（音频文件本身不动）。

### 计划中

- 分离阶段的音轨拆分（保留伴奏 / 鼓 / 贝斯）

## [2.0.0] - 2026-10-18

**摘要：底层重构为 `src/vocal2midi/` 包；首次提供一键安装包，只有 10.8 MB ——
torch / demucs / PySide6 / 模型权重都不再打包，改为安装时实测国内镜像速度、
从最快的源自动下载；界面新增深色 / 浅色 / 跟随系统主题；转写参数全部支持
「滑动条 + 输入框」双向调节，并新增自由文本自定义参数；程序改为纯图形界面，
不再提供命令行与源码运行方式。**

### 架构

- **重写为 `src/vocal2midi/` 包**，按职责分层：

  | 层 | 模块 | 职责 |
  |---|---|---|
  | 业务 | `core/params.py` | 参数注册表，11 个参数的定义只有这一份 |
  | 业务 | `core/separation.py` | Demucs 混音 → 人声 wav |
  | 业务 | `core/transcription.py` | 人声 wav → 音符 → MIDI / CSV（SwiftF0） |
  | 业务 | `core/pipeline.py` | 两阶段流水线，进度 / 日志 / 取消通过回调上报 |
  | 业务 | `core/net.py` `core/mirrors.py` | 多连接下载器、镜像测速选源 |
  | 业务 | `core/installer.py` `core/weights.py` | 依赖安装引擎、权重按需下载 |
  | 界面 | `ui/main_window.py` `ui/theme.py` `ui/widgets.py` | 主窗口、主题引擎、卡片与参数行 |
  | 路径 | `paths.py` | 所有路径决策集中在此 |

- 界面层只调用 `core.pipeline.run_pipeline()`，业务层不 import PySide6，可以单独测试；
  换转写引擎只改 `core/transcription.py` 内部，保持事件格式
  `(start_s, end_s, pitch_midi, amplitude, [bend…])` 不变即可。
- `paths.py` 同时适应「开发态 `src/` 布局」与「安装态 `runtime/` + `app/` 布局」。

### 安装包 10.8 MB

- payload 只有三样东西：内置 Python 3.12 embed 运行时（21.5 MB）、应用本体（0.2 MB）、
  C# 启动器（52 KB），合计 21.75 MB，经 LZMA2 压到 10.8 MB（压缩比 0.5）。
- **torch / torchaudio / demucs / PySide6 / onnxruntime / numpy / 模型权重全部不打包。**
- ffmpeg 改由 `imageio-ffmpeg` 提供，安装后复制到 `runtime/bin/ffmpeg.exe`，
  终端用户无需预装 Python、ffmpeg 或任何环境。
- 界面只用 QtCore / QtGui / QtWidgets，因此装 **PySide6-Essentials** 而不是完整版
  PySide6，省掉 153 MB 的 Addons。

### 依赖改为安装时获取

- **实测镜像真实吞吐量**（下载一段真实 wheel 测速，而不是只 ping 延迟），
  按 `吞吐量 / (1 + 2 × 延迟)` 排序；装失败自动换下一个，最多尝试前 3 名。
  镜像列表：阿里云 / 中科大 / 清华 / 腾讯云 / 华为云。
- **torch 源与 PyPI 源解耦**：`torch==2.9.1+cpu` / `+cu128` 这类带本地版本号的
  wheel 只存在于 pytorch-wheels 专用镜像，普通 PyPI 镜像上只有不带后缀的 `2.9.1`，
  直接 pin 本地版本号会解析失败。现在 torch / torchaudio 先从
  `pytorch-wheels/<flavor>/` 预取到本地，其余依赖用 `pip --dry-run --report`
  拿到精确的 wheel 地址与 sha256，最后 `--no-index --find-links` 离线装配。
- **自动选择 torch 版本**：检测到 NVIDIA 显卡装 CUDA 版（`cu128`，约 2.7 GB），
  否则装 CPU 版（约 105 MB）；安装向导里也能手动指定。
- **下载器重写为多连接分片**：8 连接并行 + 断点续传 + sha256 校验。
  实测同一份 torch wheel 单连接 1.8 MB/s、8 连接 20 MB/s。
- 安装进度写入 JSON 进度文件，由一个 C# 进度窗口实时显示（Inno Setup 的
  Pascal Script 既没有 `TTimer` 也没有消息泵，无法在向导内部刷新进度）。
- 安装向导支持**深色 / 浅色自动跟随系统**（`WizardStyle=modern dynamic`），界面为中文。

### 界面

- 界面从上一版的 Gradio 网页窗口迁移到 PySide6 原生桌面窗口：不再需要浏览器、
  端口与空闲看门狗，`src/app.py`（Gradio 版）一并退役。
- **深色 / 浅色 / 跟随系统主题**：标题栏下拉切换；「跟随系统」会监听 Windows 的
  深浅色切换并实时跟随。三套配色都做了完整的 QSS + QPalette 双通道适配。
- **转写参数面板**：11 个参数每个都是「滑动条 + 可编辑输入框」双向联动 ——
  拖滑块时输入框同步更新，在输入框键入精确值（回车或失焦生效）时滑块跟着走；
  超出范围自动夹到边界并标红提示。
- **自定义参数标签页**：用自由文本批量覆写参数，支持 `key=value`、`--key value`、
  `key: value`、`key value` 四种写法，空格 / 逗号 / 分号 / 换行都可分隔。
  输入时实时解析，写错的键名单独提示，不影响其它参数生效。
- 参数优先级：`默认值 < 滑动条 < 自定义参数`。
- 新增参数：`pitch_hold_ms`（音高保持时长）、`velocity_floor`（力度下限）、
  `bend_range`（弯音范围）、`tempo`（BPM）、`quantize`（off / 1/4 / 1/8 / 1/16 / 1/32）、
  `transpose`（移调）。
- 界面重排为卡片式分区，三个标签页各自可滚动；输出路径与运行日志收在「输出」卡片里。

### 启动器

- 安装目录下只有一个 `vocal2midi.exe`（C# WinForms，无控制台窗口），负责：
  检查依赖就绪标记 → 缺依赖时弹进度窗口自动安装 → 用 `pythonw -m vocal2midi` 拉起界面。
- 依赖损坏时运行 `vocal2midi.exe --repair` 补装（唯一的恢复入口）。
- 安装时若跳过依赖，第一次启动会自动引导安装，也可以在「⋯ → 安装·修复依赖」重试。

### 修复

- **模型加载卡住几十秒**：demucs 4.x 的 `pretrained.get_model()` 会先尝试
  HuggingFace hub，失败后才回退到本地缓存，国内访问 HF 会长时间挂起。
  现在统一在 `paths.apply_runtime_env()` 里固定 `TORCH_HOME` 并关闭 HF 在线探测
  （`HF_HUB_OFFLINE=1`），模型加载从「挂起 40 秒以上」降到 1.1 秒。
- **权重被下载两次**：`TORCH_HOME` 原先只在一个入口里设置，直接调用
  `separate_vocals()` 时 demucs 会去默认的 `~/.cache/torch` 找权重，
  与 `core.weights` 下载的目录不同，导致缓存失效并回源重下 400 MB。
- `PipelineOptions.params` 声明为 `TranscriptionParams` 但直接传 dict 时不转换，
  导致 `AttributeError: 'dict' object has no attribute 'hold_ms'`。
  新增 `__post_init__` 统一转换，`transcribe_file()` 也接受 dict。
- **参数面板被竖向挤压**：卡片高度不足时每行被压到 14px，滑块和输入框文字被裁切。
  改为每个标签页包裹 `QScrollArea`，参数行固定最小高度。
- **卡片头部按钮错位**：无标题的卡片调用 `add_header_widget()` 时按钮会跑进内容区，
  改为按需惰性创建头部布局。
- **下拉框箭头变成小方块**：QSS 一旦改写 `QComboBox::drop-down`，Qt 就不再绘制内置箭头。
  改为用 QPainter 生成 chevron 图标（深浅两套各一张）并通过 `image:` 引用。
- **启动器重定向输出时没有任何输出**：`AttachConsole` 会抢走已重定向的 stdout 句柄；
  现在检测到重定向就不再附加父控制台，并改用异步管道读取子进程输出。
- 权重下载失败时错误信息里的「实际大小」永远是 0（先 unlink 再 stat），已修正。

### 移除

- **命令行界面**：删除 `src/vocal2midi/cli.py`。启动器保留隐藏的 `--check`
  （供安装器读取环境报告），不作为面向用户的功能。
- **源码运行方式**：删除 `start.bat` / `start.sh`，程序只提供安装版。
- 旧扁平模块 `src/main.py` / `src/gui.py` / `src/separation.py` /
  `src/transcription.py`。现在只有 `src/vocal2midi/` 一个包。
- `src/bootstrap.py` / `src/bootstrap_dialog.py` / `src/install_pyside6.py`
  （功能并入 `core.installer`）。
- 不再打包 `models/` 权重目录与 79 MB 的 ffmpeg-static 二进制。

### 升级注意

- 本版本是新的安装包结构，**建议先卸载旧版再安装**（安装目录与依赖位置都变了）。
- 旧版生成的 `out/*.mid` 不会被自动覆盖。
- 依赖装到一半可以取消，下次运行 `vocal2midi.exe --repair` 会接着装。
- 人声分离模型（htdemucs_ft，约 401 MB）在第一次执行分离时才按需下载，有进度也可取消。

## [1.0.0] - 2026-10-17

**摘要：转写引擎从 basic-pitch 换成 SwiftF0。** 在同一段 Demucs 分离好的单人声轨上，
音准中位误差从 25.8¢ 降到 9.2¢、音符 F1 从 0.60 升到 0.83、速度约快 1.8 倍，
并且终于能把颤音和滑音完整写进 MIDI。

### 新增

- `docs/swiftf0-vs-basic-pitch.md`：SwiftF0 与 basic-pitch 的完整实测对比报告，
  含逐帧音准、音符级 F1、音符边界、速度、basic-pitch 的结构性问题分析，以及全部复现命令。
- `docs/swiftf0_vs_basicpitch_pitch.png`：同一段人声的逐帧音高对比图（连续轨迹 vs 半音台阶）。
- `docs/swiftf0_vs_basicpitch_metrics.png`：音准误差累积分布 + 关键指标面板。
- 自建 MIDI 写入器：整数音符 + 音符窗内连续 pitchwheel 弯音，力度由 `loudness_db` 折算，
  不再受 SwiftF0 内置 `export_to_midi()` 的限制（它不写弯音、力度写死 80）。

### 变更

- **转写引擎：basic-pitch → SwiftF0**（14K 参数的 ONNX 模型，16 ms 一帧，MIT 许可）。
  实测对比（210 秒日文歌人声轨，参照 librosa pYIN）：

  | 指标 | SwiftF0 | basic-pitch |
  |---|---|---|
  | 帧级音高中位误差 | **9.2¢** | 25.8¢ |
  | 音准在 ±50¢ 内 | **91.2%** | 80.2% |
  | 八度错误率 | **0.75%** | 4.98% |
  | 音符 F1 | **0.833** | 0.602 |
  | 推理耗时（热） | **1.32 s** | 2.33 s |

  > 音准一栏是两端都「落盘成 MIDI 再回放」后的结果，口径一致；直接比较原始帧级 F0
  > 时 SwiftF0 是 7.1¢、basic-pitch 是 25.8¢，后者几乎不受弯音影响，说明差距来自模型本身而非 MIDI 量化。

- `transcribe_to_midi()` 的签名与事件格式 `(start_s, end_s, pitch_midi, amplitude, [bend…])`
  保持不变，`main.py` / `app.py` 的调用处一行未改。
- `--min-note-len` / `min_note_length_ms` 默认值 **100 → 50**：SwiftF0 的音符分段自带噪声地板，
  50 ms 是对齐实测最优的那一档。
- `--onset` 的含义从 basic-pitch 的 onset 阈值改为映射到 SwiftF0 的 `pitch_hold_ms`
  （`30 × onset / 0.5`，默认 0.5 → 30 ms）。**注意这是行为变化**：现在调高 `--onset` 会让音符更长更少，
  而不再是「更严格地要求起音」。
- 命令行参数分组标题 `basic-pitch 转写参数` → `SwiftF0 转写参数`。
- 依赖大幅瘦身：`basic-pitch>=0.4.0` → `swift-f0[audio,midi]>=0.3.0`。
  basic-pitch 会拖进 TensorFlow / ONNX 以及 librosa、scipy、scikit-learn、resampy、
  pretty_midi、mir_eval 一整条链；SwiftF0 只需要 `onnxruntime` + `numpy`（重采样用 `soxr`，写 MIDI 用 `mido`）。
- README、`docs/pipeline.svg`、`start.bat` 中的引擎说明与依赖检测同步更新。
- `start.bat` 移除已无意义的 Python 3.13 专用 ONNX 安装分支（不再有 TensorFlow 依赖冲突）。

### 修复

- 曲名为中文/日文时写出 MIDI 会抛
  `UnicodeEncodeError: 'latin-1' codec can't encode characters`。
  MIDI 的 meta 文本按规范是 latin-1，现降级为 ASCII 后的 track name。
- Python 3.13 上不再需要「先装 onnxruntime、再 `pip install --no-deps basic-pitch`」的特殊步骤，
  直接 `pip install -r requirements.txt` 即可。

### 移除

- 对 basic-pitch 的运行时依赖。代码不再 import 它；若想保留旧输出做对比，
  可另行 `pip install basic-pitch`。

### 升级注意

```bash
pip install -r requirements.txt
```

- 旧版生成的 `out/*.mid` 不会被自动覆盖，重新跑一次转写即可得到新结果。
- 如果你习惯用 `--min-note-len 150` 压制碎音，换成 SwiftF0 后建议改为 `--onset 0.8 --min-note-len 100`。

## [0.1.0] - 2026-10-15

首个版本：一首歌 → 人声 MIDI。

### 新增

- **分离层** `src/separation.py`：Demucs 从混音中剥离人声，
  默认模型 `htdemucs_ft`，支持 `auto` / `cpu` / `cuda` 设备选择与结果缓存。
- **转写层** `src/transcription.py`：basic-pitch 把单人声轨转成 MIDI 音符（含 pitch bend），
  同时导出音符明细 CSV。
- **命令行入口** `src/main.py`：编排「分离 → 转写 → 落盘」，支持 `--vocals` 跳过分离、
  `--onset` / `--frame` / `--min-note-len` / `--f0-min` / `--f0-max` 调参。
- **网页界面** `src/app.py`：Gradio 界面，带分段进度条、人声轨试听、MIDI 与 CSV 下载；
  Demucs 模型与计算设备可切换。
- 关闭页面后自动释放端口：页面每 5 秒发心跳、关闭时用 `sendBeacon` 告辞，
  服务端看门狗确认「曾有页面 + 无任务 + 超时」后退出进程。
- `start.bat` / `start.sh` 一键启动：自动选解释器、建虚拟环境、装依赖、开界面。
- 分层约定：两个入口只调用两层的公开接口，换转写引擎时只改 `transcription.py` 内部。

[3.1.1]: https://github.com/zarakane1337-arch/vocal2midi/releases/tag/V3.1.1
[3.0.0]: https://github.com/zarakane1337-arch/vocal2midi/releases/tag/V3.0.0
[2.0.0]: https://github.com/zarakane1337-arch/vocal2midi/releases/tag/V2.0.0
[1.0.0]: https://github.com/zarakane1337-arch/vocal2midi/releases/tag/V1.0.0
[0.1.0]: https://github.com/zarakane1337-arch/vocal2midi/releases/tag/V0.2.0

<!--
0.1.0 是首个版本，仓库里没有为它单独打过标签：最初那次发布用的是 V0.2.0
（提交 8c35b8f「更新了UI界面，增加高级选项卡」），CHANGELOG 里 0.1.0 这一节
描述的内容就包含在那次发布里。所以上面的链接指向 V0.2.0 是有意为之，
不是笔误 —— 请不要改成 V0.1.0，那个标签从未存在过。
-->
