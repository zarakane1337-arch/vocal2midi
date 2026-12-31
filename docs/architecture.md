# Python 旧运行链移除架构说明

## 1. 目标架构

当前产品运行链采用 Qt 6/C++17 桌面程序 + 原生 CLI + ONNX Runtime + 随包 FFmpeg。用户运行时不启动 Python，不通过 pip 安装依赖，也不自动下载 PyTorch、Demucs 权重或模型。

Python 仅保留在开发侧，用于模型导出、打包/审查和显式辅助测试；这些脚本不属于产品运行链，也不应被默认 CMake 配置或用户入口隐式调用。

## 2. 边界划分

### 2.1 产品运行链（需要移除旧 Python 实现）

- 已从主工作树移除的 `src/vocal2midi/` 旧 Python 应用入口、PySide6 UI、批处理和运行时依赖管理；
- 已删除的旧 Python 启动器和 `python -m vocal2midi` 路径；
- torch/demucs/onnxruntime/PySide6 的用户侧安装、自检和依赖下载逻辑；
- 仅服务于旧 Python 产品运行链的依赖清单、测试入口和现行使用说明。

### 2.2 开发侧保留内容

- `native/packaging/` 中用于便携包、源码包、CUDA 运行时和第三方审查的脚本；
- `native/tools/` 中用于模型导出、ONNX 检查和数值对拍的脚本；
- 明确标记为可选的 Python 辅助测试和 benchmark；
- 历史 release notes 和旧版说明文档，但必须标明不可作为当前版本入口。

## 3. 默认构建流程

默认 CMake 配置只构建 C++ 核心、原生 CLI、桌面程序及 C++ 核心测试。不得因为 Python 不存在而配置失败。Python 测试应通过显式选项、单独测试标签或独立命令运行，不得成为默认 CTest 的隐含前置条件。

原生运行时依赖由 CMake 显式接收：

- Qt 6 SDK；
- 匹配的 ONNX Runtime C API 头文件和 DLL；
- SwiftF0、UMX-L 或用户提供的 Demucs ONNX 模型；
- 随包或显式指定的 FFmpeg；
- CUDA 场景下隔离的 GPU ONNX Runtime、CUDA/cuDNN DLL。

这些依赖不通过 Python 包安装器解析。

## 4. 设备策略

- CPU 是默认设备，CPU 构建不得依赖 CUDA DLL；
- 严格 CUDA 模式缺少 provider 或 DLL 时失败并给出实际 provider/原因；
- auto 模式记录 CUDA 不可用原因后重建 CPU 会话；
- CUDA 只有在完成重复对照矩阵和发布门槛决策后，才能确定是否作为 v3.2.1 发布能力。

## 5. 依赖清单结构

删除旧产品运行用途的根 `requirements.txt`，改为按用途分离的可选清单。建议的边界如下：

- `requirements-dev.txt`：显式 Python CTest 与本地音频/模型辅助验证；
- `requirements-export-demucs.txt`：Demucs checkpoint → ONNX 导出与数值检查；
- `requirements-export-umxl.txt`：Open-Unmix/UMX-L checkpoint → ONNX 导出；
- `requirements-packaging.txt`：图标生成、打包、源码包与第三方审查辅助工具。

每份清单都必须明确“仅开发用途”，不得被用户安装器或默认原生构建读取。

## 6. 打包边界

便携包和安装器只包含原生可执行文件、Qt/ORT/FFmpeg 运行时、模型（在合法且明确的分发范围内）、插件、许可证和清单。必须排除：

- Python 解释器；
- Python site-packages；
- 旧 Python 应用源码；
- `.py` 用户运行入口；
- PyTorch、torchaudio、Demucs Python 包和旧权重缓存。

打包脚本本身可以由开发者用 Python 执行，但不能进入 payload。

## 7. 回归策略

删除旧 Python 产品运行链前，先完成原生 CPU/CUDA 对照、严格 CUDA 失败/auto 回退和核心桌面/CLI 验收。删除后，保留必要的模型导出与辅助对拍工具，以便后续模型变更仍可验证；历史 Python 产品通过删除前 Git 提交或发布包恢复，不在主分支保留可运行旧入口。

## 8. 迁移顺序

1. 完成 CPU/CUDA 证据矩阵和设备回退测试；
2. 完成原生默认构建不依赖 Python 的 CMake/CTest 调整；
3. 迁移和拆分可选 requirements；
4. 记录删除前 Git 提交/发布包并检查工作树；
5. 删除旧 Python 产品运行链；
6. 更新当前文档和历史文档标记；
7. 在无 Python 条件下重新配置、构建、测试和检查 payload。
