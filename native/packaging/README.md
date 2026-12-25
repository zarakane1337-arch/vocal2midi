# 离线组装 Windows x64 本地验收包

桌面程序、CLI、ORT DLL、Qt 及其依赖、qwindows/qoffscreen 平台插件、FFmpeg、UMX-L 与 SwiftF0 模型是运行负载。组装器只读取指定本地文件，不拉取模型，不复制用户音频、缓存、Git 历史或 Python 环境。目标目录必须不存在。以下是开发机示例，不是终端用户依赖表。

```powershell
$qt = '.cache/native-qt-dev/ucrt64'
$site = '.venv/Lib/site-packages'
$release = Join-Path (Resolve-Path .) ("build/native-release-" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
$payload = Join-Path $release 'portable'
$ff = (Get-Command ffmpeg).Source
$swiftLicense = (Get-Item "$site/swift_f0-*.dist-info/licenses/LICENSE").FullName
$umxl = "C:/path/to/verified/umxl-vocals-core.onnx"
python native/packaging/build_portable.py --private-local-models --bin build/native-umxl-rc/native --qt $qt --toolchain C:/msys64/ucrt64 --ffmpeg $ff --swift "$site/swift_f0/model.onnx" --umxl $umxl --ort-notices "$site/onnxruntime" --swift-license $swiftLicense --output $payload
if ($LASTEXITCODE) { throw '组装失败' }
& 'C:/path/to/ISCC.exe' "/DSourceDir=$payload" "/DOutDir=$release" native/packaging/native.iss
if ($LASTEXITCODE) { throw '安装器构建失败' }
Get-FileHash "$release/*setup.exe" -Algorithm SHA256
```

构建脚本需开发用 Python 3.11+、GNU objdump、MSYS2 UCRT64 布局的 Qt SDK 及 Inno Setup 6。便携目录的 SHA256SUMS.txt 记录文件哈希；可直接运行其中的 VOCAL2MIDI.exe，不依赖机器上的 Python。不要把模型导出、测试或组装工具打进应用。

以上命令是历史私有验收构建，不得把使用 Gyan Full Build 的产物当作公开候选。以下新增精简 FFmpeg、精确第三方对应源码与许可审查的便携候选流程。本次 v3.2.0 为 CPU 便携版，维护者已同意独立干净 Windows 未实测是已知限制而非发布阻断条件；如另发安装器需独立复核。GPU 版计划 v3.2.1，未随当前包提供 GPU provider。仍需按各自许可证提供配对源码与复核实际权利。

可选的授权录音回归：先备好只读基线（MIDI、CSV、WAV）和空输出目录，然后运行 `python native/tests/compare_user_recording.py --package <portable> --input <授权本地音频> --baseline <基线目录> --output <空目录> --backend umxl --expected-notes <已确认音符数>`。比较基线须与当前所选后端和参数对应；如选择旧 Demucs，显式使用 --backend demucs --model <合法本地 ONNX>。

## 仅原生源码发布候选

应用源码候选不含第三方二进制和模型权重；这不等于对本仓库全部历史文件或第三方构建工件作合法性背书。开发机上的旧 Python 程序、用户录音、历史发行 EXE 均不需要删除。不要用完整工作目录或旧 Git 历史直接装 ZIP。

从仓库根目录运行：

```powershell
python native/packaging/build_source.py build/VOCAL2MIDI-v3.2.0-UMXL-source.zip
```

此工具通过路径与扩展名白名单包含原生 CMake、界面、核心、开发测试与说明文件以及项目许可。它不包含 EXE/DLL、模型、媒体、历史数据、缓存或 Git 内容。自动校验 ZIP 并生成 SHA-256 文件。源码使用者需自行准备 SDK、匹配的 ORT 与有权使用的本地 ONNX 模型；GUI 支持手动设置这些路径。纯人声模式不需要任何分离模型。

本地完整包仍必须显式传入 `--private-local-models`，并包含项目 LICENSE、依赖声明和 VC 运行库要求。这不是公开安装包生成方式。UMX-L 权重与代码的许可独立；Demucs 研究后端只使用用户提供的合法权重，该项目代码的 MIT 许可证不能当作训练权重再分发许可；旧 Gyan Full Build 的对应源码及分发义务未完成，不复用该旧包。

## 精简 FFmpeg 配对便携候选（新增）

使用 MSYS2 UCRT64 Bash、GCC 15.2.0-8 与官方 FFmpeg 9.0.3 已验证签名的源归档，按 native/packaging/build_ffmpeg_audio.sh 在新的目录构建；实际 LGPL 2.1+，只启用本地文件解码和 PCM16 WAV 输出，不支持网络或视频转码。精简构建自身不编码 MP3 等压缩格式；开发测试可以显式使用独立全功能 FFmpeg 生成静音测试夹具。运行 python native/tests/ffmpeg_audio_decode.py <minimal-ffmpeg> <fixture-encoder> <portable-GUI> <swift-model>，验证八类容器、错误拒绝与取消。

python native/packaging/build_review_bundle.py --prior-payload <audited-prior-portable> --bin <native-release-bin> --audit <verified-audit-directory> --output <new-output> --ffmpeg-build <minimal-build> 只复制已比对的二进制和许可，严格核对 19 个历史签名对应源码包及 PKGBUILD 与实际二进制 BUILDINFO 的一致性；不读取用户音频。审查目录需要 inventory-with-notices.json、source-results.json、corresponding-msys2-source、build-metadata、exact-msys2-notices、完整 CC 法律文本及已验证 FFmpeg 源码材料。也可显式 --external-ffmpeg 不附 FFmpeg。不要重用不完整审查材料或手工绕过检查。见 [对应源码审查](../../docs/release-notes/v3.2.0-third-party-sources.md)。

发布时便携 binary ZIP、VOCAL2MIDI-v3.2.0-UMXL-third-party-sources.zip、VOCAL2MIDI-v3.2.0-UMXL-source.zip 及 SHA256 清单须同页提供，保持同等访问条件，不能只放二进制或普通上游主页链接。用户可替换兼容 Qt LGPL 动态库及独立 FFmpeg；UMX-L 模型许可 CC BY-NC-SA 4.0，应用 MIT。当前已提供对应的 `VOCAL2MIDI-v3.2.0-UMXL-Windows-x64-setup.exe`。安装器包含上述便携负载，并在启动安装时检测 VC v14 x64 运行库；缺少时从微软官方 aka.ms 地址下载并静默安装，绝不把 CRT DLL 复制进应用目录。
