"""本地 HTTP 服务：仪表盘 + 手动修正 API。

只监听 127.0.0.1，接口只接受本机来源。状态由屏幕识别
采集线程写入 StateStore，本服务只读状态、收手动修正。
"""
from __future__ import annotations

import json
import socket
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .data_pack import DataPack, load_seed, merge_catalog
from .crafting import craft_plan
from .auto_build import decide_build
from .engine import buy_order, recommend_all, route_status
from .community import local_pack
from .models import BUILD_STYLES, StateStore
from .talents import DEFAULT_POINTS, TOTAL_COST, TREE
from . import __version__
from .shuffle import CompanionManager, ManualBoard

INDEX_HTML = Path(__file__).parent / "web" / "index.html"

# 校准样本标签白名单：仪表盘一键存图用，文件名即标签，防路径注入
SAMPLE_LABELS = {"combat": "战斗", "shop": "商店",
                 "souvenir": "选纪念品", "augment": "选强化"}

# 点按钮时仪表盘浏览器通常盖在游戏上方，屏幕捕获抓的是合成画面，
# 立即存图会把浏览器窗口一起存进去。延迟几秒，等用户切回游戏、
# 且采集线程抓到延迟之后的新帧，再存。
SAMPLE_DELAY_SEC = 4.0


def _manual_payload_error(body: dict) -> str:
    """Reject malformed manual state before it reaches the shared store."""
    ranges = {"difficulty": (0, 6), "chapter": (0, 3),
              "round_no": (0, 10_000), "lives": (-1, 99),
              "hero_level": (0, 30), "augment_target": (0, 20),
              "gold": (0, 1_000_000)}
    list_fields = {"owned_souvenirs", "souvenir_candidates", "shop_offers",
                   "teammates", "manual_items", "owned_augments",
                   "core_augments"}
    string_fields = {"manual_hero_id", "locked_route", "opening_souvenir"}
    for key, value in body.items():
        if key == "build_style" and value not in BUILD_STYLES:
            return "流派须为 auto、physical 或 magic"
        if key in ranges:
            if value is None and key == "gold":
                continue
            if isinstance(value, bool):
                return f"{key} 必须是数字"
            if not isinstance(value, int):
                return f"{key} 必须是整数"
            number = value
            low, high = ranges[key]
            if not low <= number <= high:
                return f"{key} 范围应为 {low}–{high}"
        elif key in list_fields:
            if not isinstance(value, list) or len(value) > 100:
                return f"{key} 必须是最多 100 项的列表"
            if key == "souvenir_candidates" and len(value) > 3:
                return "纪念品最多三张"
            if any(not isinstance(v, str) and not (
                    key == "souvenir_candidates" and v is None) for v in value):
                return f"{key} 只能包含文本"
        elif key in string_fields and not isinstance(value, str):
            return f"{key} 必须是文本"
    return ""


