# HTDemucs 原生分离：可行性、拆图与验收

> 历史技术记录：以下描述桌面迁移前的 CLI 数值验收。v3.2.0 的当前入口、默认分离图以及运行限制见[仓库首页](../../README.md)。固定窗口的偏差仍未消除。

## 结论与证据

**已完成固定窗口 ONNX 导出和 Windows x64 CPU 原型接入；严格数值验收未通过，不替代现行 Python 分离器。** 当前 Python 默认 `htdemucs_ft`，也提供 `htdemucs` 和 `mdx_extra_q`；本方案不把后者视为同一架构。适用仓库契约：ADR 0002（批次串行，复用分离器）、0003（真实心跳，无 ETA）、0004（离线优先）、0005（取消优先于提交）。

本机 `~/.cache/torch/hub/checkpoints` 有 `955717e8`（普通版）及 `f7e0c4bc`、`d12395a8`、`92cfc3b6`、`04573f0d`（微调包）五份权重。用 `Get-FileHash` 核对 SHA-256 前缀并从本地可信 checkpoint 只读解析元数据；全部都是 HTDemucs、44.1 kHz 双声道、训练窗口 39/5 秒（343980 个采样）、FFT 4096、CaC 开启、无稀疏注意力。使用现有 Demucs 4.1.0、Torch 2.9.1+cu128 和 ORT 1.31.0；开发侧另将 onnx 1.20.1 安装到仓库缓存。采用旧导出路径（dynamo=False，opset 18），无需 onnxscript。未下载模型，数值验证仅使用固定合成张量。导出应仅加载可信权重：原加载器使用 `torch.load(..., weights_only=False)`。

`remote/htdemucs_ft.yaml` 的源权重是单位矩阵，模型源顺序是 drums、bass、other、vocals；现有程序只消费 vocals，故对有限输出，微调版只需运行第四个模型 `04573f0d-f3cf25b2.th`。对齐原版随机位移时，必须使用这个子模型原本拿到的第 4 次随机抽样，或让两边接收同一组显式位移；不能把同一种子下的第 1 次当成第 4 次。普通版另导出 `955717e8-8726e21a.th`，不能以普通版的通过代替默认版本通过。

## 固定窗口实数图

1. **C++ 前处理**：解码、声道转换并重采样到 44100 Hz；按 `api.py:separate_tensor` 用双声道平均参考计算整曲 mean 与样本标准差（外层 epsilon 1e-8），再施加位移和切片。按 `apply.py` 的 `TensorChunk.padded` 用可用上下文补齐、越界处补零；尾段不可简单右补零。
2. **图输入**：波形 FP32 `[1,2,343980]` 和 CaC FP32 `[1,4,2048,336]`（L.real、L.imag、R.real、R.imag）。C++ 按 `htdemucs.py:_spec`、`spec.py:spectro` 做周期 Hann、正交归一化的 FFT 比例（1/sqrt(4096)，以 FP32 对拍）、hop=1024；外层反射补齐左 1536、右 1620，再中心反射补齐 2048；去 Nyquist，截取从帧 2 开始的 336 帧。
3. **ONNX 图**：保留模型内部频域/时域各自的标准化（样本标准差和 1e-5）、双编码器、交叉注意力、跳接、双解码器及反标准化。将 `HTDemucs.forward` 拆在 `_magnitude` 之后、`_mask` 之前和时域反标准化之后；首次可保留全源输出，再验证按源索引 3 切到频域 `[1,4,2048,336]`、时域 `[1,2,343980]`。固定 B=1、eval、FP32、CPU；模型必须和 Python 对拍使用同一权重与预处理张量。
4. **C++ 后处理**：CaC 是对复谱的直接预测，不调用 Wiener 或混音掩蔽。补 Nyquist 零频格及前后各 2 个零帧，按 `_ispec` 复原窗口归一化、Hann 平方和校正、中心裁切，取 `[1536,1536+343980)`；再加时域输出。按 `center_trim` 恢复实际段长，使用 25% overlap（stride=257985），累加三角窗并逐样本除以权重和，反位移、恢复整曲振幅。现行原型写出 44.1 kHz 双声道 PCM_16 WAV；尚未证明它与 Python `soundfile` 的 PCM_16 输出逐样本一致，舍入可能相差 1 LSB。

**主要风险**：直接导出完整 `forward` 会牵涉复数 STFT/iSTFT；仅使用实数张量的图仍可能卡在注意力导出（SDPA、多头注意力快速路径）、动态 padding/切片、形状推导或 ORT CPU 内存峰值。逐个记录失败节点；优先禁用快速路径，核对固定形状；必要时等价展开注意力至 MatMul/Softmax 再做对拍。不要为了绕过问题默认缩短窗口或更换模型，否则会改变分离结果。

## 下一步与通过条件

- 开发导出使用固定版本 `onnx` wheel；原生运行时不依赖 Python。用固定种子的噪声、脉冲和全零做输入，仅比较数组，不播放。比较 Torch wrapper 重建与原 Torch 模型、ORT CPU 的两个分支与重建输出。门槛保留：每个输出均全有限，且相对 L2 ≤ 1e-4（参考接近零时改用绝对 RMS ≤ 1e-5）；记录峰值差及失败位置。
- 用同一参考输入逐层比对 C++ CaC、iSTFT、单窗口、人声全曲结果；覆盖不足一段、恰好一段、跨段和尾段，使用 `shifts=0` 和指定非零位移分别测。通过条件：采样率、声道、样本数一致，无 NaN/Inf；最终浮点输出相对 L2 ≤ 1e-3（参考接近零时改用绝对 RMS ≤ 1e-5）；静音无明显数值噪声。再用获准本地素材评估分离质量，记录 CPU 时间、峰值 RSS 和发布体积，不以仅有合成输入的数值通过宣称真实曲目性能。
- 会话跨曲目复用、单曲串行；以窗口完成确认心跳，在窗口间和提交前检查取消。验收应覆盖尾段取消清理暂存文件、重跑取消仍保留此前正式产物、无缓存时明确报错且不联网。导出工件记录 checkpoint SHA-256、wrapper、opset、推理提供程序、版本及维度；发布前另核对权重发布条件。
- **回退**：若图节点或精度无法达标，通过明确的输入/输出契约继续使用既有 Python 分离，C++ 只接收人声轨做转写；不能导出默认模型时不要静默降级到普通版或 `mdx_extra_q`。若拆图不值得维护，再独立评估完整 Torch C++ 部署的依赖、模型格式和安装体积，不能直接把 Python 序列化的 `.th` 当作可加载的原生部署模型。

