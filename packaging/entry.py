"""PyInstaller 打包入口：MidwayHud.exe。

与 `python -m midway_hud` 等价，参数原样透传给 midway_hud.app:main，
例如 `MidwayHud.exe --check` / `--capture-sample samples\\combat.bmp`。
"""
from __future__ import annotations

import multiprocessing
import sys
from pathlib import Path

# 源码运行时（未打包）也能直接跑：把 src/ 加进 sys.path。
# PyInstaller 打包时 spec 的 pathex 已包含 src，此段无副作用。
_SRC = Path(__file__).resolve().parent.parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from midway_hud.app import main  # noqa: E402

if __name__ == "__main__":
    # Windows frozen 下 multiprocessing 子进程需要；当前代码未用
    # multiprocessing，留作保险，避免将来引入时 exe 无限自启动。
    multiprocessing.freeze_support()
    raise SystemExit(main())
