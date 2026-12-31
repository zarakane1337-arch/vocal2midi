---
id: SPEC-001
title: 让默认原生构建和核心测试脱离 Python
status: done
priority: P0
depends-on: []
source:
  - docs/requirements.md#FR-2
  - docs/requirements.md#NFR-3
owner: unassigned
---

# SPEC-001: 让默认原生构建和核心测试脱离 Python

## 背景

旧 Python 产品运行链仍可能被 CMake/CTest 默认发现或调用。必须先建立不依赖 Python 的默认原生构建边界，才能安全删除旧产品入口。

## 范围

- 包含：默认 CMake 配置、C++ 编译、核心 CTest、桌面 smoke 的 Python 依赖审查和调整。
- 包含：将 Python 测试改为显式可选，不让 Python 或 `.venv` 成为默认构建前置条件。
- 不包含：删除旧 Python 产品代码。
- 不包含：迁移所有 Python 开发、打包或模型导出脚本。

## 验收标准

- [x] AC-1：在没有 Python 解释器和 `.venv` 的条件下，默认 CMake 配置成功。
- [x] AC-2：在没有 Python 的条件下，原生 C++ 编译成功。
- [x] AC-3：核心 CTest 可运行，且不因缺少 Python 跳过或失败。
- [x] AC-4：Python 辅助测试只有在显式启用/调用时才运行。
- [x] AC-5：构建文档明确区分默认原生构建与可选 Python 工具。

## 技术说明

检查 `native/CMakeLists.txt` 中的 Python 查找和测试注册，保留必要的原生测试；使用独立选项或标签隔离 Python 辅助测试，不改变用户运行时 payload。

## 依赖与风险

- 依赖：无。
- 风险：部分现有测试可能仍依赖 Python 或外部 FFmpeg，需要明确标记为可选而不是伪装成核心测试。

## 验证方式

使用不含 `.venv` 的环境变量/路径执行 CMake configure、build 和核心 CTest，并保存命令、输出和退出状态；检查 `git diff --check`。

## 未决问题

- [x] Python 辅助测试采用显式 CMake 选项 `V2M_ENABLE_PYTHON_TESTS`，并为注册的 CTest 用例设置 `python` 标签。

## 实现记录（2026-12-26）

- 状态：`in-progress`。已将 Python 测试注册收口到显式的 `V2M_ENABLE_PYTHON_TESTS=ON`；默认 `OFF` 时不调用 `find_package(Python3)`，也不注册 Python/FFmpeg 辅助用例。
- 已将需要 SwiftF0 模型的 `silent_inference` 改为模型存在时才注册，避免默认构建因开发者 `.venv` 缺失而失败；模型路径仍可通过 `SWIFTF0_MODEL` 显式提供。
- 已更新 README，明确默认原生构建/核心 CTest 与可选 Python 工具的边界，并记录 `python` 标签调用方式。
- 已验证：`cmake -S . -B build/native-umxl-release-review -DV2M_ENABLE_PYTHON_TESTS=OFF ...` 配置成功；`cmake --build build/native-umxl-release-review --parallel` 成功；默认测试清单为 8 个用例且不含 Python；显式 `ON` 配置时 Python 用例出现并带 `python` 标签，随后已恢复默认 `OFF`。
- 早期构建记录中的 `desktop_queue` 失败已在本次干净构建复验中消失；详见下方“验证记录”，AC-1～AC-3 已完成验证。票据现已标记为 `done`，AC-1～AC-5 均已完成。

## 验证记录（2026-12-26）

- 使用受限 PATH（仅 CMake、MSYS2 UCRT64 编译器和 Windows 系统目录；未提供 Python）执行 `cmake -S . -B build/spec001-ac123 -G "MinGW Makefiles" -DV2M_ORT_DLL=... -DV2M_ENABLE_PYTHON_TESTS=OFF`，默认桌面构建配置成功，退出状态 0（AC-1）。
- 执行 `cmake --build build/spec001-ac123 --parallel 2`，原生 CLI、桌面程序及 C++ 检查目标均编译成功，退出状态 0（AC-2）。
- 执行 `ctest --test-dir build/spec001-ac123 --output-on-failure`，8/8 核心用例通过：`umxl_checks`、`provider_report`、`segment_checks`、`pcm_checks`、`split_checks`、`options_checks`、`desktop_smoke`、`desktop_queue`；无 Python 用例注册，退出状态 0（AC-3）。
- `git diff --check` 通过。
