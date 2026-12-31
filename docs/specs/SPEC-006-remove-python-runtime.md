---
id: SPEC-006
title: 删除旧 Python 产品运行链并完成无 Python 交付验证
status: done
priority: P0
depends-on:
  - SPEC-003
  - SPEC-005
source:
  - docs/requirements.md#FR-1
  - docs/requirements.md#FR-2
  - docs/requirements.md#NFR-1
  - docs/requirements.md#NFR-2
  - docs/requirements.md#NFR-3
  - docs/requirements.md#NFR-4
owner: codex
---

# SPEC-006: 删除旧 Python 产品运行链并完成无 Python 交付验证

## 背景

前置功能和 GPU/CPU 门槛完成后，才能从主仓库删除旧 Python 产品运行链，并证明原生交付不再依赖 Python。该票据是迁移收口，不是提前删除回归依据。

## 范围

- 包含：记录删除前 Git 提交/发布包并检查工作树。
- 包含：删除旧 Python 产品应用、旧用户运行入口、旧运行时依赖管理和专属依赖清单。
- 包含：保留必要开发、打包、模型导出和显式辅助验证脚本。
- 包含：删除后重新执行无 Python 默认构建、核心测试和 payload 检查。
- 不包含：改写 Git 历史。
- 不包含：删除历史 release notes 或旧版本恢复资产。

## 验收标准

- [x] AC-1：删除前存在可恢复的 Git 提交或发布包，且恢复路径已记录。
- [x] AC-2：旧 Python 产品运行链和旧启动入口已从主仓库删除。
- [x] AC-3：默认原生构建、核心 CTest 和桌面 smoke 在没有 Python、没有 `.venv` 的条件下成功。
- [x] AC-4：便携包/安装器 payload 不包含 Python、`.py` 用户入口、PyTorch、旧 Python 应用或 Python site-packages。
- [x] AC-5：至少一条授权音频端到端转换仍成功，输出格式和日志符合 SPEC-002。
- [x] AC-6：`git diff --check`、构建、测试和 payload 静态检查的命令、输出和退出状态已记录。
- [x] AC-7：当前文档不再把 Python 作为产品运行或默认构建前置条件，历史文档边界符合 SPEC-005。

## 技术说明

执行删除前审查和备份；按依赖关系删除旧产品文件，避免误删 `native/packaging`、`native/tools` 或必要的可选验证脚本；删除后重新扫描 Python 运行入口和 payload。

## 依赖与风险

- 依赖：SPEC-003、SPEC-005。
- 风险：旧 Python 模块可能被测试、脚本或文档隐式引用；删除前需完成引用扫描并将剩余引用分类为可选工具或历史内容。

## 验证方式

在无 Python 条件下执行默认 CMake configure/build/core CTest；运行桌面 smoke 和授权音频转换；检查 payload 文件清单；执行文档和源代码引用扫描；保存完整验证记录。

## 未决问题

- [x] 删除文件清单依据引用扫描确定：`src/vocal2midi/` 旧 Python 产品包、
  `src/vocal2midi/__main__.py` 旧启动入口及根 `pytest.ini` 已删除；
  `native/tools`、`native/packaging`、`native/tests` 等开发/导出/打包脚本保留。

## 验收结论

AC-1～AC-7 均已完成。删除前备份、无 Python 构建、原生 CTest、桌面 smoke、
端到端转换、payload 扫描和文档边界记录见
[SPEC-006 验收记录](SPEC-006-acceptance.md)。
