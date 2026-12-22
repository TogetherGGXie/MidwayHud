"""入口：python -m midway_hud [--no-screen] [--demo] [校准命令]

默认（Windows）：屏幕采集 + 悬浮窗 + 本地仪表盘。
校准命令：--capture-sample / --recognize-image / --extract-template。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import webbrowser
from pathlib import Path

from . import __version__
from .config import Config, config_dir
from .data_pack import DataPack, load_feed, load_file, load_seed, DataPackError
from .engine import recommend_all
from .models import Ability
from .server import App, serve
from .vision import (CaptureUnavailable, Recognizer, ScreenCollector,
                     TemplateLibrary, build_layout, capture_available,
                     capture_frame, load_image)

DEMO_STATE = {
    "hero_id": "npc_dota_hero_sniper", "gold": 5300, "scene": "souvenir",
    "items_internal": ["item_greater_crit"],
    "recognition": {"scene": "souvenir", "scene_confidence": 0.9,
                    "confidences": {}, "unknowns": [], "frames": 0},
}
DEMO_MANUAL = {
    "hero_level": 12, "difficulty": 5, "chapter": 2, "lives": 1,
    "owned_souvenirs": ["训练瞄准镜"],
    "souvenir_candidates": ["弹鼓", "店主的青睐", "救命锁链"],
}
DEMO_ABILITIES = [Ability("sniper_shrapnel", 4), Ability("sniper_take_aim", 3),
                  Ability("sniper_headshot", 2),
                  Ability("sniper_assassinate", 2, ultimate=True)]


def build_pack(cfg: Config, data_file: str = "") -> DataPack:
    if data_file:
        return DataPack(load_file(data_file))
    if cfg.data_feed_url:
        try:
            return DataPack(load_feed(cfg.data_feed_url))
        except Exception as exc:
            print(f"[MidwayHud] 授权馈送拉取失败，改用内置数据包: {exc}")
    return DataPack(load_seed())


def existing_instance(port: int) -> bool:
    """端口上是否已有 MidwayHud 在跑（探 /health，v0.2.8 单实例）。"""
    import urllib.request
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/health", timeout=1.0) as resp:
            return resp.status == 200 and b'"ok"' in resp.read()
    except Exception:
        return False


def build_recognizer(cfg: Config, templates_dir: str = "") -> Recognizer:
    root = Path(templates_dir) if templates_dir else cfg.resolve_templates_dir()
    library = TemplateLibrary(root, threshold=cfg.match_threshold)
    return Recognizer(library, build_layout(cfg.roi_overrides))


def _parse_roi(text: str, frame) -> tuple[int, int, int, int]:
    """--roi x,y,w,h：四值都 <=1 按相对坐标，否则按像素。"""
    parts = [float(v) for v in text.split(",")]
    if len(parts) != 4:
        raise ValueError("--roi 需要 x,y,w,h 四个值")
    if all(v <= 1 for v in parts):
        x, y, w, h = parts
        return (int(x * frame.width), int(y * frame.height),
                max(1, int(w * frame.width)), max(1, int(h * frame.height)))
    x, y, w, h = (int(v) for v in parts)
    return x, y, w, h


def main(argv: list[str] | None = None) -> int:
    # 非中文代码页（如 cp1252）的 Windows 控制台打印中文会直接崩，
    # 统一切 UTF-8 并容错，日志乱码也好过启动失败。
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    parser = argparse.ArgumentParser(prog="midway-hud",
                                     description="Dota 2 迷乱奇境实时攻略 HUD（纯屏幕识别）")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--port", type=int, default=0, help="本地端口（默认读配置）")
    parser.add_argument("--no-overlay", action="store_true", help="只开网页仪表盘")
    parser.add_argument("--no-screen", action="store_true",
                        help="不启动屏幕采集，只开仪表盘（手动修正）")
    parser.add_argument("--open", action="store_true", help="启动后打开仪表盘")
    parser.add_argument("--check", action="store_true", help="自检后退出")
    parser.add_argument("--demo", action="store_true",
                        help="用模拟局势打印一次推荐后退出（无需游戏）")
    parser.add_argument("--data", default="", help="自定义数据包 JSON 路径")
    parser.add_argument("--templates", default="",
                        help="模板目录（默认 ./templates 或配置目录/templates）")
    parser.add_argument("--capture-sample", nargs="?", const="samples/sample.bmp",
                        default="", metavar="PATH",
                        help="抓一帧当前画面存为 BMP 后退出（校准用，Windows）")
    parser.add_argument("--recognize-image", default="", metavar="FILE",
                        help="对图片文件跑一次识别并输出 JSON 后退出")
    parser.add_argument("--extract-template", default="", metavar="IMAGE",
                        help="从图片按 --roi 裁剪存为模板（配合 --roi 与 --out）")
    parser.add_argument("--roi", default="", help="x,y,w,h（相对坐标或像素）")
    parser.add_argument("--out", default="", help="模板输出路径，如 templates/items/item_x.bmp")
    args = parser.parse_args(argv)

    cfg = Config.load()
    port = args.port or cfg.port
    try:
        pack = build_pack(cfg, args.data)
        recognizer = build_recognizer(cfg, args.templates)
    except (DataPackError, OSError, ValueError) as exc:
        print(f"[MidwayHud] 初始化失败: {exc}", file=sys.stderr)
        return 2
    library = recognizer.library
    templates_root = (Path(args.templates) if args.templates
                      else cfg.resolve_templates_dir())

    if args.capture_sample:
        try:
            frame = capture_frame()
        except CaptureUnavailable as exc:
            print(f"[MidwayHud] {exc}", file=sys.stderr)
            return 1
        path = frame.save_bmp(args.capture_sample)
        print(f"已保存校准截图 {path}（{frame.width}x{frame.height}）")
        print("下一步: 对照图片调整 config.json 的 roi_overrides，"
              "或用 --extract-template 裁图标建模板库")
        return 0

    if args.recognize_image:
        try:
            frame = load_image(args.recognize_image)
        except (OSError, ValueError) as exc:
            print(f"[MidwayHud] 图片加载失败: {exc}", file=sys.stderr)
            return 2
        obs = recognizer.recognize(frame)
        print(json.dumps(obs.to_dict(), ensure_ascii=False, indent=2))
        return 0

    if args.extract_template:
        if not args.roi or not args.out:
            print("[MidwayHud] --extract-template 需要同时给 --roi 与 --out",
                  file=sys.stderr)
            return 2
        try:
            frame = load_image(args.extract_template)
            x, y, w, h = _parse_roi(args.roi, frame)
        except (OSError, ValueError) as exc:
            print(f"[MidwayHud] 模板裁剪失败: {exc}", file=sys.stderr)
            return 2
        out = Path(args.out)
        crop = frame.crop(x, y, w, h)
        if out.suffix.lower() == ".png":
            crop.save_png(out)
        else:
            crop.save_bmp(out)
        print(f"已保存模板 {out}（{crop.width}x{crop.height}，源 ROI {x},{y},{w},{h}）")
        return 0

    if args.check:
        available, note = capture_available()
        print(f"版本 {__version__} · 数据包 {pack.patch}（{pack.generated_at}）· "
              f"{len(pack.heroes)} 英雄 / {len(pack.souvenirs)} 纪念品")
        print(f"配置目录: {config_dir()} · 端口: {port}")
        print(f"模板目录: {templates_root} · 模板计数: {library.counts()}")
        for err in library.load_errors[:5]:
            print(f"模板加载警告: {err}")
        print(f"屏幕捕获: {'可用' if available else '不可用'}（{note}）")
        print("提醒: 游戏用无边框窗口；ROI 为待实机校准初始值，"
              "模板库需用校准工具或图标包填充")
        return 0

    app = App(pack, cfg.shuffle_exe, samples_dir=cfg.resolve_samples_dir(),
              # demo 不落盘，避免模拟数据覆盖真实局内登记
              persist_path=None if args.demo
              else config_dir() / "run_state.json")

    if args.demo:
        app.store.update_screen(DEMO_STATE)
        app.store.update_manual(DEMO_MANUAL)
        state = app.store.get()
        state.abilities = DEMO_ABILITIES
        print(json.dumps(recommend_all(state, pack),
                         ensure_ascii=False, indent=2))
        return 0

    # 单实例（v0.2.8）：先绑端口再启动采集，双击两次 exe 时
    # 第二个不崩、不重复采集，提示并打开已有仪表盘。
    url = f"http://127.0.0.1:{port}/"
    try:
        server = serve(app, port)
    except OSError:
        if existing_instance(port):
            print(f"[MidwayHud] 已在运行，打开已有仪表盘 {url}")
            webbrowser.open(url)
            return 0
        print(f"[MidwayHud] 端口 {port} 被其他程序占用，"
              "改 config.json 的 port 或关掉占用程序后重试",
              file=sys.stderr)
        return 1

    collector = None
    if not args.no_screen:
        if os.name == "nt":
            collector = ScreenCollector(app.store, pack, recognizer,
                                        vote_frames=cfg.vote_frames)
            app.collector = collector
            collector.start()
            print(f"[MidwayHud] 屏幕采集已启动 · 模板 {library.counts()}")
            if not any(library.counts().values()):
                print("[MidwayHud] 警告: 模板库为空，识别将全部为未知；"
                      "先按 README 校准流程建模板库")
        else:
            print("[MidwayHud] 非 Windows 环境，屏幕采集不可用；"
                  "仅运行仪表盘（手动修正）")

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f"[MidwayHud] 仪表盘 {url} · Ctrl+C 退出")
    if args.open:
        webbrowser.open(url)

    try:
        if args.no_overlay:
            thread.join()
        else:
            try:
                from .overlay import Overlay
                def _save_pos(x, y):
                    cfg.overlay_x, cfg.overlay_y = int(x), int(y)
                    cfg.save()
                Overlay(app, cfg.overlay_opacity,
                        cfg.overlay_x, cfg.overlay_y,
                        on_move=_save_pos).run()
            except Exception as exc:  # 无显示环境等：降级为仅仪表盘
                print(f"[MidwayHud] 悬浮窗不可用（{exc}），仅运行仪表盘 {url}")
                thread.join()
    except KeyboardInterrupt:
        pass
    finally:
        if collector:
            collector.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
