---
id: SPEC-003
title: 完成 CPU/CUDA 对照与设备失败回退验收
status: done
priority: P0
depends-on:
  - SPEC-002
source:
  - docs/requirements.md#FR-4
  - docs/requirements.md#FR-5
owner: codex
---

# SPEC-003: 完成 CPU/CUDA 对照与设备失败回退验收

## 背景

当前 CUDA 已能运行，但现有证据只有有限样本，尚未证明性能、输出一致性或发布价值。删除旧 Python 回归路径前必须完成交接文件要求的 GPU/CPU 证据闭环。

## 范围

- 包含：同一批 3–5 首授权音频的 CPU/CUDA 对照，每首重复 2–3 次。
- 包含：耗时、音符数量、输出哈希、PCM 差异和内存峰值记录。
- 包含：provider 可用、provider 缺失、严格 CUDA 失败、auto 回退和 CPU 隔离验证。
- 包含：记录 GPU 是否达到 v3.2.1 发布门槛的决策。
- 不包含：预先承诺 CUDA 必须更快或字节等价。
- 不包含：在证据不足时把 CUDA 宣传为加速版。

## 验收标准

- [x] AC-1：形成包含 3–5 首素材、每首 2–3 次重复的 CPU/CUDA 结果表和原始日志目录。
- [x] AC-2：结果表包含设备、provider、耗时、音符数量、MIDI/CSV/WAV 哈希、PCM 差异和内存峰值。
- [x] AC-3：`--device cuda` 缺少 provider 或 DLL 时明确失败并记录原因。
- [x] AC-4：`--device auto` 在 CUDA 不可用时记录原因并回退 CPU。
- [x] AC-5：CPU 构建不加载 CUDA DLL，且其转换路径仍通过。
- [x] AC-6：文档记录 GPU 发布/不发布决策及其证据，不把未验证结果写成通过。

## 技术说明

使用隔离的 CPU/CUDA 构建和运行时目录，固定模型、FFmpeg 参数、输出目录策略和输入素材；保留每次运行日志与产物摘要。

## 依赖与风险

- 依赖：SPEC-002。
- 风险：当前样本显示 CUDA 可能慢于 CPU且输出存在差异；性能和质量门槛需要以实测证据决定，不能自行发明未确认阈值。

## 验证方式

按交接文件的阶段 A/B 流程运行 provider 检查、重复转换和故障注入场景，生成 CSV/Markdown 矩阵并复核退出状态。

## 未决问题

- [x] GPU 速度、音符偏差、PCM 误差和稳定性结果已记录；本次结果不满足
  “GPU 加速/字节等价”的发布判断，GPU 保持显式实验项。

## 验收结论

AC-1～AC-6 均已完成。完整矩阵、逐次 stdout/stderr、provider 输出、故障注入
日志和产物目录位于 `.cache/spec003-evidence/`，摘要见
[SPEC-003 验收记录](SPEC-003-acceptance.md)。
