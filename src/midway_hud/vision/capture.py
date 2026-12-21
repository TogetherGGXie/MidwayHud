"""Windows 屏幕捕获（ctypes GDI，零依赖、零注入）。

抓 Dota 2 窗口客户区：EnumWindows 按标题匹配 "Dota 2"，
失败回退前台窗口，再失败回退主屏。只读可见像素，不读游戏
内存、不注入、不改游戏文件。非 Windows 明确抛错，不假装可用。

前提：游戏用无边框/窗口化；独占全屏下 GDI 可能抓到黑帧。
"""
from __future__ import annotations

import os

from .frame import Frame

WDA_EXCLUDEFROMCAPTURE = 0x00000011


class CaptureUnavailable(RuntimeError):
    pass


def capture_available() -> tuple[bool, str]:
    if os.name != "nt":
        return False, "屏幕捕获仅支持 Windows（当前非 Windows 环境）"
    return True, "Windows GDI 捕获（需游戏无边框/窗口化）"


def exclude_from_capture(hwnd: int) -> bool:
    """把自身窗口排除出屏幕捕获（Win10 2004+），失败返回 False。

    失败时降级说明：overlay 可能被识别管线看到，应把 overlay
    放在不遮挡 ROI 的位置，或用 --no-overlay 只开仪表盘。
    """
    if os.name != "nt" or not hwnd:
        return False
    try:
        import ctypes
        return bool(ctypes.windll.user32.SetWindowDisplayAffinity(
            hwnd, WDA_EXCLUDEFROMCAPTURE))
    except Exception:
        return False


_dpi_set = False


def ensure_dpi_awareness() -> None:
    """声明 Per-Monitor DPI 感知，捕获真实物理像素。

    4K + 150% 缩放时，DPI 不感知进程的 GetClientRect/BitBlt 只拿到
    2560x1440 逻辑像素且被系统缩放，模板匹配精度受损。声明后拿到
    3840x2160 原生帧，相对坐标 ROI 不受影响。
    """
    global _dpi_set
    if _dpi_set or os.name != "nt":
        return
    _dpi_set = True
    try:
        import ctypes
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(-4):
            return
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor
    except Exception:
        pass


def _user32_gdi32():
    if os.name != "nt":
        raise CaptureUnavailable(
            "屏幕捕获仅支持 Windows；当前环境请用 --no-screen "
            "只开仪表盘，或用 --recognize-image 对截图文件识别")
    ensure_dpi_awareness()
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR,
                                      ctypes.c_int]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    return ctypes, wintypes, user32, gdi32


def find_dota_window() -> int:
    """按标题找 Dota 2 窗口；找不到返回 0。"""
    ctypes, wintypes, user32, _gdi = _user32_gdi32()
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        if "dota 2" in buf.value.lower():
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(callback, 0)
    return found[0] if found else 0


class _Rect:
    pass


def capture_frame(hwnd: int | None = None) -> Frame:
    """抓一帧：指定窗口客户区 / Dota 2 窗口 / 前台窗口 / 主屏。"""
    ctypes, wintypes, user32, gdi32 = _user32_gdi32()

    target = hwnd if hwnd is not None else find_dota_window()
    if not target:
        target = user32.GetForegroundWindow()
    if target:
        rect = wintypes.RECT()
        if not user32.GetClientRect(target, ctypes.byref(rect)):
            raise CaptureUnavailable("无法获取游戏窗口客户区")
        width, height = rect.right - rect.left, rect.bottom - rect.top
        origin = wintypes.POINT(0, 0)
        user32.ClientToScreen(target, ctypes.byref(origin))
        src_x, src_y = origin.x, origin.y
    else:
        width = user32.GetSystemMetrics(0)   # SM_CXSCREEN
        height = user32.GetSystemMetrics(1)  # SM_CYSCREEN
        src_x = src_y = 0
    if width <= 0 or height <= 0:
        raise CaptureUnavailable(f"捕获区域尺寸非法: {width}x{height}")

    screen_dc = user32.GetDC(0)
    mem_dc = gdi32.CreateCompatibleDC(screen_dc)
    bitmap = gdi32.CreateCompatibleBitmap(screen_dc, width, height)
    old = gdi32.SelectObject(mem_dc, bitmap)
    try:
        SRCCOPY, CAPTUREBLT = 0x00CC0020, 0x40000000
        if not gdi32.BitBlt(mem_dc, 0, 0, width, height,
                            screen_dc, src_x, src_y, SRCCOPY | CAPTUREBLT):
            raise CaptureUnavailable("BitBlt 捕获失败（独占全屏？请改无边框）")

        class BitmapInfoHeader(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD),
                        ("biWidth", wintypes.LONG),
                        ("biHeight", wintypes.LONG),
                        ("biPlanes", wintypes.WORD),
                        ("biBitCount", wintypes.WORD),
                        ("biCompression", wintypes.DWORD),
                        ("biSizeImage", wintypes.DWORD),
                        ("biXPelsPerMeter", wintypes.LONG),
                        ("biYPelsPerMeter", wintypes.LONG),
                        ("biClrUsed", wintypes.DWORD),
                        ("biClrImportant", wintypes.DWORD)]

        header = BitmapInfoHeader()
        header.biSize = ctypes.sizeof(BitmapInfoHeader)
        header.biWidth = width
        header.biHeight = -height  # 自上而下
        header.biPlanes = 1
        header.biBitCount = 32
        header.biCompression = 0  # BI_RGB，BGRA
        buffer = ctypes.create_string_buffer(width * height * 4)
        lines = gdi32.GetDIBits(mem_dc, bitmap, 0, height, buffer,
                                ctypes.byref(header), 0)
        if lines == 0:
            raise CaptureUnavailable("GetDIBits 读取像素失败")
        bgra = buffer.raw
        rgb = bytearray(width * height * 3)
        rgb[0::3] = bgra[2::4]
        rgb[1::3] = bgra[1::4]
        rgb[2::3] = bgra[0::4]
        return Frame(width, height, rgb)
    finally:
        gdi32.SelectObject(mem_dc, old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(0, screen_dc)
