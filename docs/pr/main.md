# PR：fix: 修复转写、批次与离线安装可靠性问题

- 分支：`main`
- Base：`main`
- 关联 Issue：无
- 本次提交：`6fa80a2` fix: 修复转写、批次与离线安装可靠性问题
- 变更规模：21 个文件，+1241 / -163
- 生成日期：2026-12-16

## 变更说明

修复代码审查发现的转写、批次、安装下载与界面生命周期问题，避免音高错误、产物覆盖、损坏缓存复用和离线安装链路失效。

### 主要改动

- 转写：保留弯音真实帧时间并在 `note_off` 前复位；合并量化后的同音高重叠；统一速度范围与网格计算。
- 参数与设置：支持 `tempo: 96` 写法，拒绝非有限数值并夹到合法范围；设置文件顶层或字段类型异常时安全回退。
- 批次与分离：主名冲突检测不区分大小写；原子创建批次目录；失败记录耗时与真实阶段；按 RIFF `data` 块校验 WAV；多子模型进度连续累计；心跳阶段切换重置阈值并保留 8 个间隔。
- 安装与下载：校验 Range/Content-Range，失败时清理坏分片；缓存与权重使用 SHA-256 校验；隔离每次安装的依赖闭包；强制重装生效；离线包携带 pip 并支持全新运行时引导。
- 界面：依赖安装不再自动联网、安装中阻止关闭和重入；权重下载单飞并可取消等待；输出路径统一解析为绝对路径；系统主题清除显式配色覆盖。

## 改动范围

- [x] 源码
- [x] 测试
- [ ] CI
- [ ] 文档

## 自查

- [ ] 本地运行 lint / test / build

## 验证方式

- `.venv\Scripts\python.exe -m pytest -q`：184 项全部通过
- `.venv\Scripts\python.exe -m compileall -q src tests`：通过
- `git diff --check`：通过
- `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\installer\build_installer.ps1 -SkipCompile`：C# 启动器编译成功，payload 已生成
- 未运行 lint，未执行完整 `setup.exe` 打包

## 关联 Issue

无