class App:
    def __init__(self, pack: DataPack, shuffle_exe: str = "",
                 collector=None, samples_dir: Path | None = None,
                 persist_path: Path | None = None,
                 config_dir_path: Path | None = None,
                 dota_path: str = "", adapt_routes: bool = True) -> None:
        self.pack = pack
        self.base_pack = None
        self.show_overlay = threading.Event()
        self.overlay_ready = False
        self.store = StateStore(persist_path=persist_path,
                                decide_build=lambda s, frame: decide_build(s, self.pack, frame))
        self.board = ManualBoard()
        self.shuffle = CompanionManager(shuffle_exe)
        self.collector = collector  # ScreenCollector 或 None（--no-screen）
        self.screen_starting = False
        self.screen_error = ""
        self.samples_dir = samples_dir or (Path.cwd() / "samples")
        # 本地提取（v0.3.0）：产物落配置目录，回调由 app.py 注入
        # （热加载模板进识别器）。
        self.config_dir_path = config_dir_path
        self.dota_path = dota_path
        self.adapt_routes = adapt_routes
        self.on_extracted = None  # callable(templates_dir: Path)
        self._extract_lock = threading.Lock()
        self.extract_state: dict = {"running": False, "stage": "",
                                    "message": "", "error": "",
                                    "stats": None}
        if config_dir_path is not None:
            from .extract import catalog_status
            self.extract_state["catalog"] = catalog_status(config_dir_path)
        else:
            self.extract_state["catalog"] = {"has_catalog": False}

    def run_extract_now(self, dota_path: str = "") -> dict:
        """同步提取（CLI/测试用）；仪表盘走 start_extract 后台线程。"""
        from .extract import (ExtractError, catalog_status,
                              find_dota_install, load_catalog,
                              run_extraction)
        if self.config_dir_path is None:
            raise ExtractError("未配置配置目录，无法落盘提取产物")
        manual = dota_path or self.dota_path
        root, tried = find_dota_install(manual)
        if root is None:
            raise ExtractError(
                "没找到 Dota 2 安装（尝试过：" + "；".join(tried)
                + "）。在仪表盘填 dota 2 beta 目录，或 config.json "
                  "的 dota_path 后重试；当前继续用内置 seed 数据")

        def progress(stage, message, done, total):
            self.extract_state.update(stage=stage, message=message,
                                      done=done, total=total)

        stats = run_extraction(root, self.config_dir_path,
                               progress=progress)
        catalog = load_catalog(self.config_dir_path / "catalog.json")
        if catalog is not None:
            data = merge_catalog(self.base_pack or load_seed(), catalog,
                                 adapt_routes=self.adapt_routes)
            self.pack = (DataPack(data) if self.base_pack else
                         local_pack(data, self.config_dir_path))
            if self.collector is not None:
                self.collector.pack = self.pack
        if self.on_extracted is not None:
            self.on_extracted(self.config_dir_path / "templates_extract")
        self.extract_state.update(
            stats={k: stats.get(k) for k in (
                "items", "souvenirs", "augments", "heroes",
                "items_with_cost", "named_zh", "icons_ok",
                "icons_failed", "icons_total_ok", "icon_formats",
                "icon_fail_reasons", "pool_status", "pool_heroes",
                "pool_entries", "tokens_en", "tokens_zh",
                "indexed_files", "files_failed")},
            catalog=catalog_status(self.config_dir_path), error="")
        return stats

    # 自动提取失败退避：记录失败时间，24h 内不自动重试
    # （手动点提取不受影响）
    def _extract_failure_file(self):
        return (self.config_dir_path / "extract_failure.json"
                if self.config_dir_path else None)

    def _record_extract_failure(self) -> None:
        import json as _json
        import time as _time
        path = self._extract_failure_file()
        if path is None:
            return
        try:
            path.write_text(_json.dumps({"failed_at": _time.time()}),
                            encoding="utf-8")
        except OSError:
            pass

    def _clear_extract_failure(self) -> None:
        path = self._extract_failure_file()
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def auto_extract_backoff(self, now: float | None = None) -> bool:
        import json as _json
        import time as _time
        path = self._extract_failure_file()
        if path is None or not path.is_file():
            return False
        try:
            failed_at = float(_json.loads(
                path.read_text(encoding="utf-8"))["failed_at"])
        except (OSError, ValueError, KeyError, TypeError):
            return False
        return (now or _time.time()) - failed_at < 24 * 3600

    def start_extract(self, dota_path: str = "") -> dict:
        with self._extract_lock:
            if self.screen_starting:
                return dict(self.extract_state, error="识别模板正在加载，请稍后再试")
            if self.extract_state["running"]:
                return dict(self.extract_state)
            self.extract_state.update(running=True, stage="start",
                                      message="准备提取…", error="")
        def worker():
            try:
                self.run_extract_now(dota_path)
                self._clear_extract_failure()
                self.extract_state.update(stage="done",
                                          message="提取完成，数据与模板已热加载")
            except Exception as exc:  # 提取失败不拖垮服务，回退 seed
                self._record_extract_failure()
                self.extract_state.update(stage="error", error=str(exc),
                                          message="提取失败，继续用现有数据")
            finally:
                self.extract_state["running"] = False
        threading.Thread(target=worker, daemon=True,
                         name="midway-extract").start()
        return dict(self.extract_state)

    def samples_status(self) -> dict:
        counts = {label: 0 for label in SAMPLE_LABELS}
        try:
            for path in self.samples_dir.glob("*.png"):
                label = path.name.split("-", 1)[0]
                if label in counts:
                    counts[label] += 1
        except OSError:
            pass
        return {"dir": str(self.samples_dir), "counts": counts,
                "labels": SAMPLE_LABELS}

    def save_sample(self, label: str,
                    delay_sec: float = SAMPLE_DELAY_SEC,
                    fresh_timeout_sec: float = 3.0) -> dict:
        """延迟后把采集线程的新帧存为校准样本（PNG + 同名 JSON 说明）。

        用户在仪表盘点一下即可，不用敲 --capture-sample 命令；
        点完立刻切回游戏，delay_sec 后自动存切回后的画面，避免
        浏览器窗口遮挡游戏被一起存进去。JSON 带上当时的识别状态，
        校准时不用再问分辨率/场景。delay_sec=0 时立即存最近一帧
        （仪表盘在副屏、不遮挡游戏时可用，测试也走这条）。
        """
        if label not in SAMPLE_LABELS:
            return {"ok": False, "error": f"未知样本标签: {label}"}
        collector = self.collector
        if collector is None or (delay_sec <= 0 and collector.last_frame is None):
            return {"ok": False,
                    "error": "还没有可用的游戏画面（屏幕采集未启动或游戏不在前台），"
                             "进局后再点"}
        if delay_sec > 0:
            deadline = time.time() + delay_sec
            time.sleep(delay_sec)
            # 只接受延迟结束之后抓到的新帧；等不到说明采集停了，
            # 宁可报错也不要存一张可能被浏览器遮挡的旧帧。
            wait_until = deadline + fresh_timeout_sec
            while getattr(collector, "last_frame_at", 0.0) < deadline:
                if time.time() >= wait_until:
                    return {"ok": False,
                            "error": "延迟后没等到新的游戏画面（采集可能停了），"
                                     "切回游戏确认仪表盘帧数在涨后再点"}
                time.sleep(0.05)
        frame = getattr(collector, "last_frame", None)
        age = time.time() - getattr(collector, "last_frame_at", 0.0)
        if frame is None or age > 5.0:
            return {"ok": False,
                    "error": "还没有可用的游戏画面（屏幕采集未启动或游戏不在前台），"
                             "进局后再点"}
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.samples_dir.mkdir(parents=True, exist_ok=True)
        image_path = self.samples_dir / f"{label}-{stamp}.png"
        suffix = 2
        while image_path.exists():
            image_path = self.samples_dir / f"{label}-{stamp}-{suffix}.png"
            suffix += 1
        frame.save_png(image_path)
        state = self.store.get()
        meta = {"label": label, "label_zh": SAMPLE_LABELS[label],
                "saved_at": datetime.now().isoformat(timespec="seconds"),
                "width": frame.width, "height": frame.height,
                "delay_sec": delay_sec,
                "scene": state.scene, "recognition": state.recognition,
                "hero_id": state.hero_id, "gold": state.gold}
        image_path.with_suffix(".json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"ok": True, "file": image_path.name,
                "path": str(image_path), "samples": self.samples_status()}

    def mark_next_route_item(self) -> str | None:
        """把购买顺序的「下一件」标记为已拥有，返回装备名。

        供 HUD 快捷键 Ctrl+Alt+B 调用：局内买完不用切出游戏去
        仪表盘点选。无路线/已买完时返回 None，不改状态。
        """
        order = buy_order(self.store.get(), self.pack)
        next_item = (order or {}).get("next_item")
        if not next_item:
            return None
        return next_item if self.store.add_manual_item(next_item) else None

    def confirm_candidate(self, index: int) -> str | None:
        """确认当前选择场景第 index+1 张候选（Ctrl+Alt+1/2/3，v0.2.8）。

        纪念品→已拥有（首件自动填开局纪念品）；强化→强化栏。
        非选择场景/卡位不存在/未认清（None）/已登记时不改状态，
        返回 None；成功返回候选名。
        """
        state = self.store.get()
        if self.collector and (self.collector.last_error or
                               time.time() - state.last_screen_at > 3):
            return None
        if state.scene == "souvenir":
            candidates, add = state.souvenir_candidates, \
                self.store.add_owned_souvenir
        elif state.scene == "augment":
            candidates, add = state.augment_candidates, \
                self.store.add_owned_augment
        else:
            return None
        if not 0 <= index < len(candidates):
            return None
        name = candidates[index]
        if not name:
            return None
        return name if add(name) else None

    def accept_route_suggestion(self) -> str | None:
        """接受路线锁定建议（Ctrl+Alt+L，v0.2.8）。无建议不改状态。"""
        status = route_status(self.store.get(), self.pack)
        if status.get("suggested_unlock"):
            # 换纪念品后路线失效提示时，Ctrl+Alt+L 改为解锁（v0.2.9）
            self.store.update_manual({"locked_route": ""})
            return ""
        suggested = status.get("suggested_route")
        if not suggested:
            return None
        patch = {"locked_route": suggested}
        if status.get("opening_souvenir"):
            patch["opening_souvenir"] = status["opening_souvenir"]
        self.store.update_manual(patch)
        return suggested

    def reset_run(self) -> None:
        """新一局：清状态+落盘+棋盘，并重置采集投票滤波，
        否则同英雄 patch 永不重发（v0.2.8）。"""
        self.store.reset_run()
        self.board = ManualBoard()
        if self.collector is not None:
            self.collector.reset_filter()

    def hud_payload(self, target: str = "", talent_points: int = DEFAULT_POINTS) -> dict:
        state = self.store.get()
        pack = self.pack
        rec = recommend_all(state, pack, talent_points)
        if target:
            rec["selected_plan"] = craft_plan(pack, target, rec["owned_items"], state)
        return {
            "state": state.to_dict(),
            "recommendations": rec,
            "board": self.board.to_dict(),
            "screen": (self.collector.status() if self.collector
                       else {"running": False, "starting": self.screen_starting,
                             "last_error": "" if self.screen_starting else
                             self.screen_error or "屏幕采集未启用"}),
            "extract": dict(self.extract_state),
        }


    def state_payload(self, target: str = "", talent_points: int = DEFAULT_POINTS) -> dict:
        return {**self.hud_payload(target, talent_points), "shuffle": self.shuffle.status(),
                "samples": self.samples_status()}


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        # 本地 UI 使用短连接。异常请求和临时客户端能及时释放 socket。
        protocol_version = "HTTP/1.0"

        def log_message(self, *args):  # 静默，避免刷屏
            pass

        def _send(self, code: int, body: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj: dict) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _read_json(self) -> dict | None:
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0 or length > 1_000_000:
                    return None
                value = json.loads(self.rfile.read(length).decode("utf-8"))
                return value if isinstance(value, dict) else None
            except (ValueError, UnicodeDecodeError):
                return None

        def _is_local(self) -> bool:
            return self.client_address[0] in ("127.0.0.1", "::1")

        def do_GET(self):  # noqa: N802
            if self.path in ("/", "/index.html"):
                self._send(200, INDEX_HTML.read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/api/state" or self.path.startswith("/api/state?"):
                query = parse_qs(urlsplit(self.path).query)
                target = query.get("target", [""])[0]
                try:
                    points = int(query.get("points", [DEFAULT_POINTS])[0])
                    if not 0 <= points <= TOTAL_COST:
                        raise ValueError
                except ValueError:
                    self._json(400, {"error": f"升级总点数须为 0 到 {TOTAL_COST} 的整数"})
                    return
                self._json(200, app.state_payload(target[:200], points))
            elif self.path == "/api/compact" or self.path.startswith("/api/compact?"):
                from .overlay import overlay_text
                target = parse_qs(urlsplit(self.path).query).get("target", [""])[0]
                self._json(200, {"text": overlay_text(app.hud_payload(target[:200]), compact=True)})
            elif self.path == "/api/meta":
                self._json(200, {
                    "version": __version__,
                    "talents": {"tree": TREE, "default": DEFAULT_POINTS, "total": TOTAL_COST},
                    "heroes": [{"id": h["id"], "name_zh": h["name_zh"],
                                "name_en": h.get("name_en", ""),
                                "tier": h.get("tier"),
                                "roles": h.get("roles", []),
                                "routes": h.get("routes", []),
                                "popular_souvenirs":
                                    h.get("popular_souvenirs", [])}
                               for h in app.pack.data["heroes"]],
                    "souvenirs": list(dict.fromkeys([*app.pack.souvenirs, *app.pack.souvenir_aliases])),
                    "items": sorted(app.pack.items.keys()),
                    "craftable": sorted(n for n, m in app.pack.items.items()
                                        if m.get("recipe") and not m.get("recipe_incomplete")),
                    "augments": sorted(app.pack.augments),
                    "patch": app.pack.patch,
                })
            elif self.path == "/api/diagnostics":
                # 诊断导出（v0.2.9）：报障时一键复制，不含样本图/隐私
                payload = app.state_payload()
                self._json(200, {
                    "version": __version__, "patch": app.pack.patch,
                    "data_generated_at": app.pack.generated_at,
                    "screen": payload["screen"],
                    "scene": payload["state"].get("scene"),
                    "recognition": payload["state"].get("recognition"),
                    "samples": payload["samples"],
                    "shuffle_installed": payload["shuffle"].get("installed"),
                    "extract_catalog": app.extract_state.get("catalog"),
                    "extract_stats": app.extract_state.get("stats"),
                    "extract_error": app.extract_state.get("error"),
                })
            elif self.path == "/health":
                self._json(200, {"ok": True})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            if not self._is_local():
                self._json(403, {"error": "local only"})
                return
            origin = self.headers.get("Origin")
            if origin and origin not in {
                    f"http://{host}:{self.server.server_port}"
                    for host in ("127.0.0.1", "localhost")}:
                self._json(403, {"error": "只接受本地仪表盘请求"})
                return
            body = self._read_json()
            if body is None:
                self._json(400, {"error": "请求体必须是有效 JSON 对象"})
                return
            if self.path in ("/api/item", "/api/augment", "/api/souvenir"):
                name = body.get("name")
                if not isinstance(name, str) or not name.strip() or len(name) > 200:
                    self._json(400, {"error": "请填写有效名称"})
                    return
            if self.path == "/api/overlay/show":
                if app.overlay_ready:
                    app.show_overlay.set()
                self._json(200, {"shown": app.overlay_ready})
            elif self.path == "/api/souvenir":
                app.store.add_owned_souvenir(app.pack.souvenir_name(name.strip()))
                self._json(200, app.state_payload())
            elif self.path == "/api/manual":
                error = _manual_payload_error(body)
                if error:
                    self._json(400, {"error": error})
                    return
                if "owned_souvenirs" in body:
                    body["owned_souvenirs"] = list(dict.fromkeys(
                        app.pack.souvenir_name(n.strip()) for n in body["owned_souvenirs"]
                        if isinstance(n, str) and n.strip()))
                app.store.update_manual(body)
                self._json(200, app.state_payload())
            elif self.path == "/api/augment":
                # 强化栏增删（v0.2.5）：识别候选需用户一键确认加入，
                # 不自动确认选了哪张
                action = str(body.get("action", ""))
                name = str(body.get("name", ""))
                if action == "add":
                    app.store.add_owned_augment(name)
                elif action == "remove":
                    app.store.remove_owned_augment(name)
                elif action == "core":
                    app.store.set_core_augment(name, True)
                elif action == "uncore":
                    app.store.set_core_augment(name, False)
                else:
                    self._json(400, {"error": f"未知强化栏操作: {action}"})
                    return
                self._json(200, app.state_payload())
            elif self.path == "/api/item":
                # 手动已拥有装备增删（v0.2.6）：装备栏识别未校准，
                # 章节购买顺序靠仪表盘点选推进
                action = str(body.get("action", ""))
                name = str(body.get("name", "")).strip()
                if not name:
                    self._json(400, {"error": "装备名不能为空"})
                    return
                if action == "add":
                    app.store.add_manual_item(name)
                elif action == "remove":
                    app.store.remove_manual_item(name)
                else:
                    self._json(400, {"error": f"未知装备操作: {action}"})
                    return
                self._json(200, app.state_payload())
            elif self.path == "/api/reset":
                app.reset_run()
                self._json(200, app.state_payload())
            elif self.path == "/api/board/mark":
                try:
                    index = body["index"]
                    if not isinstance(index, int) or isinstance(index, bool):
                        raise ValueError("格子下标必须是整数")
                    app.board.mark(index, str(body["reward"]))
                except (KeyError, ValueError) as exc:
                    self._json(400, {"error": str(exc)})
                    return
                self._json(200, app.board.to_dict())
            elif self.path == "/api/board/swap":
                try:
                    app.board.swap(body["a"], body["b"])
                except (KeyError, TypeError, ValueError, IndexError) as exc:
                    self._json(400, {"error": str(exc)})
                    return
                self._json(200, app.board.to_dict())
            elif self.path == "/api/board/reset":
                app.board = ManualBoard()
                self._json(200, app.board.to_dict())
            elif self.path == "/api/shuffle/launch":
                self._json(200, app.shuffle.launch())
            elif self.path == "/api/shuffle/stop":
                self._json(200, app.shuffle.stop())
            elif self.path == "/api/extract":
                # 本地提取游戏数据（v0.3.0）：后台线程，状态走
                # /api/state 的 extract 字段轮询
                self._json(200, app.start_extract(
                    str(body.get("dota_path", ""))))
            elif self.path == "/api/sample":
                result = app.save_sample(str(body.get("label", "")))
                self._json(200 if result["ok"] else 400, result)
            else:
                self._json(404, {"error": "not found"})

    return Handler


class _SingleInstanceHTTPServer(ThreadingHTTPServer):
    """本机服务不允许地址复用，避免 Windows 上双实例同时监听。"""

    allow_reuse_address = False

    def server_bind(self) -> None:
        # SO_EXCLUSIVEADDRUSE prevents another process from stealing the
        # listener on Windows even when the platform's reuse semantics differ.
        option = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if option is not None:
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, option, 1)
            except OSError:
                pass
        super().server_bind()


def serve(app: App, port: int) -> ThreadingHTTPServer:
    server = _SingleInstanceHTTPServer(("127.0.0.1", port), make_handler(app))
    server.daemon_threads = True
    return server
