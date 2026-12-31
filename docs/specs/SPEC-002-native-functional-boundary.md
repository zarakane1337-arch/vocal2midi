---
id: SPEC-002
title: 验证原生桌面与 CLI 功能覆盖旧产品运行边界
status: done
priority: P0
depends-on:
  - SPEC-001
source:
  - docs/requirements.md#FR-1
  - docs/requirements.md#FR-3
  - docs/requirements.md#NFR-4
owner: codex
---

# SPEC-002: 验证原生桌面与 CLI 功能覆盖旧产品运行边界

## 背景

删除旧 Python 入口前，需要证明当前原生 Qt/C++/ONNX Runtime 路径已经覆盖确认的产品边界，而不是仅证明某个 CLI 命令可以生成文件。

## 范围

- 包含：原生桌面入口、CLI、队列、取消/重试、设置持久化、UMX-L、纯人声模式、SwiftF0、MIDI/CSV/WAV 导出的回归验证。
- 包含：至少一条授权音频的真实端到端转换。
- 不包含：复刻旧 Python 自动安装器或在线 Demucs 权重下载。
- 不包含：独立干净 Windows 安装认证。

## 验收标准

- [x] AC-1：原生桌面程序可启动并完成 smoke 验证。
- [x] AC-2：队列、取消/重试、失败项隔离和设置持久化有实际验证记录。
- [x] AC-3：纯人声模式和 UMX-L 混音模式均有可审查的原生验证结果。
- [x] AC-4：至少一条授权音频生成预期的 MIDI、CSV；混音模式同时生成 WAV。
- [x] AC-5：用户入口和 CLI 运行不启动 Python、不调用 pip、不自动下载 Python 依赖或模型。

## 技术说明

以当前 `native` CLI、Qt GUI 和已有 CTest/桌面 smoke 为主；验证结果必须关联具体构建目录、模型、输入、输出目录和退出状态。

## 依赖与风险

- 依赖：SPEC-001。
- 风险：模型许可、FFmpeg、Qt 和 ONNX Runtime 必须使用已审查的本地材料；无真值时不能把不同分离模型的音符差异写成准确率结论。

## 验证方式

运行核心 CTest、桌面 smoke/队列检查和授权音频端到端转换，保留日志、输出文件摘要、SHA-256 和退出状态。

## 未决问题

- [x] 最终回归音频集合和每种模式的具体命令参数已记录在
  [SPEC-002 验收记录](SPEC-002-acceptance.md)。

## 验收结论

AC-1～AC-5 均已完成；命令、输入/模型、构建目录、退出状态、产物摘要和
SHA-256 见 [SPEC-002 验收记录](SPEC-002-acceptance.md)。本规格不替代
SPEC-003 的 CPU/CUDA 对照与设备失败回退验收。
