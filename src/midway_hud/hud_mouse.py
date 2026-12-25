"""Route mouse input to our own WebView2 without activating its native child."""
from __future__ import annotations

import ctypes
import json
from ctypes import wintypes as w

from .overlay import SWP_NOACTIVATE, SWP_NOSIZE

WM_MOUSEACTIVATE, MA_NOACTIVATE = 0x21, 3
WM_WINDOWPOSCHANGING, WM_NCDESTROY = 0x46, 0x82
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK = range(0x200, 0x204)
WM_MOUSEWHEEL, WM_MOUSEHWHEEL, WM_CAPTURECHANGED = 0x20A, 0x20E, 0x215
WM_RBUTTONDOWN, WM_MBUTTONDBLCLK = 0x204, 0x209
WM_XBUTTONDOWN, WM_XBUTTONDBLCLK = 0x20B, 0x20D
SWP_NOZORDER = 4
SIZE_CURSORS = {"l": 32644, "r": 32644, "t": 32645, "b": 32645,
                "tl": 32642, "br": 32642, "tr": 32643, "bl": 32643}


def resize_edge(x, y, width, height):
    """按逻辑像素命中边框，右下角的可见抓手扩大到 18 像素。"""
    if not (0 <= x < width and 0 <= y < height):
        return ""
    if x >= width - 18 and y >= height - 18:
        return "br"
    if min(x, width - x, y, height - y) > 5:
        return ""
    # 抓住边框靠近端点时也允许对角调整。
    vertical = "t" if y < 12 else "b" if y >= height - 12 else ""
    horizontal = "l" if x < 12 else "r" if x >= width - 12 else ""
    return vertical + horizontal


class WindowPos(ctypes.Structure):
    _fields_ = [("hwnd", w.HWND), ("after", w.HWND), ("x", ctypes.c_int),
                ("y", ctypes.c_int), ("cx", ctypes.c_int), ("cy", ctypes.c_int),
                ("flags", w.UINT)]


def mouse_event(msg, wp, x, y, clicks):
    """WebView2 expects CSS pixels and wheel deltas positive to the right/down."""
    event = dict(x=x, y=y, buttons=int(bool(wp & 1)))
    if msg in (WM_MOUSEWHEEL, WM_MOUSEHWHEEL):
        delta = ctypes.c_short(wp >> 16).value
        event.update(type="mouseWheel", deltaX=delta if msg == WM_MOUSEHWHEEL else 0,
                     deltaY=-delta if msg == WM_MOUSEWHEEL else 0)
    elif msg == WM_MOUSEMOVE:
        event.update(type="mouseMoved")
    else:
        event.update(type="mouseReleased" if msg == WM_LBUTTONUP else "mousePressed",
                     button="left", clickCount=clicks)
    return event


