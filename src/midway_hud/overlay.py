"""置顶悬浮 HUD（tkinter，零依赖）。

Windows：无边框置顶、可拖动、透明度可调；点击不抢游戏焦点
（WS_EX_NOACTIVATE）。非 Windows 或无显示环境时抛出 OverlayUnavailable，
由入口降级为仅网页仪表盘。
"""
from __future__ import annotations

import os


class OverlayUnavailable(RuntimeError):
    pass


class Overlay:
    def __init__(self, app, opacity: float = 0.92, x: int = 24, y: int = 120):
        try:
            import tkinter as tk
        except ImportError as exc:
            raise OverlayUnavailable("tkinter 不可用") from exc
        self.tk = tk
        self.app = app
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            raise OverlayUnavailable(f"无法创建窗口: {exc}") from exc
        root = self.root
        root.title("MidwayHud")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        try:
            root.attributes("-alpha", opacity)
        except tk.TclError:
            pass
        root.geometry(f"340x420+{x}+{y}")
        root.configure(bg="#171208")

        self.title = tk.Label(root, text="MidwayHud", fg="#e8b64c", bg="#171208",
                              font=("Microsoft YaHei", 12, "bold"), anchor="w")
        self.title.pack(fill="x", padx=10, pady=(8, 0))
        self.body = tk.Label(root, text="等待屏幕识别…", fg="#f0e6d6", bg="#171208",
                             font=("Microsoft YaHei", 10), anchor="nw",
                             justify="left", wraplength=320)
        self.body.pack(fill="both", expand=True, padx=10, pady=6)
        hint = tk.Label(root, text="拖动标题移动 · 双击关闭 · 详情见本地仪表盘",
                        fg="#b8a888", bg="#171208", font=("Microsoft YaHei", 8))
        hint.pack(fill="x", padx=10, pady=(0, 8))

        self._drag = (0, 0)
        self.title.bind("<ButtonPress-1>", self._start_drag)
        self.title.bind("<B1-Motion>", self._on_drag)
        root.bind("<Double-Button-1>", lambda _e: root.destroy())
        self._apply_no_activate()
        self._refresh()

    def _apply_no_activate(self) -> None:
        if os.name != "nt":
            return
        try:
            import ctypes
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)  # GWL_EXSTYLE
            # WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
            ctypes.windll.user32.SetWindowLongW(hwnd, -20, style | 0x08000000 | 0x00000080)
            # 排除自身出屏幕捕获，防识别自污染（Win10 2004+，失败则降级：
            # overlay 可能被看到，请勿遮挡商店/三选一/装备栏区域）
            from .vision.capture import exclude_from_capture
            self.capture_excluded = exclude_from_capture(hwnd)
        except Exception:
            pass

    def _start_drag(self, event) -> None:
        self._drag = (event.x, event.y)

    def _on_drag(self, event) -> None:
        x = self.root.winfo_x() + event.x - self._drag[0]
        y = self.root.winfo_y() + event.y - self._drag[1]
        self.root.geometry(f"+{x}+{y}")

    def _refresh(self) -> None:
        try:
            payload = self.app.state_payload()
            state, rec = payload["state"], payload["recommendations"]
            hero = rec["hero"]["name_zh"] if rec["hero"] else "未识别英雄"
            scene = state.get("scene", "unknown")
            rec_info = state.get("recognition") or {}
            unknowns = rec_info.get("unknowns") or []
            lines = [f"{hero} · 金币 {state['gold']} · 场景 {scene}"
                     f"（置信度 {rec_info.get('scene_confidence', 0)}）", ""]
            if unknowns:
                lines += [f"未认清: {'、'.join(unknowns[:4])}", ""]
            lines.append("下一步装备：")
            for item in rec["items"][:4]:
                lines.append(f"  {item['name']}（{item['score']}）")
            if rec["souvenirs"]:
                lines += ["", "纪念品推荐："]
                for s in rec["souvenirs"][:3]:
                    lines.append(f"  {'★ ' if s.get('pick') else ''}{s['name']}（{s['score']}）")
            board = payload["board"]["recommendations"]
            if board and any(c != "unknown" for c in payload["board"]["cells"]):
                lines += ["", "开箱顺序：" + " → ".join(
                    f"{r['coord']}({r['label']})" for r in board[:6])]
            self.body.configure(text="\n".join(lines))
        except Exception as exc:  # HUD 不能因刷新失败崩掉
            self.body.configure(text=f"刷新失败: {exc}")
        self.root.after(1000, self._refresh)

    def run(self) -> None:
        self.root.mainloop()
