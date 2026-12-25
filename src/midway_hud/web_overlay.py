"""Windows WebView2 HUD. All WinForms mutations run on the window thread."""
from __future__ import annotations

import ctypes
import os
import webbrowser
from ctypes import wintypes
from time import monotonic

from .hud_mouse import HudMouse
from .overlay import (GWL_EXSTYLE, VK_1, VK_2, VK_3, VK_B, VK_H, VK_L,
                      WS_EX_NOACTIVATE, WS_EX_TOPMOST, OverlayUnavailable, assert_topmost,
                      hotkey_pressed, window_api)
from .vision.capture import ensure_dpi_awareness, exclude_from_capture, find_dota_window

SW_SHOWNOACTIVATE = 4
GW_HWNDPREV = 3
# 分页模式在一栏内显示全部表单，加宽模式启用双栏，收起模式只保留战斗摘要。
SIZES = dict(panel=(490, 750), wide=(980, 780), compact=(390, 216))
MIN_SIZES = dict(panel=(360, 320), wide=(360, 320), compact=(320, 160))


def mode_size(mode, sizes):
    pair = sizes.get(mode)
    if not (isinstance(pair, list) and len(pair) == 2
            and all(type(n) is int and 0 < n <= 32767 for n in pair)):
        return SIZES[mode]
    return tuple(max(a, b) for a, b in zip(pair, MIN_SIZES[mode]))


def drag_bounds(rect, edge, dx, dy, minimum, area):
    """拖动的对边固定。屏幕坐标和尺寸均为物理像素。"""
    left, top, right, bottom = rect.Left, rect.Top, rect.Right, rect.Bottom
    if "l" in edge:
        left = max(area.Left, min(left + dx, right - minimum[0]))
    if "r" in edge:
        right = min(area.Right, max(right + dx, left + minimum[0]))
    if "t" in edge:
        top = max(area.Top, min(top + dy, bottom - minimum[1]))
    if "b" in edge:
        bottom = min(area.Bottom, max(bottom + dy, top + minimum[1]))
    return fit_bounds(left, top, max(minimum[0], right - left),
                      max(minimum[1], bottom - top), area)


def fit_bounds(x, y, width, height, area):
    """按当前显示器的物理工作区限位，包括主屏左侧的负坐标。"""
    width, height = min(width, area.Width), min(height, area.Height)
    return (max(area.Left, min(x, area.Right - width)),
            max(area.Top, min(y, area.Bottom - height)), width, height)


def is_covered(api, hwnd):
    """检查实际 Z 序。忽略不可见窗口、非重叠窗口和 HUD 自己的弹出菜单。"""
    if not api.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST:
        return True
    if api.GetForegroundWindow() == hwnd:
        return False
    bounds, other = wintypes.RECT(), wintypes.RECT()
    api.GetWindowRect(hwnd, ctypes.byref(bounds))
    current = hwnd
    for _ in range(64):
        current = api.GetWindow(current, GW_HWNDPREV)
        if not current:
            break
        if (api.IsWindowVisible(current) and not api.IsIconic(current)
                and api.GetAncestor(current, 3) != hwnd  # GA_ROOTOWNER
                and api.GetWindowRect(current, ctypes.byref(other))
                and other.left < bounds.right and other.right > bounds.left
                and other.top < bounds.bottom and other.bottom > bounds.top):
            return True
    return False


