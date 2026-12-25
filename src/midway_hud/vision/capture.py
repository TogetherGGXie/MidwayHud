"""Windows 屏幕捕获（ctypes GDI，零依赖、零注入）。

抓 Dota 2 窗口客户区：EnumWindows 按标题匹配 "Dota 2"，
失焦时暂停采集。只读可见像素，不读游戏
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
        from ctypes import wintypes
        affinity = ctypes.windll.user32.SetWindowDisplayAffinity
        affinity.argtypes = [wintypes.HWND, wintypes.DWORD]
        affinity.restype = wintypes.BOOL
        return bool(affinity(hwnd, WDA_EXCLUDEFROMCAPTURE))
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
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR,
                                      ctypes.c_int]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetClientRect.restype = wintypes.BOOL
    user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    user32.ClientToScreen.restype = wintypes.BOOL
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             ctypes.c_int, wintypes.HDC, ctypes.c_int, ctypes.c_int,
                             wintypes.DWORD]
    gdi32.BitBlt.restype = wintypes.BOOL
    gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, ctypes.c_uint,
                                ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p,
                                ctypes.c_uint]
    gdi32.GetDIBits.restype = ctypes.c_int
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL
    return ctypes, wintypes, user32, gdi32


def find_dota_window() -> int:
    """按标题找 Dota 2 窗口；找不到返回 0。"""
    ctypes, wintypes, user32, _gdi = _user32_gdi32()
    found: list[int] = []

    def is_dota_process(hwnd: int) -> bool:
        """标题可被浏览器伪造，额外确认窗口属于 dota2.exe。"""
        pid = wintypes.DWORD()
        if not user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)) or not pid.value:
            return False
        try:
            kernel32 = ctypes.windll.kernel32
            # QueryFullProcessImageNameW only needs limited query access.
            # GetModuleBaseNameW also needs VM_READ and fails for ordinary
            # Dota processes without elevation.
            access = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.QueryFullProcessImageNameW.argtypes = [
                wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                ctypes.POINTER(wintypes.DWORD)]
            kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            handle = kernel32.OpenProcess(access, False, pid.value)
            if not handle:
                return False
            try:
                buf = ctypes.create_unicode_buffer(32768)
                size = wintypes.DWORD(len(buf))
                if not kernel32.QueryFullProcessImageNameW(
                        handle, 0, buf, ctypes.byref(size)):
                    return False
                executable = buf.value.replace("/", "\\").rsplit("\\", 1)[-1]
                return executable.lower() == "dota2.exe"
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            # 无法确认进程身份时拒绝采集，避免把其他窗口当成游戏。
            return False

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip().lower()
        # Steam 启动参数和本地化可能在标题后追加版本/渲染器信息，
        # 只接受以 Dota 2 开头的标题，避免把浏览器搜索结果误当游戏。
        if (title == "dota 2" or title.startswith("dota 2 -")) and is_dota_process(hwnd):
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(callback, 0)
    return found[0] if found else 0


def capture_frame(hwnd: int | None = None) -> Frame:
    """只截取前台游戏客户区，切出后暂停。"""
    ctypes, wintypes, user32, gdi32 = _user32_gdi32()
    target = hwnd if hwnd is not None else find_dota_window()
    if not target:
        raise CaptureUnavailable("等待 Dota 2 启动")
    if user32.GetForegroundWindow() != target or user32.IsIconic(target):
        raise CaptureUnavailable("切回 Dota 2 后自动恢复识别")
    rect = wintypes.RECT()
    if not user32.GetClientRect(target, ctypes.byref(rect)):
        raise CaptureUnavailable("无法获取游戏窗口客户区")
    width, height = rect.right - rect.left, rect.bottom - rect.top
    origin = wintypes.POINT(0, 0)
    if not user32.ClientToScreen(target, ctypes.byref(origin)):
        raise CaptureUnavailable("无法定位游戏窗口")
    src_x, src_y = origin.x, origin.y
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
        if user32.GetForegroundWindow() != target:
            raise CaptureUnavailable("切回 Dota 2 后自动恢复识别")
        if lines != height:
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
