"""神秘洗牌（开箱子小游戏）集成。

不重复造轮子：默认集成开源项目 wilfredting/midway-shuffle-helper
（MIT，C# 独立悬浮窗，只读屏幕像素），备选 kayadibi1/dota-mystery-shuffle
（MIT，Python）。本模块负责检测/启动/停止/下载指引，不复制其代码、
不分发其二进制。另提供手动棋盘兜底：展示期标记、洗牌点选交换、
按期望价值排序——CV 工具不可用时也能用，且合规风险最低。

规则（社区实测）：4×6 共 24 箱，固定池 1 爱心 / 4 属性书 /
12×500 金 / 7×150 金；6 秒展示、7 轮洗牌、每人开 3 箱。
"""
from __future__ import annotations

import os
import subprocess
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path

REWARD_POOL = {"heart": 1, "tome": 4, "gold500": 12, "gold150": 7}
REWARD_LABELS = {"heart": "爱心(+1命)", "tome": "属性书(+3全属性)",
                 "gold500": "500金", "gold150": "150金", "unknown": "未知"}
REWARD_VALUE = {"heart": 100000, "tome": 900, "gold500": 500, "gold150": 150,
                "unknown": 0}

COMPANIONS = [
    {
        "id": "midway-shuffle-helper",
        "name": "Midway Shuffle Helper",
        "repo": "https://github.com/wilfredting/midway-shuffle-helper",
        "releases": "https://github.com/wilfredting/midway-shuffle-helper/releases",
        "license": "MIT",
        "exe_names": ["MidwayShuffleHelper.exe"],
        "note": "C# 独立悬浮窗，自动识别游戏窗口；黄=大金币 蓝=书 红=爱心；Ctrl+Alt+F11 暂停",
    },
    {
        "id": "dota-mystery-shuffle",
        "name": "Midway: Mystery Shuffle helper",
        "repo": "https://github.com/kayadibi1/dota-mystery-shuffle",
        "releases": "https://github.com/kayadibi1/dota-mystery-shuffle/releases",
        "license": "MIT",
        "exe_names": ["Midway.exe"],
        "note": "Python 实现，显示全部 24 个奖励位置；展示期按 F8 开始追踪",
    },
]


def find_companion_exe(configured: str = "") -> Path | None:
    """在配置路径与常见位置查找已下载的追踪器 exe。"""
    candidates: list[Path] = []
    if configured:
        candidates.append(Path(configured))
    home = Path.home()
    for companion in COMPANIONS:
        for exe in companion["exe_names"]:
            candidates += [
                home / "Documents" / companion["name"] / exe,
                home / "Downloads" / exe,
                Path.cwd() / exe,
                Path.cwd() / "tools" / exe,
            ]
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


class CompanionManager:
    """管理外部开源追踪器进程。默认不自动启动，用户点击才启动。"""

    def __init__(self, configured_path: str = "") -> None:
        self.configured_path = configured_path
        self._proc: subprocess.Popen | None = None

    def status(self) -> dict:
        exe = find_companion_exe(self.configured_path)
        running = self._proc is not None and self._proc.poll() is None
        return {
            "installed": exe is not None,
            "exe": str(exe) if exe else None,
            "running": running,
            "companions": COMPANIONS,
            "warning": ("屏幕追踪属于灰色地带：Valve 未发布第三方白名单，"
                        "是否使用由你决定。工具只读可见画面、不读内存。"),
        }

    def launch(self) -> dict:
        if self._proc is not None and self._proc.poll() is None:
            return {"ok": True, "message": "追踪器已在运行"}
        exe = find_companion_exe(self.configured_path)
        if exe is None:
            return {"ok": False,
                    "message": "未找到追踪器，请先从原仓库 Releases 下载并在设置中填写路径",
                    "releases": COMPANIONS[0]["releases"]}
        if os.name != "nt":
            return {"ok": False, "message": "追踪器仅支持 Windows"}
        self._proc = subprocess.Popen([str(exe)], cwd=str(exe.parent))
        return {"ok": True, "message": f"已启动 {exe.name}，进神秘洗牌后保持整个棋盘可见"}

    def stop(self) -> dict:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            self._proc = None
            return {"ok": True, "message": "已停止追踪器"}
        return {"ok": True, "message": "追踪器未运行"}

    @staticmethod
    def open_releases(index: int = 0) -> None:
        webbrowser.open(COMPANIONS[index]["releases"])


@dataclass
class ManualBoard:
    """手动棋盘兜底：4 行 × 6 列。展示期标记奖励，洗牌时点选交换对。"""
    cells: list = field(default_factory=lambda: ["unknown"] * 24)
    opened: list = field(default_factory=lambda: [False] * 24)

    def mark(self, index: int, reward: str) -> None:
        if reward not in REWARD_POOL and reward != "unknown":
            raise ValueError(f"未知奖励类型: {reward}")
        if not 0 <= index < 24:
            raise ValueError("格子下标超出 0-23")
        self.cells[index] = reward

    def swap(self, a: int, b: int) -> None:
        if not isinstance(a, int) or isinstance(a, bool) or \
                not isinstance(b, int) or isinstance(b, bool):
            raise ValueError("格子下标必须是整数")
        if not 0 <= a < len(self.cells) or not 0 <= b < len(self.cells):
            raise ValueError("格子下标超出 0-23")
        self.cells[a], self.cells[b] = self.cells[b], self.cells[a]

    def open_cell(self, index: int) -> str:
        self.opened[index] = True
        return self.cells[index]

    def remaining_pool(self) -> dict:
        remaining = dict(REWARD_POOL)
        for reward, opened in zip(self.cells, self.opened):
            if opened and reward in remaining:
                remaining[reward] -= 1
        return remaining

    def validate_pool(self) -> list[str]:
        """检查标记数量是否超过固定池，帮用户发现记错。"""
        problems = []
        for reward, cap in REWARD_POOL.items():
            count = self.cells.count(reward)
            if count > cap:
                problems.append(f"{REWARD_LABELS[reward]} 标记了 {count} 个，"
                                f"但棋盘固定只有 {cap} 个，必有记错")
        return problems

    def recommendations(self, picks: int = 12) -> list[dict]:
        """按期望价值排序未开格子。未知格用剩余池期望估值。"""
        remaining = self.remaining_pool()
        unknown_count = sum(1 for c, o in zip(self.cells, self.opened)
                            if c == "unknown" and not o)
        known_unopened = {r: sum(1 for c, o in zip(self.cells, self.opened)
                                 if c == r and not o) for r in REWARD_POOL}
        # 未知格的期望：剩余池减去已标记未开后，均摊到未知格
        leftover_value = sum(
            max(0, remaining[r] - known_unopened[r]) * REWARD_VALUE[r]
            for r in REWARD_POOL)
        unknown_ev = leftover_value / unknown_count if unknown_count else 0
        results = []
        for idx, (reward, opened) in enumerate(zip(self.cells, self.opened)):
            if opened:
                continue
            ev = REWARD_VALUE[reward] if reward != "unknown" else unknown_ev
            row, col = divmod(idx, 6)
            results.append({
                "index": idx, "coord": f"{chr(65 + col)}{row + 1}",
                "reward": reward, "label": REWARD_LABELS[reward],
                "expected_value": round(ev),
            })
        results.sort(key=lambda r: -r["expected_value"])
        return results[:picks]

    def to_dict(self) -> dict:
        return {"cells": self.cells, "opened": self.opened,
                "problems": self.validate_pool(),
                "recommendations": self.recommendations(),
                "pool": REWARD_POOL, "labels": REWARD_LABELS}
