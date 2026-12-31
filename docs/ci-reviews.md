# CI 阶段核查记录

## CI-20261226-01 · 2026-12-26 · Native SPEC-001 baseline · 基线

- 记录 ID：CI-20261226-01
- 结论：已更新
- 触发依据：当前已形成可运行的原生 CMake/C++/核心 CTest 切片；仓库此前没有 `.github/workflows/`，也没有阶段 CI 核查账本。
- 范围：SPEC-001 当前已实现的默认原生构建边界；不把 `desktop_queue` 纳入本次门禁。
- 复核基线：工作树为 dirty；本记录不覆盖用户既有改动。关键输入 SHA-256：`.github/workflows/ci.yml`=`37A279ED9F6CA2D9101D5BC5D97A4052EB40D13AEE35393088849B64A71A9273`；`native/CMakeLists.txt`=`34847D1E7A000EFD1EA43DCFE88A193DA2210979972F01788E32B825201ADD6F`；`native/cmake/Ort.cmake`=`0E368F0B5B0B82F67AB9C502D8E478093F10D210EF83F63AAACDD7FF55301154`；`README.md`=`C38BACEB6E5E4FBEDA59F27C183A38ECF35F0C748B16EDDC0718EAF490A82BF5`；`docs/specs/SPEC-001-native-build-without-python.md`=`24F9612139271137425870480C511965B643B7F502F890EC279CC52E3DA8771F`。
- 已核对票据与覆盖映射：
  - SPEC-001｜CI 影响：待评估｜结论：部分覆盖｜映射：`.github/workflows/ci.yml#native-build`、`.github/workflows/ci.yml#ci-summary`｜命令：`cmake -S . -B build/ci -G "MinGW Makefiles" -DCMAKE_BUILD_TYPE=Release -DV2M_BUILD_DESKTOP=OFF -DV2M_ENABLE_PYTHON_TESTS=OFF -DV2M_ORT_DLL=<downloaded CPU ORT DLL> -DSWIFTF0_MODEL=build/ci/missing-swiftf0.onnx`; `cmake --build build/ci --parallel`; `ctest --test-dir build/ci --output-on-failure`｜paths：`native/**`、`CMakeLists.txt`
- 阻断处理：`desktop_queue`｜解除结论：仍受阻｜关联 workflow 变更：本次使用 `V2M_BUILD_DESKTOP=OFF`，不把桌面 smoke/队列测试写入门禁；本地完整桌面 CTest 中 `desktop_queue` 仍有 CTest 失败、直接运行返回 0 的差异，尚未定位。
- 变更文件：`.github/workflows/ci.yml`、`docs/ci-reviews.md`
- 决策：新增最小原生核心 CI；暂不纳入桌面测试、Python 辅助测试、模型推理测试和发布/打包检查。
- 验证：本地执行以下真实命令并通过：
  - `cmake -S . -B build/spec001-ci -G "MinGW Makefiles" -DV2M_BUILD_DESKTOP=OFF -DV2M_ENABLE_PYTHON_TESTS=OFF -DV2M_ORT_DLL=<existing local CPU ORT DLL> -DV2M_ORT_INCLUDE=<pinned local headers> -DSWIFTF0_MODEL=build/spec001-ci/missing-swiftf0.onnx`（退出码 0）
  - `cmake --build build/spec001-ci --parallel`（退出码 0）
  - `ctest --test-dir build/spec001-ci --output-on-failure`（6/6 通过，退出码 0）
  - `git diff --check`（退出码 0）
- 另行按 workflow 的无显式 `V2M_ORT_INCLUDE` 路径执行了等价命令链：`build/spec001-ci-no-include` 配置、编译和 CTest 均退出 0，6/6 通过；CMake 使用仓库内已缓存/固定哈希的 ORT 头文件下载逻辑。
- 验证：workflow 尚未在 GitHub Actions 实际运行；本地仅完成与 workflow 等价的 MinGW/无 Python/无桌面核心命令链验证。
- YAML 校验：本机没有 `actionlint` 或可用 YAML 解析器，已完成人工结构核对（`permissions`、`concurrency`、job `needs`、`if: always()`、超时和无密钥）；GitHub 端语法与 runner 行为仍待实际运行确认。
- 未验证：GitHub hosted runner 的 MSYS2 安装、ONNX Runtime 下载 URL、Actions 权限和实际 PR required check 行为。
- 待处理：解决 `desktop_queue` CTest 差异；后续阶段再评估桌面 smoke、Python 辅助测试、CPU/CUDA、payload 静态检查和发布门禁。
