"""置顶悬浮 HUD（tkinter，零依赖）。

Windows：无边框置顶、可拖动、透明度可调；点击不抢游戏焦点
（WS_EX_NOACTIVATE）；排除自身出屏幕捕获防识别自污染。
Ctrl+Alt+H 显示/隐藏。

置顶策略（v0.2.4）：只在创建时设 -topmost 不够——游戏切前台/
全屏无边框切换会把普通置顶窗压下去。改为每 500ms 用
SetWindowPos(HWND_TOPMOST, SWP_NOACTIVATE) 重新断言置顶，
扩展样式同时带 WS_EX_TOPMOST，tkinter 侧 lift() 同步。
非 Windows 或无显示环境时抛出 OverlayUnavailable，
由入口降级为仅网页仪表盘。
"""
from __future__ import annotations

import os

# Win32 常量
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
HWND_TOPMOST = -1
GA_ROOT = 2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
TOPMOST_FLAGS = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE

TOPMOST_INTERVAL_MS = 500
HOTKEY_POLL_MS = 150
VK_CONTROL, VK_MENU = 0x11, 0x12
VK_H, VK_B, VK_L = 0x48, 0x42, 0x4C
VK_1, VK_2, VK_3 = 0x31, 0x32, 0x33

SCENE_ZH = {"combat": "战斗", "shop": "商店", "souvenir": "选纪念品",
            "augment": "选强化", "unknown": "未知"}


class OverlayUnavailable(RuntimeError):
    pass


def exstyle_with_hud_flags(style: int) -> int:
    """在原扩展样式上叠加 HUD 需要的标志（纯函数，便于单测）。"""
    return style | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE


def window_api():
    """独立的 Win32 函数签名，避免改动 WebView2 / Tk 自用的 ctypes 缓存。"""
    import ctypes
    from ctypes import wintypes as w
    api = ctypes.WinDLL("user32", use_last_error=True)
    api.SetWindowPos.argtypes = [w.HWND, w.HWND, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, ctypes.c_int, w.UINT]
    api.SetWindowPos.restype = w.BOOL
    api.GetAncestor.argtypes = [w.HWND, w.UINT]
    api.GetAncestor.restype = w.HWND
    api.GetWindow.argtypes = [w.HWND, w.UINT]
    api.GetWindow.restype = w.HWND
    api.GetWindowLongW.argtypes = [w.HWND, ctypes.c_int]
    api.GetWindowLongW.restype = w.LONG
    api.SetWindowLongW.argtypes = [w.HWND, ctypes.c_int, w.LONG]
    api.SetWindowLongW.restype = w.LONG
    api.GetDpiForWindow.argtypes = [w.HWND]
    api.GetDpiForWindow.restype = w.UINT
    api.GetForegroundWindow.restype = w.HWND
    api.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
    api.IsIconic.argtypes = [w.HWND]
    api.IsWindowVisible.argtypes = [w.HWND]
    api.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
    return api


def assert_topmost(hwnd: int, user32=None) -> bool:
    """把窗口重新断言为置顶且不抢焦点。失败返回 False 不抛。"""
    if not hwnd:
        return False
    try:
        api = user32 or window_api()
        return bool(api.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                     TOPMOST_FLAGS))
    except (OSError, AttributeError, ValueError):
        return False


def hotkey_pressed(user32, vk: int = VK_H) -> bool:
    """Ctrl+Alt+<vk> 当前是否按下（GetAsyncKeyState 高位）。"""
    try:
        return all(user32.GetAsyncKeyState(code) & 0x8000
                   for code in (VK_CONTROL, VK_MENU, vk))
    except Exception:
        return False


def _trunc(text: str, limit: int) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _first_reason(entry: dict, limit: int = 26) -> str:
    reasons = entry.get("reasons") or []
    return _trunc(reasons[0], limit) if reasons else ""


