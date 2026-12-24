# UMX-L 模型与代码许可 / model attribution

**Separate model licence.** The VOCAL2MIDI project code remains MIT. The included neural model is an adaptation of an independently licensed weight release, not MIT material.

- Model: Open-Unmix-Pytorch UMX-L vocals, version 1.0.0 (5 July 2021), Fabian-Robert Stöter and Antoine Liutkus (Inria).
- Original record: [Zenodo 5069601, DOI 10.5281/zenodo.5069601](https://doi.org/10.5281/zenodo.5069601); file vocals-bccbd9aa.pth, 113,101,348 bytes. Official MD5: `3c5df52f4b8a742947c7a018a0b2b0bf`; SHA-256: `bccbd9aa5414a5a1c869277dd9e44f1522beca0b2b2639a84fe4eeb911382fe6`.
- Model licence: [Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International](https://creativecommons.org/licenses/by-nc-sa/4.0/) ([complete legal code](https://creativecommons.org/licenses/by-nc-sa/4.0/legalcode.en)). Retain attribution, indicate modifications and apply CC BY-NC-SA 4.0 to the adapted model when sharing. No endorsement is implied. See the licence text for rights, conditions and limitations. The CC weight licence does not change the MIT code licence.
- Adapted revision: FP32 ONNX opset 17 exported on 2026-12-24. Fixed stereo batch = 1, 2049 bins, dynamic spectral frames; the upstream learned parameters unchanged, only shape-safe equivalent forward graph export. External STFT and one-iteration 300-frame residual Wiener/iSTFT are implemented in C++. Validated adapted ONNX SHA-256 `9f260589163b2417225fd02d56610a35851d3f99b30ddf8af007e475f18969b6`, 113,088,585 bytes; the model embeds provenance and licence metadata.
- Reference implementation: [sigsep/open-unmix-pytorch](https://github.com/sigsep/open-unmix-pytorch), openunmix 1.3.0 PyPI package. The C++ DSP implements the same filter algorithm, with numerical precision differences. The upstream MIT code notice is in [umxl-code-license.md](umxl-code-license.md).
- Research-use distribution strategy: no Demucs weights or model binaries in the source-only candidate. The new portable review candidate uses UMX-L and SwiftF0; the UMX-L model licence is noncommercial, and its source/licence conditions remain separate. The portable review candidate is accompanied by exact Qt/MSYS2 and minimal LGPL FFmpeg source and notices. Actual public distribution requires corresponding source availability, appropriate rights and final acceptance. The historical full installer is private; no claim of general public authorization.

合法本地权重可由用户自行准备。模型导出（开发用 Python，不是终端运行时）：

```powershell
python native/tools/export_umxl.py <官方UMXL人声checkpoint> <新ONNX路径>
```

需要 openunmix 1.3.0、PyTorch 2.9.1、ONNX 1.20.1 及其匹配依赖。工具只接受上述官方哈希，不联网下载权重，输出路径必须不存在，并写入独立模型许可与变化信息。不同工具构建可能产生不同字节的 ONNX；先通过 checker、动态帧及实际精度验收，不能冒充本次已验证的工件。
