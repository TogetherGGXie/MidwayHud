"""Regression tests for the embedded HUD and the local-only wake endpoint."""
import ctypes
import tempfile
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.request import urlopen
import json

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from midway_hud.app import _start_screen, main, show_existing_overlay
from midway_hud.config import Config
from midway_hud.data_pack import DataPack, load_seed
from midway_hud.hud_mouse import (HudMouse, WindowPos, resize_edge, WM_CAPTURECHANGED,
                                  WM_MOUSEACTIVATE, WM_LBUTTONDOWN,
                                  WM_LBUTTONUP, WM_LBUTTONDBLCLK, WM_MOUSEMOVE,
                                  WM_MOUSEWHEEL, WM_WINDOWPOSCHANGING)
from midway_hud.overlay import (SWP_NOACTIVATE, TOPMOST_FLAGS, VK_B, WS_EX_NOACTIVATE,
                                WS_EX_TOPMOST)
from midway_hud.server import App, serve
from midway_hud.web_overlay import WebOverlay, drag_bounds, fit_bounds, is_covered, mode_size


class WebOverlayTests(unittest.TestCase):
    def setUp(self):
        self.app = MagicMock()
        self.app.show_overlay = threading.Event()
        self.hud = WebOverlay(self.app, "http://127.0.0.1/")
        self.hud.window = MagicMock()
        self.hud.window.native.Handle.ToInt64.return_value = 2**33 + 7
        self.api = self.hud.api = MagicMock()
        self.api.GetForegroundWindow.return_value = 888
        self.api.IsIconic.return_value = False
        self.api.GetWindowLongW.return_value = WS_EX_TOPMOST
        self.api.GetWindow.return_value = 0
        self.api.GetAsyncKeyState.return_value = 0
        self.hud._hwnd = 2**33 + 7

    def test_restores_z_order_without_activating(self):
        self.hud._raise()
        self.hud._raise()
        self.api.SetWindowPos.assert_called_once_with(2**33 + 7, -1, 0, 0, 0, 0, TOPMOST_FLAGS)
        self.api.GetWindowLongW.return_value = 0
        self.hud._raise()
        self.assertEqual(self.api.SetWindowPos.call_count, 2)
        self.api.GetForegroundWindow.return_value = 777
        self.hud._raise()
        self.assertEqual(self.api.SetWindowPos.call_count, 3)

    def test_other_topmost_overlaps(self):
        def rect(hwnd, out):
            out._obj.left = 0 if hwnd == 1 else 40
            out._obj.right = out._obj.left + 80
            out._obj.bottom = 90
            return True
        self.api.GetWindowRect.side_effect = rect
        self.api.GetWindow.side_effect = lambda hwnd, _: 2 if hwnd == 1 else 0
        self.api.GetAncestor.return_value = 2
        self.assertTrue(is_covered(self.api, 1))
        self.api.GetAncestor.return_value = 1
        self.assertFalse(is_covered(self.api, 1))

    def test_hidden_stays_hidden_until_requested(self):
        self.hud._toggle()
        self.hud._tick()
        self.api.SetWindowPos.assert_not_called()
        self.app.show_overlay.set()
        self.hud._tick()
        self.assertFalse(self.hud.hidden)
        self.api.ShowWindow.assert_called_once_with(self.hud._hwnd, 4)
        self.api.SetWindowPos.assert_called_once()

    def test_dashboard_is_opt_in_and_uses_instance_url(self):
        with patch("midway_hud.web_overlay.webbrowser.open", return_value=True) as opened:
            self.hud._show()
            opened.assert_not_called()
            self.assertTrue(self.hud._open_dashboard())
            opened.assert_called_once_with(self.hud.url)
            opened.side_effect = OSError("browser unavailable")
            self.assertFalse(self.hud._open_dashboard())

    def test_tray_is_disposed_on_exit(self):
        tray = self.hud._tray = MagicMock()
        self.hud._closing()
        self.assertFalse(tray.Visible)
        tray.ContextMenuStrip.Dispose.assert_called_once()
        tray.Dispose.assert_called_once()
        self.assertFalse(self.app.overlay_ready)

    def test_window_close_uses_native_event_without_js_reply(self):
        form = self.hud.window.native
        event = form.webview.CoreWebView2.WindowCloseRequested
        self.hud._bind_close(form.webview)
        event.__iadd__.assert_called_once_with(self.hud._request_close)
        with patch.dict(sys.modules, {"System": SimpleNamespace(Action=lambda fn: fn)}):
            self.hud._request_close()
        form.BeginInvoke.assert_called_once_with(form.Close)

    def test_minimized_and_game_foreground(self):
        self.api.IsIconic.return_value = True
        with patch("midway_hud.web_overlay.find_dota_window", return_value=888):
            self.hud._raise()
        self.api.ShowWindow.assert_called_once_with(self.hud._hwnd, 4)

    def test_hotkey_repeat(self):
        with patch("midway_hud.web_overlay.hotkey_pressed", side_effect=lambda _, key: key == VK_B):
            self.hud._tick()
            self.hud._tick()
        self.app.mark_next_route_item.assert_called_once()

    def test_negative_monitor_and_work_area(self):
        area = SimpleNamespace(Left=-1600, Top=0, Width=1600, Height=860,
                               Right=0, Bottom=860)
        self.assertEqual(fit_bounds(-50, 80, 700, 950, area), (-700, 0, 700, 860))
        self.assertEqual(fit_bounds(-1550, 80, 600, 400, area), (-1550, 80, 600, 400))

    def test_resize_limits_keep_opposite_edge_fixed(self):
        area = SimpleNamespace(Left=-1600, Top=0, Width=1600, Height=860, Right=0, Bottom=860)
        rect = SimpleNamespace(Left=-1000, Top=120, Right=-400, Bottom=740)
        self.assertEqual(drag_bounds(rect, "tl", 700, 800, (360, 320), area),
                         (-760, 420, 360, 320))
        self.assertEqual(drag_bounds(rect, "br", 700, 800, (360, 320), area),
                         (-1000, 120, 1000, 740))
        self.assertEqual(drag_bounds(rect, "l", -700, 35, (360, 320), area),
                         (-1600, 120, 1200, 620))

    def test_resize_saved_per_mode_with_unchanged_position(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "prefs.json"
            cfg = Config(overlay_sizes={"compact": [402, 205]})
            hud = WebOverlay(self.app, "", x=0, y=0, sizes=cfg.overlay_sizes,
                             on_move=lambda *_: cfg.save(file))
            form = SimpleNamespace(Left=0, Top=0, Width=735, Height=1125,
                                   Handle=self.hud.window.native.Handle)
            form.Bounds = SimpleNamespace(Left=0, Top=0, Right=735, Bottom=1125)
            def apply(left, top, width, height):
                form.Width, form.Height = width, height
            form.SetBounds = apply
            hud.window = SimpleNamespace(native=form)
            hud.api = self.api
            self.api.GetDpiForWindow.return_value = 144
            screen = MagicMock()
            screen.FromControl().WorkingArea = SimpleNamespace(
                Left=0, Top=0, Right=3840, Bottom=2160, Width=3840, Height=2160)
            with patch.dict(sys.modules, {"System.Windows.Forms": SimpleNamespace(Screen=screen)}):
                hud._drag_resize("br", 90, -150)
                hud._remember(flush=True)
                restored = Config.load(file).overlay_sizes
                self.assertEqual(mode_size("panel", restored), (550, 650))
                self.assertEqual(mode_size("compact", restored), (402, 205))
                hud._reset_size()
                hud._remember(flush=True)
                self.assertEqual(Config.load(file).overlay_sizes, {"compact": [402, 205]})
            self.assertEqual(mode_size("panel", {"panel": ["bad", 20]}), (490, 750))
            self.assertEqual(mode_size("panel", {"panel": [12, 15]}), (360, 320))

    def test_full_dashboard_uses_title_drag_only(self):
        webview = MagicMock()
        with patch.dict(sys.modules, {"webview": webview}), patch(
                "midway_hud.web_overlay.window_api"), patch(
                "midway_hud.web_overlay.ensure_dpi_awareness"), patch(
                "midway_hud.config.config_dir", return_value=MagicMock()), patch(
                "midway_hud.web_overlay.os.name", "nt"):
            self.hud._timer = MagicMock()
            self.hud.run()
        kwargs = webview.create_window.call_args.kwargs
        self.assertTrue(kwargs["on_top"])
        self.assertIs(kwargs["easy_drag"], False)
        self.assertIs(kwargs["focus"], False)
        self.assertLess(kwargs["width"], 840)
        self.assertEqual(webview.create_window.call_args.args[1], self.hud.url)

    def test_explicit_input_only_restores_previous_game(self):
        self.hud._mouse = SimpleNamespace(editing=False)
        view = self.hud.window.native.webview
        with patch("midway_hud.web_overlay.find_dota_window", return_value=888):
            self.hud._set_editing(True)
            self.assertTrue(view.Enabled)
            view.Focus.assert_called_once()
            self.api.GetForegroundWindow.return_value = self.hud._hwnd
            self.hud._set_editing(False)
            self.assertFalse(view.Enabled)
            self.api.SetForegroundWindow.assert_called_once_with(888)
            self.assertTrue(self.api.SetWindowLongW.call_args.args[-1] & WS_EX_NOACTIVATE)

    def test_alt_tab_never_steals_focus_back(self):
        self.hud._mouse = SimpleNamespace(editing=False)
        with patch("midway_hud.web_overlay.find_dota_window", return_value=888):
            self.hud._set_editing(True)
            self.hud._deactivated()
            self.assertFalse(self.hud._mouse.editing)
            self.api.GetForegroundWindow.return_value = 777
            self.hud._set_editing(True)
            self.api.GetForegroundWindow.return_value = self.hud._hwnd
            self.hud._set_editing(False)
        self.api.SetForegroundWindow.assert_not_called()

    def test_compact_and_wake_api(self):
        app = App(DataPack(load_seed()))
        server = serve(app, 0)
        url = f"http://127.0.0.1:{server.server_port}/"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            self.assertFalse(show_existing_overlay(url))
            app.overlay_ready = True
            self.assertTrue(show_existing_overlay(url))
            self.assertTrue(app.show_overlay.is_set())
            with urlopen(url + "api/compact", timeout=2) as response:
                self.assertIn("未识别英雄", json.load(response)["text"])
        finally:
            server.shutdown()
            server.server_close()


class DesktopLaunchTests(unittest.TestCase):
    def setUp(self):
        self.app = App(DataPack(load_seed()))
        self.args = SimpleNamespace(templates="", no_auto_extract=True)

    def launch(self):
        with patch("midway_hud.app.build_pack", return_value=self.app.pack), patch(
                "midway_hud.app.Config.load", return_value=Config()), patch(
                "midway_hud.app.build_recognizer") as load, patch(
                "midway_hud.app.webbrowser.open") as opened:
            code = main(["--no-screen"])
            opened.assert_not_called()
            load.assert_not_called()
            return code

    def test_second_launch_never_opens_browser_during_startup(self):
        with patch("midway_hud.app.serve", side_effect=OSError), patch(
                "midway_hud.app.existing_instance", return_value=True), patch(
                "midway_hud.app.show_existing_overlay", return_value=False) as wake:
            self.assertEqual(self.launch(), 0)
            wake.assert_called_once()

    def test_webview_failure_starts_text_hud_only(self):
        with patch("midway_hud.app.serve"), patch(
                "midway_hud.web_overlay.WebOverlay", side_effect=RuntimeError), patch(
                "midway_hud.overlay.Overlay") as text_hud:
            self.assertEqual(self.launch(), 0)
            text_hud.return_value.run.assert_called_once()

    def test_loader_stops_if_closed_during_startup(self):
        stop = threading.Event()
        self.app.screen_starting = True
        self.assertTrue(self.app.hud_payload()["screen"]["starting"])
        with patch("midway_hud.app.build_recognizer", side_effect=lambda *_: stop.set()), patch(
                "midway_hud.app.ScreenCollector") as collect:
            _start_screen(self.app, Config(), self.args, stop)
            collect.assert_not_called()
        self.assertFalse(self.app.screen_starting)

    def test_missing_templates_do_not_break_manual_dashboard(self):
        self.app.screen_starting = True
        with patch("midway_hud.app.build_recognizer", side_effect=ValueError("bad layout")):
            _start_screen(self.app, Config(), self.args, threading.Event())
        screen = self.app.hud_payload()["screen"]
        self.assertFalse(screen["starting"])
        self.assertIn("bad layout", screen["last_error"])


class HudMouseTests(unittest.TestCase):
    def setUp(self):
        self.mouse = object.__new__(HudMouse)
        self.mouse.com = MagicMock()
        self.mouse.api = self.api = MagicMock()
        self.api.GetDpiForWindow.return_value = 144
        self.mouse.view = MagicMock()
        self.mouse.view.Left = self.mouse.view.Top = 0
        self.dispatch = self.mouse.view.CoreWebView2.CallDevToolsProtocolMethodAsync
        self.mouse.editing = False
        self.mouse.clicks = 1
        self.mouse.drag_rect = (0, 0, 120, 30)
        self.mouse.drag = None
        self.mouse.sizing = self.mouse.on_resize = None

    def send(self, msg, wp=0, lp=0):
        return self.mouse._proc(2**33, msg, wp, lp, 1, 0)

    def test_passive_window(self):
        self.assertEqual(self.send(WM_MOUSEACTIVATE), 3)
        pos = WindowPos()
        pos.flags = 4
        self.send(WM_WINDOWPOSCHANGING, 0, ctypes.addressof(pos))
        self.assertEqual(pos.flags, 4 | SWP_NOACTIVATE)
        self.mouse.editing = True
        self.mouse.com.DefSubclassProc.return_value = 1
        self.assertEqual(self.send(WM_MOUSEACTIVATE), 1)

    def test_dpi_double_click_and_wheel(self):
        self.send(WM_LBUTTONDBLCLK, 1, 90 << 16 | 60)
        self.send(WM_LBUTTONUP, 0, 90 << 16 | 60)
        events = [json.loads(call.args[1]) for call in self.dispatch.call_args_list]
        self.assertEqual([e["type"] for e in events], ["mousePressed", "mouseReleased"])
        self.assertEqual([e["clickCount"] for e in events], [2, 2])
        self.assertEqual((events[0]["x"], events[0]["y"]), (40, 60))
        self.send(WM_MOUSEWHEEL, 0xff88 << 16, 60 << 16 | 0xffe2)
        self.api.ScreenToClient.assert_called_once()
        event = json.loads(self.dispatch.call_args.args[1])
        self.assertEqual((event["x"], event["deltaY"]), (-20, 120))

    def test_title_drag_without_activation_or_page_click(self):
        self.send(WM_LBUTTONDOWN, 1, 15 << 16 | 30)
        self.send(WM_MOUSEMOVE, 1, 21 << 16 | 45)
        self.send(WM_LBUTTONUP, 0, 21 << 16 | 45)
        self.api.SetWindowPos.assert_called_once_with(2**33, None, 15, 6, 0, 0, 0x15)
        self.dispatch.assert_not_called()

    def test_resize_hit_areas_and_page_padding(self):
        for pos, expected in [((1, 1), "tl"), ((4, 125), "l"), ((276, 1), "t"),
                              ((399, 1), "tr"), ((399, 100), "r"), ((390, 288), "br"),
                              ((204, 296), "b"), ((1, 299), "bl"), ((380, 20), "")]:
            self.assertEqual(resize_edge(*pos, 400, 300), expected)
        self.mouse.view.Left = self.mouse.view.Top = 8
        self.send(WM_MOUSEMOVE, 0, 98 << 16 | 68)
        event = json.loads(self.dispatch.call_args.args[1])
        self.assertEqual((event["x"], event["y"]), (40, 60))

    def test_resize_consumes_mouse_and_cancels_on_lost_capture(self):
        def rect(_, out):
            out._obj.right, out._obj.bottom = 735, 1125
            return True
        self.api.GetClientRect.side_effect = rect
        self.mouse.on_resize = MagicMock()
        self.mouse.cursors = {"br": 1}
        self.send(WM_LBUTTONDOWN, 1, 1110 << 16 | 720)
        self.send(WM_MOUSEMOVE, 1, 1150 << 16 | 756)
        self.mouse.on_resize.assert_called_once_with("br", 36, 40)
        self.send(WM_CAPTURECHANGED)
        self.assertIsNone(self.mouse.sizing)
        self.dispatch.assert_not_called()

    def test_outward_drag_outside_nonactive_window(self):
        self.mouse.on_resize = MagicMock()
        self.mouse.sizing = ("r", -3, 85)
        self.api.GetAsyncKeyState.return_value = 0x8000
        def cursor(out):
            out._obj.x, out._obj.y = 880, 85
            return True
        def rect(_, out):
            out._obj.right, out._obj.bottom = 735, 1125
            return True
        self.api.GetCursorPos.side_effect = cursor
        self.api.GetClientRect.side_effect = rect
        self.mouse.continue_resize(101)
        self.mouse.on_resize.assert_called_once_with("r", 148, 0)
        self.api.GetAsyncKeyState.return_value = 0
        self.api.GetCapture.return_value = 101
        self.mouse.continue_resize(101)
        self.assertIsNone(self.mouse.sizing)
        self.api.ReleaseCapture.assert_called_once()