def _craft_lines(plan: dict, gold: int | None) -> list[str]:
    if plan["owned"]:
        return [f"{plan['name']} · 已拥有"]
    amount = plan["remaining"]
    price = f"需 {amount} 金" if amount is not None else "价格待确认"
    if plan.get("estimate"):
        price = "预计" + price
    if plan["ready"]:
        price = "材料已齐，可合成"
    elif plan["shortfall"]:
        price += f" · 差 {plan['shortfall']} 金"
    lines = [f"{plan['name']} · {price}"]
    part = plan["next"]
    if part:
        note = "在售" if part["in_shop"] else "优先找"
        cost = part["cost"]
        if cost is not None and gold is not None and cost > gold:
            note += f" · 差 {cost - gold} 金"
        lines.append(f"{note} · {part['name']} {cost or '?'} 金")
    for label, group in (("已有", plan["used"]), ("缺", plan["missing"])):
        if group:
            names = [x["name"] + (f"×{x['count']}" if x["count"] > 1 else "") for x in group]
            lines.append(_trunc(label + " " + "、".join(names), 28))
    return lines


def overlay_text(payload: dict, compact: bool = False) -> str:
    """state_payload -> HUD 文本（纯函数，场景感知）。"""
    state = payload.get("state") or {}
    rec = payload.get("recommendations") or {}
    scene = state.get("scene", "unknown")
    gold = state.get("gold")  # None=未知，显示 ? 且不算差价（v0.2.8）
    lines: list[str] = []
    craft = rec.get("selected_plan") or rec.get("craft_focus")
    guide = rec.get("guide") or {}

    def with_game_names(text):
        for name, alias in guide.get("game_names", {}).items():
            text = text.replace(name, alias)
        return text

    # 紧凑模式只显示局内此刻需要采取的动作，避免悬浮窗遮挡画面。
    if compact:
        hero = rec.get("hero") or {}
        name = hero.get("name_zh") or "未识别英雄"
        build = (rec.get("route") or {}).get("build")
        if build:
            decision = rec["route"].get("decision") or {}
            name += "·" + ("自动" if decision.get("style") else "")
            name += "物理" if build["build"] == "physical" else "法系"
            if decision.get("pending"):
                name += "（转型确认中）"
        lines.append(f"{name} · {SCENE_ZH.get(scene, scene)} · 金币 {gold if gold is not None else '?'}")
        if state.get("lives", -1) >= 0:
            lines[0] += f" · 生命 {state['lives']}"
        age = state.get("screen_age_sec")
        extract = payload.get("extract", {})
        screen = payload.get("screen", {})
        if extract.get("running"):
            lines.append(_trunc(extract.get("message") or "正在生成图标", 22))
        elif screen.get("last_error") or (age is not None and age > 3):
            lines.append(_trunc(screen.get("last_error") or "识别暂停，请切回游戏", 24))
            scene = "unknown"
        elif age is None:
            lines.append("等待首帧 · 双击此处手动选择英雄")
        if guide.get("action") and scene in ("souvenir", "augment"):
            lines.extend([guide["action"], guide["reason"]])
            if scene == "augment" and not any(state.get("augment_candidates") or []):
                lines.append("展开后可在「路线」页点选补录")
            else:
                lines.append("Ctrl+Alt+1/2/3 补录已识别卡位")
        elif scene == "souvenir":
            slots = (rec.get("souvenir_compare") or {}).get("slots") or []
            if slots:
                lines.append("纪念品 " + "  ".join(
                    f"{slot['slot']}:{'★' if slot.get('pick') else ''}{_trunc(slot.get('name') or '未识别', 12)}"
                    for slot in slots[:3]))
            else:
                lines.append("纪念品卡识别中")
            lines.append("选后自动识别 · Ctrl+Alt+1/2/3 补录")
        elif scene == "augment":
            candidates = state.get("augment_candidates") or []
            if any(candidates):
                lines.append("强化 " + "  ".join(
                    f"{i + 1}:{_trunc(candidate or '未识别', 12)}"
                    for i, candidate in enumerate(candidates[:3])))
            else:
                lines.append("强化卡识别中")
            lines.append("Ctrl+Alt+1/2/3 确认所选卡位")
        elif rec.get("selected_plan"):
            lines.extend(_craft_lines(craft, gold))
        elif guide.get("action") and scene in ("shop", "combat"):
            lines.extend([guide["action"], guide["reason"]])
            if scene == "combat" and guide["wave"]:
                lines.extend(["清怪 · " + guide["wave"], "首领 · " + guide["boss"]])
            else:
                if guide.get("alternative"):
                    lines.append(_trunc("路线外 · " + guide["alternative"], 28))
                if craft and craft.get("missing"):
                    lines.append(_trunc("缺件 · " + "、".join(x["name"] for x in craft["missing"]), 25))
        elif craft:
            lines.extend(_craft_lines(craft, gold))
        elif scene == "shop":
            offers = state.get("shop_offers") or []
            items = rec.get("items") or []
            choice = next((i for i in items if i.get("in_shop") and i.get("in_route")), None)
            if choice:
                price = choice.get("cost") or 0
                afford = " · 可买" if choice.get("affordable") else (
                    f" · 差 {price - gold}" if price and gold is not None else "")
                lines.append(f"优先 {choice['name']} · {price or '?'} 金{afford}")
            elif offers:
                lines.append("商店 " + "、".join(offers[:2]))
            else:
                lines.append("等待商店识别")
            order = rec.get("buy_order") or {}
            if order.get("next_item"):
                lines.append(f"路线下一件 {order['next_item']} · Ctrl+Alt+B 标记购买")
        else:
            items = rec.get("items") or []
            if items:
                top = items[0]
                lines.append(f"推荐 {top['name']} · {top.get('cost') or '?'} 金")
                target = (rec.get("buy_order") or {}).get("next_item")
                if target:
                    lines.append(f"Ctrl+Alt+B 记为已买 · {target}")
            elif rec.get("buy_order"):
                lines.append("路线装备已买齐")
            else:
                lines.append("切换英雄以生成装备建议")
        route = rec.get("route") or {}
        if route.get("locked"):
            lines.append(f"路线已锁定 · {route.get('active_route', '')}")
        elif route.get("suggested_route"):
            lines.append("有路线建议 · Ctrl+Alt+L 接受")
        held = state.get("owned_souvenirs") or []
        equipment = rec.get("owned_items") or []
        if held or equipment:
            lines.append(_trunc(f"装备 {len(equipment)} · 纪念品 {len(held)} " + "、".join(held), 27))
        return with_game_names("\n".join(lines[:5]))

    # 顶栏：英雄 · 场景 · 金币 · 章节/难度/生命 · 识别新鲜度
    hero = rec.get("hero") or {}
    hero_part = hero.get("name_zh") or "未识别英雄"
    if hero.get("tier"):
        hero_part += f"（{hero['tier']}）"
    if hero.get("roles"):
        hero_part += "·" + "/".join(hero["roles"][:2])
    header = [hero_part, SCENE_ZH.get(scene, scene),
              f"金币 {gold if gold is not None else '?'}"]
    if state.get("chapter"):
        header.append(f"第{state['chapter']}章")
    if state.get("difficulty"):
        header.append(f"难度{state['difficulty']}")
    if state.get("lives") is not None and state.get("lives", -1) >= 0:
        header.append(f"生命{state['lives']}")
    lines.append(" · ".join(header))
    age = state.get("screen_age_sec")
    if age is None:
        lines.append("⚠ 尚无识别帧（进局后自动开始）")
    elif age > 3:
        lines.append(f"⚠ 识别停滞 {age:.0f}s（游戏是否在前台？）")
    else:
        conf = (state.get("recognition") or {}).get("scene_confidence")
        lines.append(f"识别 {age:.1f}s 前" +
                     (f" · 场景置信 {conf}" if conf is not None else ""))

    unknowns = (state.get("recognition") or {}).get("unknowns") or []
    if unknowns:
        lines.append("未认清: " + "、".join(unknowns[:4]))

    if guide.get("action") and not rec.get("selected_plan"):
        lines.extend([guide["action"], guide["reason"]])
    if scene == "combat" and guide.get("wave"):
        lines.extend(["清怪 · " + guide["wave"], "首领 · " + guide["boss"]])

    # 路线锁定状态（v0.2.5）：已锁常驻一行；未锁但有建议时提示
    route = rec.get("route") or {}
    if route.get("build"):
        lines.append(f"本局流派 · {route['active_route']} · " + "/".join(route["build"]["skills"]))
        decision = route.get("decision") or {}
        if decision.get("style"):
            signals = decision.get("evidence", {}).get(decision["style"], [])
            lines.append("自动 · " + "、".join(e["name"] for e in signals[:2]) + " · " + decision["reason"])
    elif route.get("locked"):
        line = f"路线🔒 {route.get('active_route') or route.get('locked_route')}"
        if route.get("opening_souvenir"):
            line += f" · 开局 {route['opening_souvenir']}"
        lines.append(_trunc(line, 52))
    elif route.get("route_warning"):
        lines.append(_trunc("⚠ " + route["route_warning"], 52))
    elif route.get("suggested_route"):
        lines.append(_trunc(
            f"建议锁定路线「{route['suggested_route']}」"
            f"（开局 {route.get('opening_souvenir', '')} 命中热门，Ctrl+Alt+L 锁定）",
            52))

    # 章节购买进度（v0.2.5）：当前章两件，✓已拥有 / ←下件
    order = rec.get("buy_order") or {}
    if order.get("chapters"):
        if order.get("next_item") is None and order.get("total"):
            lines.append("购装 路线已成型 ✓")
        else:
            current = next((c for c in order["chapters"] if c.get("current")),
                           order["chapters"][0])
            parts = []
            for entry in current.get("items") or []:
                mark = "✓" if entry.get("owned") else (
                    "←下件" if entry.get("next") else "")
                parts.append(entry["name"] + mark)
            inferred = "（推断）" if order.get("chapter_inferred") else ""
            lines.append(_trunc(
                f"购装 第{current.get('chapter')}章{inferred}: "
                + " ".join(parts), 56))

    items = rec.get("items") or []
    item_by_name = {i["name"]: i for i in items}

    # 场景专区
    if scene == "souvenir":
        lines += ["", "纪念品候选（★首选，Ctrl+Alt+1/2/3 确认对应卡）："]
        souvenirs = rec.get("souvenirs") or []
        if not souvenirs:
            lines.append("  等待识别候选…")
        unknown_slots = [i + 1 for i, c in enumerate(
            state.get("souvenir_candidates") or []) if not c]
        if unknown_slots:
            lines.append("  未认清卡位: "
                         + "、".join(f"第{i}张" for i in unknown_slots))
        compare = rec.get("souvenir_compare") or {}
        if compare.get("coverage_note"):
            lines.append("  ⚠ " + compare["coverage_note"])
        for s in souvenirs:
            mark = "★ " if s.get("pick") else "  "
            reason = _first_reason(s)
            tier = f"[{s['tier']}]" if s.get("tier") else ""
            partners = s.get("partners") or []
            extra = f" 搭档:{'/'.join(partners[:2])}" if partners else ""
            lines.append(f"{mark}{s['name']}{tier}（{s['score']}）"
                         + (f" — {reason}" if reason else "") + extra)
    elif scene == "augment":
        lines += ["", "强化候选（Ctrl+Alt+1/2/3 确认对应卡）："]
        candidates = state.get("augment_candidates") or []
        if not any(candidates):
            lines.append("  等待识别候选…")
        for i, name in enumerate(candidates, start=1):
            lines.append(f"  {i}. {name or '未认清'}")
        for aug in (rec.get("augments") or [])[:3]:
            reason = _first_reason(aug, 34)
            if reason:
                lines.append(f"  · {aug.get('ability', '')}：{reason}")
    elif scene == "shop":
        lines += ["", "商店在售（★路线推荐）："]
        offers = state.get("shop_offers") or []
        if not offers:
            lines.append("  等待识别商品…")
        for name in offers[:5 if compact else 12]:
            entry = item_by_name.get(name)
            mark = "★ " if entry and entry.get("in_route", True) else "  "
            cost = (entry or {}).get("cost") or 0
            if cost and gold is not None:
                afford = "✓买得起" if gold >= cost else f"还差{cost - gold}"
                lines.append(f"{mark}{name} {cost}金 {afford}")
            elif cost:
                lines.append(f"{mark}{name} {cost}金")
            else:
                lines.append(f"{mark}{name}（价以游戏内为准）")

    if craft:
        lines += ["", "装备合成"] + _craft_lines(craft, gold)

    # 装备推荐 top5：价格 / 还差多少 / 第一条理由
    if items:
        lines += ["", "下一步装备："]
        for item in items[:3 if compact else 5]:
            cost = (item.get("plan") or {}).get("remaining", item.get("cost"))
            if cost == 0 and item.get("plan"):
                money = "材料已齐"
            elif cost:
                money = f"{cost}金" + ("" if gold is None else
                                        "✓" if gold >= cost
                                        else f" 差{cost - gold}")
            else:
                money = "价?"
            reason = _first_reason(item, 22)
            lines.append(f"  {item['name']}（{item['score']}）{money}"
                         + (f" — {reason}" if reason else ""))
    # 非选择场景也给纪念品推荐速览
    if scene != "souvenir" and rec.get("souvenirs") and not compact:
        lines += ["", "纪念品推荐：" + "、".join(
            ("★" if s.get("pick") else "") + f"{s['name']}({s['score']})"
            for s in rec["souvenirs"][:3])]

    owned_items = rec.get("owned_items") or []
    if owned_items and not compact:
        lines.append("已有装备: " + _trunc("、".join(owned_items), 56))
    owned_souvenirs = state.get("owned_souvenirs") or []
    if owned_souvenirs and not compact:
        lines.append("已有纪念品: " + _trunc("、".join(owned_souvenirs), 54))
    # 强化栏常驻一行（v0.2.5），空时不占地方
    owned_augments = [a for a in (rec.get("owned_augments")
                                  or state.get("owned_augments") or []) if a]
    if owned_augments:
        prog = rec.get("augment_progress") or {}
        core = set(prog.get("core") or [])
        shown = " · ".join(("★" if a in core else "") + a
                           for a in owned_augments)
        suffix = (f"（核心 {prog.get('core_count', 0)}/{prog['target']}）"
                  if prog.get("target") else
                  f"（核心 {prog.get('core_count', 0)}）" if core else "")
        lines.append("强化: " + _trunc(shown + suffix, 58))
    for gap in (rec.get("team_gaps") or [])[:2]:
        lines.append("⚠ " + _trunc(gap, 40))

    board = payload.get("board") or {}
    board_recs = board.get("recommendations") or []
    if board_recs and any(c != "unknown" for c in board.get("cells") or []):
        lines += ["", "开箱顺序：" + " → ".join(
            f"{r['coord']}({r['label']})" for r in board_recs[:6])]
    return with_game_names("\n".join(lines))