## 已执行的诊断与验证

现行候选是 `.cache/demucs/alt2.onnx`（174,458,575 字节，SHA-256 `024cdca7829778cf3566807f4fb5fb6917d7c377ca466a6d208f3e18adc36eb4`），由 `native/tools/export_demucs.py` 生成。脚本在加载前核验指定人声 checkpoint 的完整 SHA-256；导出至暂存文件，经 `onnx.checker.check_model(full_check=True)` 后才替换目标。

| 图 | 归一化导出方式 | 边界脉冲时域相对 L2 | 边界脉冲频域相对 L2 | 边界脉冲 ORT 重建相对 L2 |
|---|---|---:|---:|---:|
| `vocals.onnx`（初版对照） | 旧导出器默认分解 | 0.155653 | 0.00519711 | 0.14851 |
| `alt.onnx`（第一轮） | 输入统计和普通 GroupNorm 采用先中心化、FP64 累积 | 0.00447512 | 0.00106393 | 0.00429241 |
| `alt2.onnx`（第二轮） | 另外覆盖 10 个 MyGroupNorm，保留其转置行为 | 0.00188038 | 3.98922e-5 | 0.00179399 |

改写归一化可显著减小误差，但不证明残余误差已定位。保留 FP32 图输入和输出，中间归一化使用 FP64。对应日志：`ort-check.log`、`ort-check-alt.log`、`ort-check-alt2.log`、`export-alt2.log`，均在 `.cache/demucs/`。

`cpp-check.log` 的完整 C++ 对拍退出码 **1**。全零在所有检查中误差为零；随机张量的 C++ 频谱、iSTFT、重建相对 L2 分别为 **1.62967e-7、1.46507e-7、6.33864e-5**，均通过。边界脉冲的 C++ 频谱和 iSTFT 相对 L2 分别为 **8.13238e-8、1.57983e-7**，通过；C++ 重建相对 L2 为 **0.00180357**（RMS 2.36331e-7，峰值 3.95295e-5），超过 **1e-3** 的门槛。ORT 侧同一输入时域分支也未达到 **1e-4**。常规 CTest 的 4 项均通过（见 `ctest.log`），不等同于数值对拍通过。

## PowerShell 复现（仓库根目录）

开发机已有 `.venv` 及可信本地 checkpoint。离线时将导出依赖 wheel（ONNX 及其依赖）放入本地目录，再执行第一条；缓存已装好则跳过第一条。配置时可使用 CMake 缓存中的匹配 ORT C API 头文件；离线且未缓存时改用匹配 SDK 的头文件路径。以下为复现命令，勿把命令能成功运行等同于严格验收通过。

```powershell
.venv/Scripts/python.exe -m pip install --no-index --find-links .\wheelhouse --target .cache/demucs/deps onnx==1.20.1
$env:PYTHONPATH = (Resolve-Path .cache/demucs/deps).Path
.venv/Scripts/python.exe native/tools/export_demucs.py .cache/demucs/alt2.onnx

cmake -S native -B .cache/demucs/build -G "MinGW Makefiles" "-DCMAKE_BUILD_TYPE=Release" "-DV2M_ORT_INCLUDE=$PWD/.cache/native-ort/include" "-DPython3_EXECUTABLE=$PWD/.venv/Scripts/python.exe"
cmake --build .cache/demucs/build --parallel
ctest --test-dir .cache/demucs/build --output-on-failure
.venv/Scripts/python.exe native/tools/check_demucs.py .cache/demucs/alt2.onnx --native .cache/demucs/build/demucs_probe.exe
# 数值验收目前预期为 1，不是 0。
```

实验 CLI（只用获准处理的本地文件；输出目录必须不存在且父目录已存在）：

```powershell
.cache/demucs/build/vocal2midi_native.exe --mix .cache/demucs/alt2.onnx .venv/Lib/site-packages/swift_f0/model.onnx "C:/path/to/local-mix.wav" ".cache/demucs/new-output"
```

`--mix` 只接收 44.1 kHz 单声道或立体声 WAV，分离不施加随机位移，不等价于现行 Python 的 `shifts=1` 默认路径。检测到音符时在新目录生成 `vocals.wav`、`vocals.mid`、`vocals_notes.csv`；无音符返回 3 且不写文件。原型尚未验证真实曲目质量与性能预算，未接入 Python 桌面批次、进度或协作取消；不支持用普通版或 `mdx_extra_q` 工件替换此候选。恢复日常路径时直接继续使用原 Python 分离，不调用 `--mix`；初版 ONNX 对照 `.cache/demucs/vocals.onnx` 未覆盖。本文可由 `.cache/demucs/separation.pre-results.md` 恢复（原 SHA-256 `4f4d9450f87294abee796bd55abb69e08e17cad591572cd1699cbf72d3fd3e02`）。
