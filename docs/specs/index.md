# Python 旧产品运行链移除规格索引

## 票据列表

| ID | 标题 | 状态 | 优先级 | 依赖 | 覆盖需求 | 文件 |
|---|---|---|---|---|---|---|
| SPEC-001 | 让默认原生构建和核心测试脱离 Python | done | P0 | 无 | FR-2、NFR-3 | [票据](SPEC-001-native-build-without-python.md) |
| SPEC-002 | 验证原生桌面与 CLI 功能覆盖旧产品运行边界 | done | P0 | SPEC-001 | FR-1、FR-3、NFR-4 | [票据](SPEC-002-native-functional-boundary.md) |
| SPEC-003 | 完成 CPU/CUDA 对照与设备失败回退验收 | done | P0 | SPEC-002 | FR-4、FR-5 | [票据](SPEC-003-cpu-cuda-acceptance.md) |
| SPEC-004 | 隔离开发工具并重组可选 Python 依赖清单 | done | P1 | SPEC-001 | FR-6、FR-7 | [票据](SPEC-004-python-tool-isolation.md) |
| SPEC-005 | 更新当前文档并标注 Python 旧版历史边界 | done | P1 | SPEC-004 | FR-8 | [票据](SPEC-005-document-boundary.md) |
| SPEC-006 | 删除旧 Python 产品运行链并完成无 Python 交付验证 | done | P0 | SPEC-003、SPEC-005 | FR-1、FR-2、NFR-1、NFR-2、NFR-3、NFR-4 | [票据](SPEC-006-remove-python-runtime.md) |

## 需求覆盖表

| 需求 | 覆盖票据 | 备注 |
|---|---|---|
| FR-1 原生运行入口 | SPEC-002、SPEC-006 | 功能边界验证与最终删除收口 |
| FR-2 默认构建无 Python | SPEC-001、SPEC-006 | 先建立默认边界，再做删除后复验 |
| FR-3 原生功能回归 | SPEC-002 | 覆盖桌面/CLI 和端到端行为 |
| FR-4 CPU/CUDA 对照 | SPEC-003 | 3–5 首、每首 2–3 次重复 |
| FR-5 CUDA 失败与回退语义 | SPEC-003 | provider 缺失、严格失败、auto 回退 |
| FR-6 Python 辅助工具隔离 | SPEC-004 | 保留开发/打包/导出工具，隔离产品运行链 |
| FR-7 依赖清单重组 | SPEC-004 | 删除旧运行用途 requirements，按用途拆分 |
| FR-8 文档与历史版本边界 | SPEC-005 | 当前文档更新，历史记录保留并标注 |
| NFR-1 可恢复性 | SPEC-006 | 删除前保留 Git 提交或发布包 |
| NFR-2 可审查性 | SPEC-006 | 保存命令、输出、退出状态和文件版本 |
| NFR-3 发布边界 | SPEC-001、SPEC-006 | 默认构建与最终 payload 均验证 |
| NFR-4 平台边界 | SPEC-002、SPEC-003、SPEC-006 | 按 Windows x64 原生项目边界验收 |

## 建议实施顺序

```text
SPEC-001 ──> SPEC-002 ──> SPEC-003 ──┐
    │                                 ├──> SPEC-006
    └──────> SPEC-004 ──> SPEC-005 ───┘
```

建议先完成 SPEC-001，再并行推进 SPEC-002 和 SPEC-004；SPEC-003 是删除旧运行链前的 GPU/CPU 门槛，SPEC-005 依赖依赖边界明确，SPEC-006 必须最后执行。

## 状态说明

当前 SPEC-001～SPEC-006 已完成（`done`）。

验收项使用 GitHub Markdown 复选框表示：`[x]` = 已按验收记录实际验证并完成，`[ ]`
= 尚未完成或尚无足够证据。每个规格的详细命令、输出、退出状态和限制见对应的
`*-acceptance.md` 文件；规格状态为 `done` 且所有 AC 为 `[x]` 才表示该规格收口。

## 来源文档

- [需求文档](../requirements.md)
- [架构说明](../architecture.md)
- [决策记录](../decisions.md)
