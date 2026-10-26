"""装依赖的三条路：已经齐了 / 从本地装 / 联网装。

3.1.0 起不再「缺依赖就偷偷联网装」（见 `docs/adr/0004-offline-first-install.md`）：
用户的网络未必到得了 PyPI 或国内镜像，而一个跑到一半失败、又说不清卡在哪
的安装，比一开始就问一句「你有 wheel 目录吗」更糟。

这里只做决定，不做 IO：给定「依赖是否已齐」「用户选的 torch 版本」「有没有
离线目录」，返回一个 `InstallPlan`。界面拿 `headline()` 措辞，`installer`
拿 `source` 选分支——同一个判断只有一份实现。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from .installer import PYTORCH_FLAVORS as _INSTALLER_FLAVORS

# 复用安装器的口味表；import 换个别名是为了让下面的常量名读起来是「本模块的」。
FLAVORS: tuple[str, ...] = tuple(_INSTALLER_FLAVORS)


class Source(str, Enum):
    """依赖从哪儿来。"""

    READY = "ready"
    """已经齐了，不需要安装。"""

    OFFLINE = "offline"
    """从用户给的本地 wheel 目录装，全程不联网。"""

    MIRROR = "mirror"
    """从测速挑出来的国内镜像装。"""


_HEADLINES = {
    Source.READY: "依赖已就绪，不需要安装",
    Source.OFFLINE: "从本地 wheel 目录安装（不联网）",
    Source.MIRROR: "从最快的国内镜像安装",
}

_STEPS = {
    Source.READY: (),
    Source.OFFLINE: ("检查本地 wheel 目录", "安装 torch 与其余依赖", "配置 ffmpeg", "自检"),
    Source.MIRROR: ("测速国内镜像", "下载 torch", "解析并下载其余依赖", "装配", "配置 ffmpeg", "自检"),
}


@dataclass(frozen=True)
class InstallPlan:
    """一次安装要做的事。字段全是给界面与日志看的事实，没有可执行对象。"""

    source: Source
    flavor: str
    offline_dir: Path | None = None
    reason: str = ""

    @property
    def steps(self) -> tuple[str, ...]:
        return _STEPS[self.source]

    def headline(self) -> str:
        return _HEADLINES[self.source]

    def describe(self) -> list[str]:
        """给对话框/日志逐行显示。"""
        lines = [self.headline(), f"torch 版本：{self.flavor}"]
        if self.reason:
            lines.insert(1, self.reason)
        if self.source is Source.OFFLINE and self.offline_dir is not None:
            lines.append(f"本地目录：{self.offline_dir}")
        if self.steps:
            lines.append("步骤：" + " → ".join(self.steps))
        return lines


def plan_install(
    *,
    deps_ready: bool,
    flavor: str = "auto",
    offline_dir: str | Path | None = None,
    force: bool = False,
) -> InstallPlan:
    """决定走哪条路。`flavor` 应当已经解析过（cpu / cu128），这里只做校验。

    目录存不存在不在这里判断：计划器不碰磁盘，`installer` 会在真正开始装之前
    把「目录不存在 / 里面没有 wheel」讲清楚。
    """
    resolved = (flavor or "auto").strip().lower()
    if resolved not in FLAVORS:
        resolved = "cpu"

    if offline_dir:
        return InstallPlan(
            source=Source.OFFLINE,
            flavor=resolved,
            offline_dir=Path(offline_dir),
            reason="用户指定了本地 wheel 目录，不做任何下载",
        )

    if deps_ready and not force:
        return InstallPlan(source=Source.READY, flavor=resolved, reason="依赖检查通过")

    reason = "已按要求重新安装" if force else "缺少依赖"
    return InstallPlan(source=Source.MIRROR, flavor=resolved, reason=reason)