class HudMouse:
    """Runs on the WinForms thread. Only the HUD's own HWND is subclassed."""

    def __init__(self, api, view, on_resize=None):
        self.api, self.view = api, view
        self.on_resize = on_resize
        self.sizing = None
        self.editing = False
        self.drag_rect = ()
        self.drag = None
        self.clicks = 1
        api.ScreenToClient.argtypes = [w.HWND, ctypes.POINTER(w.POINT)]
        api.GetCursorPos.argtypes = [ctypes.POINTER(w.POINT)]
        api.GetClientRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
        api.LoadCursorW.argtypes = [w.HINSTANCE, ctypes.c_void_p]
        api.LoadCursorW.restype = api.SetCursor.restype = w.HANDLE
        api.SetCursor.argtypes = [w.HANDLE]
        self.cursors = {edge: api.LoadCursorW(None, code) for edge, code in SIZE_CURSORS.items()}
        api.SetCapture.argtypes = [w.HWND]
        api.SetCapture.restype = api.GetCapture.restype = w.HWND
        api.SetForegroundWindow.argtypes = [w.HWND]
        self.com = ctypes.WinDLL("comctl32", use_last_error=True)
        args = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        result, size = ctypes.c_ssize_t, ctypes.c_size_t
        proc = ctypes.WINFUNCTYPE(result, *args, size, size)
        self.callback = proc(self._proc)
        self.com.SetWindowSubclass.argtypes = [w.HWND, proc, size, size]
        self.com.RemoveWindowSubclass.argtypes = [w.HWND, proc, size]
        self.com.DefSubclassProc.argtypes = args
        self.com.DefSubclassProc.restype = result

    def attach(self, hwnd):
        if not self.com.SetWindowSubclass(hwnd, self.callback, 1, 0):
            raise ctypes.WinError()

    def continue_resize(self, hwnd):
        # 非前台窗口的 SetCapture 只保证窗口内消息。快速向外拖动时补读鼠标位置。
        if not self.sizing:
            return
        api = self.api
        if not api.GetAsyncKeyState(1) & 0x8000:  # VK_LBUTTON
            self.sizing = None
            if api.GetCapture() == hwnd:
                api.ReleaseCapture()
            return
        point, rect = w.POINT(), w.RECT()
        if (api.GetCursorPos(ctypes.byref(point)) and api.ScreenToClient(hwnd, ctypes.byref(point))
                and api.GetClientRect(hwnd, ctypes.byref(rect))
                and not (0 <= point.x < rect.right and 0 <= point.y < rect.bottom)):
            self._resize_to(point, rect)

    def _resize_to(self, point, rect):
        edge, x0, y0 = self.sizing
        self.on_resize(edge, point.x - x0 - (rect.right if "r" in edge else 0),
                       point.y - y0 - (rect.bottom if "b" in edge else 0))

    def _proc(self, hwnd, msg, wp, lp, subclass_id, _data):
        if msg == WM_NCDESTROY:
            self.com.RemoveWindowSubclass(hwnd, self.callback, subclass_id)
        elif msg == WM_CAPTURECHANGED:
            self.drag = self.sizing = None
        elif WM_MOUSEMOVE <= msg <= WM_LBUTTONDBLCLK:
            # 输入时网页子窗口直接收鼠标，只有外侧留白仍交给宿主。
            return self._proc_mouse(hwnd, msg, wp, lp)
        elif not self.editing:
            if msg == WM_MOUSEACTIVATE:
                return MA_NOACTIVATE
            if msg == WM_WINDOWPOSCHANGING and lp:
                WindowPos.from_address(lp).flags |= SWP_NOACTIVATE
            # WinForms handles other button presses by focusing the form, too.
            if WM_RBUTTONDOWN <= msg <= WM_MBUTTONDBLCLK:
                return 0
            if WM_XBUTTONDOWN <= msg <= WM_XBUTTONDBLCLK:
                return 1
            if msg in (WM_MOUSEWHEEL, WM_MOUSEHWHEEL):
                return self._proc_mouse(hwnd, msg, wp, lp)
        return self.com.DefSubclassProc(hwnd, msg, wp, lp)

    def _proc_mouse(self, hwnd, msg, wp, lp):
        try:
            self._dispatch(hwnd, msg, wp, lp)
        except Exception as exc:
            print(f"[MidwayHud] 鼠标事件转发失败 {exc}")
        return 0

    def _dispatch(self, hwnd, msg, wp, lp):
        api = self.api
        point = w.POINT(ctypes.c_short(lp).value, ctypes.c_short(lp >> 16).value)
        if msg in (WM_MOUSEWHEEL, WM_MOUSEHWHEEL):
            api.ScreenToClient(hwnd, ctypes.byref(point))
        scale = (api.GetDpiForWindow(hwnd) or 96) / 96
        x, y = (point.x - self.view.Left) / scale, (point.y - self.view.Top) / scale
        edge = ""
        if self.on_resize and self.drag is None and msg not in (WM_MOUSEWHEEL, WM_MOUSEHWHEEL):
            rect = w.RECT()
            api.GetClientRect(hwnd, ctypes.byref(rect))
            edge = resize_edge(point.x / scale, point.y / scale, rect.right / scale, rect.bottom / scale)
            if self.sizing:
                edge = self.sizing[0]
            if edge:
                api.SetCursor(self.cursors[edge])
        if msg in (WM_LBUTTONDOWN, WM_LBUTTONDBLCLK):
            api.SetCapture(hwnd)
            self.clicks = 2 if msg == WM_LBUTTONDBLCLK else 1
            if edge:
                # 保存相对拖动边的偏移，窗口移动、最小尺寸限位后仍紧跟鼠标。
                self.sizing = (edge, point.x - (rect.right if "r" in edge else 0),
                               point.y - (rect.bottom if "b" in edge else 0))
                return
            if self.drag_rect:
                left, top, right, bottom = self.drag_rect
                if left <= x < right and top <= y < bottom:
                    self.drag = point
                    return
        if msg == WM_LBUTTONUP or (msg == WM_MOUSEMOVE and not wp & 1):
            dragging = self.drag is not None or self.sizing is not None
            self.drag = self.sizing = None
            if api.GetCapture() == hwnd:
                api.ReleaseCapture()
            if dragging:
                return
        if self.sizing and msg == WM_MOUSEMOVE:
            self._resize_to(point, rect)
            return
        if self.drag is not None and msg == WM_MOUSEMOVE:
            rect = w.RECT()
            api.GetWindowRect(hwnd, ctypes.byref(rect))
            api.SetWindowPos(hwnd, None, rect.left + point.x - self.drag.x,
                             rect.top + point.y - self.drag.y, 0, 0,
                             SWP_NOACTIVATE | SWP_NOZORDER | SWP_NOSIZE)
            return
        if self.editing or (edge and msg == WM_MOUSEMOVE and not wp & 1):
            return
        core = self.view.CoreWebView2
        if core is not None:
            event = mouse_event(msg, wp, x, y, self.clicks)
            core.CallDevToolsProtocolMethodAsync("Input.dispatchMouseEvent", json.dumps(event))
