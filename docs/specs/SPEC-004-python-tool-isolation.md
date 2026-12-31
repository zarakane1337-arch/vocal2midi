---
id: SPEC-004
title: 隔离开发工具并重组可选 Python 依赖清单
status: done
priority: P1
depends-on:
  - SPEC-001
source:
  - docs/requirements.md#FR-6
  - docs/requirements.md#FR-7
owner: codex
---

# SPEC-004: 隔离开发工具并重组可选 Python 依赖清单

## 背景

旧 `requirements.txt` 把产品运行依赖和开发/导出依赖混在一起，容易让用户误以为 Python 仍是当前产品前置条件。保留的 Python 脚本必须有清晰用途和显式依赖边界。

## 范围

- 包含：删除旧产品运行用途的根 `requirements.txt`。
- 包含：按开发测试、模型导出、打包/审查用途拆分可选 requirements 文件。
- 包含：标注保留 Python 脚本的用途、调用方式和依赖。
- 包含：确保用户入口和默认构建不读取这些清单。
- 不包含：删除必要的模型导出、打包或第三方审查脚本。
- 不包含：把可选 Python 工具改写成 C++ 或 PowerShell。

## 验收标准

- [x] AC-1：旧 `requirements.txt` 不再作为产品运行依赖入口。
- [x] AC-2：开发测试、模型导出、打包/审查依赖分别有用途明确的清单或等价说明。
- [x] AC-3：每个保留 Python 工具在文档中注明所属清单和显式调用方式。
- [x] AC-4：默认 CMake、桌面程序和用户安装器不读取或安装这些可选清单。
- [x] AC-5：便携包和安装器 payload 不包含 Python 解释器、site-packages 或旧 Python 应用。

## 技术说明

先依据实际脚本 import 和调用关系分类，避免把打包脚本需要的库误删；requirements 文件名和内容应与架构文档保持一致。

## 依赖与风险

- 依赖：SPEC-001。
- 风险：旧脚本之间可能共享依赖；分类后必须分别执行至少一次显式入口检查。

## 验证方式

扫描默认构建和打包命令，运行便携包 payload 静态检查，检查每个可选清单及其文档引用；保存 `git diff --check` 结果。

## 未决问题

- [x] requirements 文件名和每个脚本归属已按实际 import 关系确认，见
  [Python 辅助工具依赖边界](../python-tools.md)。

## 验收结论

AC-1～AC-5 均已完成；依赖拆分、工具映射、默认构建边界和便携包静态检查见
[SPEC-004 验收记录](SPEC-004-acceptance.md)。