class Overlay:
    WIDTH = 400

    def __init__(self, app, opacity: float = 0.92, x: int = 24, y: int = 120,
                 on_move=None, compact: bool = True, url: str = ""):
        try:
            import tkinter as tk
        except ImportError as exc:
            raise OverlayUnavailable("tkinter 不可用") from exc
        self.tk = tk
        self.app = app
        self.compact = compact
        self.url = url
        self.width = 330 if compact else self.WIDTH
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
        root.geometry(f"{self.width}x300+{x}+{y}")
        root.configure(bg="#0c151f")

        bar = tk.Frame(root, bg="#0c151f")
        bar.pack(fill="x", padx=8, pady=(6, 0))
        for label, callback in [("退出", root.destroy), ("隐藏", self._toggle_visible),
                                ("切换", self._toggle_mode), ("网页版", self._open_dashboard)]:
            tk.Button(bar, text=label, command=callback, bd=0, padx=5, cursor="hand2",
                      fg="#75e5c6" if label == "网页版" else "#d9e8f4",
                      bg="#192c3c", font=("Microsoft YaHei", 9)).pack(side="right", padx=1)
        self.title = tk.Label(bar, text="MidwayHud", fg="#75e5c6", bg="#0c151f",
                              font=("Microsoft YaHei", 12, "bold"), anchor="w")
        self.title.pack(side="left", fill="x", expand=True)
        self.body = tk.Label(root, text="等待屏幕识别…", fg="#d9e8f4", bg="#0c151f",
                             font=("Microsoft YaHei", 10), anchor="nw",
                             justify="left", wraplength=self.width - 20)
        self.body.pack(fill="both", expand=True, padx=10, pady=6)
        hint = tk.Label(root, text="精简版 · Ctrl+Alt+H 显隐 · 双击打开网页版",
                        fg="#9eb2c5", bg="#0c151f", font=("Microsoft YaHei", 8))
        hint.pack(fill="x", padx=10, pady=(0, 8))

        self._drag = (0, 0)
        self._on_move = on_move
        self._visible = True
        self._hotkey_was_down: dict[int, bool] = {}
        self.capture_excluded = False
        self.title.bind("<ButtonPress-1>", self._start_drag)
        self.title.bind("<B1-Motion>", self._on_drag)
        self.title.bind("<ButtonRelease-1>", self._end_drag)
        self.body.bind("<Double-Button-1>", self._open_dashboard)
        root.update_idletasks()
        self._apply_window_styles()
        self._assert_topmost()
        self._refresh()
        self.root.after(TOPMOST_INTERVAL_MS, self._topmost_loop)
        self.root.after(HOTKEY_POLL_MS, self._hotkey_loop)

    # ---- Windows 窗口样式 / 置顶 ----
    def _user32(self):
        if not hasattr(self, '_api'):
            self._api = window_api()
        return self._api

    def _get_hwnd(self) -> int | None:
        if os.name != "nt":
            return None
        return self._user32().GetAncestor(self.root.winfo_id(), GA_ROOT)

    def _apply_window_styles(self) -> None:
        hwnd = self._get_hwnd()
        if not hwnd:
            return
        try:
            user32 = self._user32()
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE,
                                  exstyle_with_hud_flags(style))
            # 排除自身出屏幕捕获，防识别自污染（Win10 2004+，失败则降级：
            # overlay 可能被看到，请勿遮挡商店/三选一/装备栏区域）
            from .vision.capture import exclude_from_capture
            self.capture_excluded = exclude_from_capture(hwnd)
        except Exception:
            pass

    def _assert_topmost(self) -> None:
        if not self._visible:
            return
        try:
            self.root.attributes("-topmost", True)
            self.root.lift()
        except Exception:
            pass
        hwnd = self._get_hwnd()
        if hwnd:
            assert_topmost(hwnd, self._user32())

    def _topmost_loop(self) -> None:
        # 游戏切前台会压掉一次性置顶，每 500ms 重新断言（NOACTIVATE 不抢焦点）
        try:
            self._assert_topmost()
        except Exception:
            pass
        self.root.after(TOPMOST_INTERVAL_MS, self._topmost_loop)

    # ---- 快捷键（轮询边沿触发，无需 RegisterHotKey）----
    # Ctrl+Alt+H 显示/隐藏；B 标记「下一件」已买（v0.2.7）；
    # 1/2/3 确认当前场景第 N 张候选、L 接受路线锁定建议
    # （v0.2.8），局内不用切出游戏去仪表盘点选。每键独立边沿，
    # 按住不连发。
    def _hotkey_actions(self):
        app = self.app
        return [
            (VK_H, self._toggle_visible),
            (VK_B, lambda: app.mark_next_route_item()
             and self._refresh_now()),
            (VK_1, lambda: app.confirm_candidate(0)
             and self._refresh_now()),
            (VK_2, lambda: app.confirm_candidate(1)
             and self._refresh_now()),
            (VK_3, lambda: app.confirm_candidate(2)
             and self._refresh_now()),
            (VK_L, lambda: app.accept_route_suggestion()
             and self._refresh_now()),
        ]

    def _hotkey_loop(self) -> None:
        try:
            if os.name == "nt":
                user32 = self._user32()
                for vk, action in self._hotkey_actions():
                    down = hotkey_pressed(user32, vk)
                    if down and not self._hotkey_was_down.get(vk, False):
                        action()
                    self._hotkey_was_down[vk] = down
        except Exception:
            pass
        self.root.after(HOTKEY_POLL_MS, self._hotkey_loop)

    def _refresh_now(self) -> None:
        try:
            self.body.configure(
                text=overlay_text(self.app.hud_payload(), self.compact))
        except Exception:
            pass

    def _toggle_mode(self) -> None:
        self.compact = not self.compact
        self.width = 330 if self.compact else self.WIDTH
        self.body.configure(wraplength=self.width - 20)
        self._refresh_now()

    def _toggle_visible(self) -> None:
        self._visible = not self._visible
        if self._visible:
            self.root.deiconify()
            self._assert_topmost()
        else:
            self.root.withdraw()

    def _open_dashboard(self, _event=None) -> None:
        if self.url:
            import webbrowser
            webbrowser.open(self.url)

    def _start_drag(self, event) -> None:
        self._drag = (event.x, event.y)

    def _on_drag(self, event) -> None:
        x = self.root.winfo_x() + event.x - self._drag[0]
        y = self.root.winfo_y() + event.y - self._drag[1]
        self.root.geometry(f"+{x}+{y}")

    def _end_drag(self, _event) -> None:
        # 拖动结束保存 HUD 位置（v0.2.9），下次启动恢复
        if self._on_move:
            try:
                self._on_move(self.root.winfo_x(), self.root.winfo_y())
            except Exception:
                pass

    def _refresh(self) -> None:
        try:
            if self.app.show_overlay.is_set():
                self.app.show_overlay.clear()
                if not self._visible:
                    self._toggle_visible()
                self._assert_topmost()
            text = overlay_text(self.app.hud_payload(), self.compact)
            self.body.configure(text=text)
            self.root.update_idletasks()
            height = min(self.root.winfo_reqheight(), self.root.winfo_screenheight())
            x, y = self.root.winfo_x(), self.root.winfo_y()
            left = max(0, min(x, self.root.winfo_screenwidth() - self.width))
            top = max(0, min(y, self.root.winfo_screenheight() - height))
            if (self.root.winfo_width(), self.root.winfo_height(), x, y) != (
                    self.width, height, left, top):
                self.root.geometry(f"{self.width}x{height}+{left}+{top}")
        except Exception as exc:  # HUD 不能因刷新失败崩掉
            self.body.configure(text=f"刷新失败: {exc}")
        self.root.after(500, self._refresh)  # v0.2.9 刷新提速

    def run(self) -> None:
        self.app.overlay_ready = True
        try:
            self.root.mainloop()
        finally:
            self.app.overlay_ready = False