class WebOverlay:
    def __init__(self, app, url, x=24, y=120, on_move=None, opacity=0.92, sizes=None):
        self.app, self.url = app, url
        self.position = (x, y)
        self.on_move = on_move
        self.sizes = sizes if sizes is not None else {}
        self.opacity = max(0.35, min(1.0, opacity))
        self.mode = "panel"
        self.hidden = False
        self._pressed = set()
        self._foreground = None
        self._pending = None
        self._hwnd = None
        self._timer = None
        self._tray = None
        self._mouse = None
        self._game = None
        self._actions = {
            VK_H: self._toggle,
            VK_B: app.mark_next_route_item,
            VK_L: app.accept_route_suggestion,
            VK_1: lambda: app.confirm_candidate(0),
            VK_2: lambda: app.confirm_candidate(1),
            VK_3: lambda: app.confirm_candidate(2),
        }

    def _resize(self, mode):
        from System.Windows.Forms import Screen
        if mode == "compact":
            self._set_editing(False)
        form = self.window.native
        area = Screen.FromControl(form).WorkingArea
        scale = (self.api.GetDpiForWindow(form.Handle.ToInt64()) or 96) / 96
        width, height = mode_size(mode, self.sizes)
        form.SetBounds(*fit_bounds(form.Left, form.Top, round(width * scale),
                                   round(height * scale), area))
        self.mode = mode

    def _drag_resize(self, edge, dx, dy):
        from System.Windows.Forms import Screen
        form = self.window.native
        scale = (self.api.GetDpiForWindow(self._hwnd) or 96) / 96
        minimum = tuple(round(n * scale) for n in MIN_SIZES[self.mode])
        bounds = drag_bounds(form.Bounds, edge, dx, dy, minimum, Screen.FromControl(form).WorkingArea)
        if bounds == (form.Left, form.Top, form.Width, form.Height):
            return
        form.SetBounds(*bounds)
        # 只记录手动改动，切换小屏幕临时裁剪时保留原尺寸。复用位置的延迟保存。
        self.sizes[self.mode] = [round(form.Width / scale), round(form.Height / scale)]
        self._pending = monotonic() + 0.45

    def _raise(self, force=False):
        if self.hidden:
            return
        api = self.api
        hwnd = self.window.native.Handle.ToInt64()
        if hwnd != self._hwnd:
            if self._mouse:
                self._mouse.attach(hwnd)
                if not self._mouse.editing:
                    self._prevent_activation(hwnd)
            self._hwnd = hwnd
            if not exclude_from_capture(hwnd):
                print("[MidwayHud] 无法排除悬浮窗，请避开游戏识别区域")
            force = True
        foreground = api.GetForegroundWindow()
        changed = foreground != self._foreground
        self._foreground = foreground
        if api.IsIconic(hwnd):
            if not force and not (foreground and foreground == find_dota_window()):
                return
            api.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
            force = True
        if force or changed or is_covered(api, hwnd):
            assert_topmost(hwnd, api)

    def _prevent_activation(self, hwnd):
        style = self.api.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if not style & WS_EX_NOACTIVATE:
            self.api.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE)

    def _first_show(self):
        self._show()
        self.window.events.shown.set()

    def _show(self):
        self.hidden = False
        hwnd = self.window.native.Handle.ToInt64()
        self.api.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
        if self._mouse and not self._mouse.editing:
            self._prevent_activation(hwnd)
        self._raise(force=True)

    def _toggle(self):
        if self.hidden or self.api.IsIconic(self._hwnd):
            self._show()
        else:
            self._set_editing(False)
            self.hidden = True
            self.window.native.Hide()

    def _install_tray(self):
        from System.Windows.Forms import ContextMenuStrip, NotifyIcon
        form = self.window.native
        menu = ContextMenuStrip()
        toggle = menu.Items.Add("显示 / 隐藏悬浮窗    Ctrl+Alt+H")
        toggle.Click += lambda *_: self._toggle()
        reset = menu.Items.Add("恢复当前窗口默认大小")
        reset.Click += lambda *_: self._reset_size()
        quit_item = menu.Items.Add("退出 MidwayHud")
        quit_item.Click += lambda *_: form.Close()
        tray = NotifyIcon()
        tray.Icon = form.Icon
        tray.Text = "MidwayHud · 双击显示悬浮窗"
        tray.ContextMenuStrip = menu
        tray.DoubleClick += lambda *_: self._show()
        tray.Visible = True
        self._tray = tray

    def _reset_size(self):
        self.sizes.pop(self.mode, None)
        self._resize(self.mode)
        self._pending = monotonic() + 0.45

    def _open_dashboard(self):
        # 只允许打开本实例的回环地址，页面不提供任意外部 URL。
        try:
            return webbrowser.open(self.url)
        except (webbrowser.Error, OSError) as exc:
            print(f"[MidwayHud] 打开网页失败 {exc}")
            return False

    def _set_editing(self, enabled, restore=True):
        if not self._mouse or self._mouse.editing == enabled:
            return
        api, hwnd = self.api, self._hwnd
        form = self.window.native
        self._mouse.editing = self.window.focus = enabled
        if enabled:
            foreground = api.GetForegroundWindow()
            self._game = foreground if foreground and foreground == find_dota_window() else None
            style = api.GetWindowLongW(hwnd, GWL_EXSTYLE)
            api.SetWindowLongW(hwnd, GWL_EXSTYLE, style & ~WS_EX_NOACTIVATE)
            form.webview.Enabled = True
            form.Activate()
            form.webview.Focus()
        else:
            self._prevent_activation(hwnd)
            form.webview.Enabled = False
            if (restore and self._game and self._game == find_dota_window()
                    and api.GetForegroundWindow() == hwnd):
                api.SetForegroundWindow(self._game)
            self._game = None
        form.webview.CoreWebView2.ExecuteScriptAsync(
            "window.setHudEditing?.(" + ("true" if enabled else "false") + ")")

    def _deactivated(self, *_):
        self._set_editing(False, restore=False)

    def _remember(self, flush=False):
        form = self.window.native
        if self.api.IsIconic(self._hwnd) or not self.on_move:
            return
        scale = (self.api.GetDpiForWindow(form.Handle.ToInt64()) or 96) / 96
        position = round(form.Left / scale), round(form.Top / scale)
        if position != self.position:
            self.position = position
            self._pending = monotonic() + 0.45
        if self._pending and (flush or monotonic() >= self._pending):
            self._pending = None
            try:
                self.on_move(*position)
            except OSError as exc:
                print(f"[MidwayHud] 保存窗口设置失败 {exc}")

    def _tick(self, *_):
        if self._mouse and self._mouse.sizing:
            self._mouse.continue_resize(self._hwnd)
        if self.app.show_overlay.is_set():
            self.app.show_overlay.clear()
            self._show()
        for key, action in self._actions.items():
            if not hotkey_pressed(self.api, key):
                self._pressed.discard(key)
            elif key not in self._pressed:
                self._pressed.add(key)
                try:
                    action()
                except Exception as exc:
                    print(f"[MidwayHud] 快捷键执行失败 {exc}")
        self._raise()
        self._remember()

    def _before_show(self):
        from System.Windows.Forms import Padding, Timer
        form = self.window.native
        form.Opacity = self.opacity
        form.MinimizeBox = False
        # pywebview 6 calls Form.Show() and then Focus() even for focus=False.
        # Override only this instance's startup path with SW_SHOWNOACTIVATE.
        form.Shown -= form.on_shown
        form.Show = self._first_show
        form.Deactivate += self._deactivated
        # The native Chromium child otherwise activates on mouse down by itself.
        form.webview.Enabled = False
        # window.close() 由 WebView2 单向通知，避免销毁窗口后
        # pywebview 的后台线程还在等待给 JavaScript 回传结果。
        if form.webview.CoreWebView2 is not None:
            self._bind_close(form.webview)
        else:
            form.webview.CoreWebView2InitializationCompleted += self._bind_close
        # WebView 在输入模式会自己接收鼠标，给宿主留出可拖动的边框。
        form.Padding = Padding(round(5 * (self.api.GetDpiForWindow(form.Handle.ToInt64()) or 96) / 96))
        self._mouse = HudMouse(self.api, form.webview, self._drag_resize)
        self._resize(self.mode)
        self._raise(force=True)
        self._timer = Timer()
        self._timer.Interval = 100
        self._timer.Tick += self._tick
        self._timer.Start()
        try:
            self._install_tray()
        except Exception as exc:
            print(f"[MidwayHud] 托盘图标不可用 {exc}")
        self.app.overlay_ready = True

    def _bind_close(self, view, *_):
        if view.CoreWebView2 is not None:
            view.CoreWebView2.WindowCloseRequested += self._request_close

    def _request_close(self, *_):
        from System import Action
        form = self.window.native
        form.BeginInvoke(Action(form.Close))

    def _closing(self):
        self.app.overlay_ready = False
        if self._tray:
            self._tray.Visible = False
            self._tray.ContextMenuStrip.Dispose()
            self._tray.Dispose()
            self._tray = None
        if self._timer:
            self._timer.Stop()
            self._timer.Dispose()
        self._remember(flush=True)

    def run(self):
        if os.name != "nt":
            raise OverlayUnavailable("仅 Windows 支持 WebView2")
        ensure_dpi_awareness()
        import webview
        self.api = window_api()
        self.window = webview.create_window(
            "MidwayHud · 迷乱奇境实时攻略", self.url,
            width=SIZES[self.mode][0], height=SIZES[self.mode][1],
            x=self.position[0], y=self.position[1], min_size=(320, 160),
            focus=False, frameless=True, easy_drag=False, shadow=False, on_top=True,
            text_select=True, background_color="#0a1019")

        def hud(command, bounds=None):
            from System import Action
            form = self.window.native
            if command in SIZES:
                form.Invoke(Action(lambda: self._resize(command)))
            elif command == "browser":
                return self._open_dashboard()
            elif command == "dragRect" and bounds and len(bounds) == 4:
                self._mouse.drag_rect = tuple(map(float, bounds))
            elif command in ("edit", "play"):
                form.Invoke(Action(lambda: self._set_editing(command == "edit")))
            elif command == "hide":
                form.Invoke(Action(self._toggle))
            return self.mode

        self.window.expose(hud)
        self.window.events.initialized += lambda renderer: renderer == "edgechromium"
        self.window.events.before_show += self._before_show
        self.window.events.closing += self._closing
        try:
            from .config import config_dir
            storage = config_dir() / "webview2"
            storage.mkdir(parents=True, exist_ok=True)
        except OSError:
            storage = None
        webview.start(gui="edgechromium", private_mode=False,
                      storage_path=str(storage) if storage else None)
        if self._timer is None:
            raise OverlayUnavailable("请安装 Microsoft Edge WebView2 Runtime")
