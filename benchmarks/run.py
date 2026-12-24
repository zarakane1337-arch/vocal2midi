#!/usr/bin/env python
"""独立启动脚本：内嵌运行时（python312._pth）不把脚本目录/当前目录加入 sys.path，
这里先手动把仓库根目录加入 sys.path，再进入 `benchmarks.cli`。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
