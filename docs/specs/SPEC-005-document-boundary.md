---
id: SPEC-005
title: 更新当前文档并标注 Python 旧版历史边界
status: done
priority: P1
depends-on:
  - SPEC-004
source:
  - docs/requirements.md#FR-8
owner: codex
---

# SPEC-005: 更新当前文档并标注 Python 旧版历史边界

## 背景

仓库历史文档仍包含 Python/PySide6/依赖安装流程。保留历史记录是必要的，但当前用户和开发者文档不能继续把已删除的 Python 入口当作现行流程。

## 范围

- 包含：更新当前 README、开发文档和当前 CHANGELOG。
- 包含：删除或改写现行的 Python 启动、安装和依赖说明。
- 包含：在历史 release notes 和旧版说明中明确标注旧版/历史记录。
- 不包含：删除历史版本记录。
- 不包含：修改与本次迁移无关的历史事实。

## 验收标准

- [x] AC-1：当前 README 的用户入口、依赖和构建说明只描述原生路径。
- [x] AC-2：当前开发文档不要求 Python 才能完成默认原生构建。
- [x] AC-3：当前 CHANGELOG 说明 Python 运行链已移除或不再是当前入口。
- [x] AC-4：旧版文档显式标注为历史/旧版，不适用于当前版本。
- [x] AC-5：当前文档中不存在未标注的旧 Python 启动或安装指引。

## 技术说明

使用文档扫描区分当前说明与历史 release notes；保留历史文档中的事实，但避免链接把用户直接带入已删除的运行路径。

## 依赖与风险

- 依赖：SPEC-004。
- 风险：历史文档中的代码示例可能被搜索结果误认为现行步骤，需要标题、首段或迁移提示明确边界。

## 验证方式

扫描 README、当前 docs、CHANGELOG 和历史文档中的 Python/ pip/ PySide6/torch 入口，人工复核上下文和链接有效性。

## 未决问题

- [x] 历史 release notes 和 v3.1 旧版说明均采用文件开头的历史/旧版警告；
  当前 README、CHANGELOG 和开发文档使用原生入口声明。

## 验收结论

AC-1～AC-5 均已完成，扫描结果和历史文档标记清单见
[SPEC-005 验收记录](SPEC-005-acceptance.md)。
