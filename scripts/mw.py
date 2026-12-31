#!/usr/bin/env python3
"""在未安装包的情况下运行 Magic World CLI。

用法：python scripts/mw.py [--home DIR] <command> ...
脚本会把仓库的 src/ 目录加入 sys.path。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from magic_world.cli import main  # noqa: E402  (必须先加入 src 才能导入)


if __name__ == "__main__":
    raise SystemExit(main())

