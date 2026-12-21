"""本地 HTTP 服务：仪表盘 + 手动修正 API。

只监听 127.0.0.1，接口只接受本机来源。状态由屏幕识别
采集线程写入 StateStore，本服务只读状态、收手动修正。
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .data_pack import DataPack
from .engine import recommend_all
from .models import StateStore
from .shuffle import CompanionManager, ManualBoard

INDEX_HTML = Path(__file__).parent / "web" / "index.html"


class App:
    def __init__(self, pack: DataPack, shuffle_exe: str = "",
                 collector=None) -> None:
        self.pack = pack
        self.store = StateStore()
        self.board = ManualBoard()
        self.shuffle = CompanionManager(shuffle_exe)
        self.collector = collector  # ScreenCollector 或 None（--no-screen）

    def state_payload(self) -> dict:
        state = self.store.get()
        return {
            "state": state.to_dict(),
            "recommendations": recommend_all(state, self.pack),
            "shuffle": self.shuffle.status(),
            "board": self.board.to_dict(),
            "screen": (self.collector.status() if self.collector
                       else {"running": False, "last_error": "屏幕采集未启用"}),
        }


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # 静默，避免刷屏
            pass

        def _send(self, code: int, body: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj: dict) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 1_000_000:
                return {}
            try:
                return json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return {}

        def _is_local(self) -> bool:
            return self.client_address[0] in ("127.0.0.1", "::1")

        def do_GET(self):  # noqa: N802
            if self.path in ("/", "/index.html"):
                self._send(200, INDEX_HTML.read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/api/state":
                self._json(200, app.state_payload())
            elif self.path == "/api/meta":
                self._json(200, {
                    "heroes": [{"id": h["id"], "name_zh": h["name_zh"],
                                "tier": h.get("tier")}
                               for h in app.pack.data["heroes"]],
                    "souvenirs": [s["name_zh"] for s in app.pack.data["souvenirs"]],
                    "patch": app.pack.patch,
                })
            elif self.path == "/health":
                self._json(200, {"ok": True})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            if not self._is_local():
                self._json(403, {"error": "local only"})
                return
            body = self._read_json()
            if self.path == "/api/manual":
                app.store.update_manual(body)
                self._json(200, app.state_payload())
            elif self.path == "/api/reset":
                app.store.reset_run()
                app.board = ManualBoard()
                self._json(200, app.state_payload())
            elif self.path == "/api/board/mark":
                try:
                    app.board.mark(int(body["index"]), str(body["reward"]))
                except (KeyError, ValueError) as exc:
                    self._json(400, {"error": str(exc)})
                    return
                self._json(200, app.board.to_dict())
            elif self.path == "/api/board/swap":
                app.board.swap(int(body["a"]), int(body["b"]))
                self._json(200, app.board.to_dict())
            elif self.path == "/api/board/reset":
                app.board = ManualBoard()
                self._json(200, app.board.to_dict())
            elif self.path == "/api/shuffle/launch":
                self._json(200, app.shuffle.launch())
            elif self.path == "/api/shuffle/stop":
                self._json(200, app.shuffle.stop())
            else:
                self._json(404, {"error": "not found"})

    return Handler


def serve(app: App, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    server.daemon_threads = True
    return server
