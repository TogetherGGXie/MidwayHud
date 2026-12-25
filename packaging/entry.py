"""PyInstaller 打包入口：MidwayHud.exe。

与 `python -m midway_hud` 等价，参数原样透传给 midway_hud.app:main，
例如 `MidwayHud.exe --check` / `--capture-sample samples\\combat.bmp`。
"""
from __future__ import annotations

import multiprocessing
import os
import sys
import traceback
from pathlib import Path

# 源码运行时（未打包）也能直接跑：把 src/ 加进 sys.path。
# PyInstaller 打包时 spec 的 pathex 已包含 src，此段无副作用。
_SRC = Path(__file__).resolve().parent.parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


def launch() -> int:
    # PyInstaller windowed 模式没有标准输出。先给依赖和命令行工具提供
    # 可写的 UTF-8 流，保留 python packaging/entry.py 的终端行为。
    if sys.stderr is not None:
        from midway_hud.app import main
        return main()

    from midway_hud.config import config_dir
    log = config_dir() / "MidwayHud.log"
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        if log.exists() and log.stat().st_size > 2_000_000:
            log.replace(log.with_suffix(".old.log"))
        stream = log.open("a", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        stream = open(os.devnull, "w", encoding="utf-8")
    sys.stdout = sys.stderr = stream
    try:
        from midway_hud.app import main
        code = main()
    except Exception:
        traceback.print_exc()
        code = 1
    if code and not any(arg in sys.argv for arg in (
            "--demo", "--check", "--extract", "--recognize-image",
            "--capture-sample", "--extract-template")):
        import ctypes
        info = f"请查看运行日志：\n{log}" if stream.name != os.devnull else "无法写入运行日志。"
        ctypes.windll.user32.MessageBoxW(None, f"MidwayHud 启动失败。\n{info}", "MidwayHud", 0x10)
    return code


if __name__ == "__main__":
    # Windows frozen 下 multiprocessing 子进程需要；当前代码未用
    # multiprocessing，留作保险，避免将来引入时 exe 无限自启动。
    multiprocessing.freeze_support()
    raise SystemExit(launch())
