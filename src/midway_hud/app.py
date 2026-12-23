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
from .data_pack import (DataPack, load_feed, load_file, load_seed,
                        merge_catalog, DataPackError)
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
    seed = load_seed()
    # 本地提取目录（v0.3.0）：有 catalog 就合并补全，没有用 seed
    from .extract import load_catalog
    catalog = load_catalog(config_dir() / "catalog.json")
    if catalog is not None:
        try:
            return DataPack(merge_catalog(seed, catalog,
                                         adapt_routes=cfg.adapt_routes))
        except Exception as exc:
            print(f"[MidwayHud] 本地提取目录合并失败，改用内置数据包: {exc}")
    return DataPack(seed)


def existing_instance(port: int) -> bool:
    """端口上是否已有 MidwayHud 在跑（探 /health，v0.2.8 单实例）。"""
    import urllib.request
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/health", timeout=1.0) as resp:
            return resp.status == 200 and b'"ok"' in resp.read()
    except Exception:
        return False


def build_recognizer(cfg: Config, templates_dir: str = "",
                     pack: DataPack | None = None) -> Recognizer:
    root = Path(templates_dir) if templates_dir else cfg.resolve_templates_dir()
    library = TemplateLibrary(
        threshold=cfg.match_threshold,
        item_names=pack.item_by_internal if pack else None)
    extracted = config_dir() / "templates_extract"
    if extracted.is_dir() and extracted.resolve() != root.resolve():
        library.load(extracted)
    library.load(root)  # 实机校准图优先于离线素材
    return Recognizer(library, build_layout(cfg.roi_overrides), pack)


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
    parser.add_argument("--extract", action="store_true",
                        help="从本机 Dota 2 安装提取全量目录+图标模板后退出")
    parser.add_argument("--dota-path", default="",
                        help="Dota 2 目录（默认自动找 Steam 库）")
    parser.add_argument("--no-auto-extract", action="store_true",
                        help="首次启动时不自动扫描本机 Dota 2 文件")
    args = parser.parse_args(argv)

    cfg = Config.load()
    port = args.port or cfg.port
    try:
        pack = build_pack(cfg, args.data)
        recognizer = build_recognizer(cfg, args.templates, pack)
    except (DataPackError, OSError, ValueError) as exc:
        print(f"[MidwayHud] 初始化失败: {exc}", file=sys.stderr)
        return 2
    library = recognizer.library
    templates_root = (Path(args.templates) if args.templates
                      else cfg.resolve_templates_dir())

    if args.extract:
        from .extract import ExtractError
        extract_app = App(pack, cfg.shuffle_exe,
                          config_dir_path=config_dir(),
                          dota_path=args.dota_path or cfg.dota_path,
                          adapt_routes=cfg.adapt_routes)
        try:
            stats = extract_app.run_extract_now()
        except ExtractError as exc:
            print(f"[MidwayHud] 提取失败: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(
            {k: stats.get(k) for k in (
                "indexed_files", "items", "souvenirs", "augments",
                "heroes", "items_with_cost", "named_zh", "icons_ok",
                "icons_failed", "icon_formats", "icon_fail_reasons",
                "pool_status", "pool_heroes", "pool_entries",
                "tokens_en", "tokens_zh", "files_failed",
                "source_errors")},
            ensure_ascii=False, indent=2))
        print(f"目录与模板已写入 {config_dir()}（catalog.json + "
              "templates_extract/），重启或仪表盘提取后自动热加载")
        return 0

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
        from .extract import catalog_status
        catalog = catalog_status(config_dir())
        if catalog["has_catalog"]:
            print(f"本地提取目录: 装备 {catalog['items']} / 纪念品 "
                  f"{catalog['souvenirs']} / 强化 {catalog['augments']} / "
                  f"英雄池 {catalog['heroes']} / 图标模板 "
                  f"{catalog['icons_total_ok']}（提取于 "
                  f"{catalog['extracted_at']}，游戏文件 {catalog['pak_mtime']}）")
        else:
            print("本地提取目录: 无（仪表盘点「提取游戏数据」或运行 "
                  "--extract，从本机 Dota 2 文件补全全量目录与图标模板）")
        print(f"屏幕捕获: {'可用' if available else '不可用'}（{note}）")
        from .vision.templates import np
        print("图标匹配:", "NumPy 加速" if np is not None else "标准库")
        if library.counts().get("digits", 0) < 10:
            print("数字模板不完整，金币请在面板补录")
        print("请使用无边框窗口。切回游戏自动恢复识别，偏差可在面板保存校准样本")
        return 0

    app = App(pack, cfg.shuffle_exe, samples_dir=cfg.resolve_samples_dir(),
              # demo 不落盘，避免模拟数据覆盖真实局内登记
              persist_path=None if args.demo
              else config_dir() / "run_state.json",
              config_dir_path=config_dir(),
              dota_path=args.dota_path or cfg.dota_path,
              adapt_routes=cfg.adapt_routes)

    if args.data or cfg.data_feed_url:
        app.base_pack = pack.data

    def _reload_extracted_templates(templates_dir: Path) -> None:
        if templates_dir.is_dir():
            # 在后台构建完整模板库，采集线程始终读取同一版本的一帧。
            updated = build_recognizer(cfg, args.templates, app.pack)
            if app.collector:
                app.collector.recognizer = updated
                app.collector.reset_filter()
            print(f"[MidwayHud] 提取模板已热加载: {updated.library.counts()}")
    app.on_extracted = _reload_extracted_templates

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
                print("[MidwayHud] 模板尚未就绪，可先在仪表盘选择英雄")
        else:
            print("[MidwayHud] 非 Windows 环境，屏幕采集不可用；"
                  "仅运行仪表盘（手动修正）")

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f"[MidwayHud] 仪表盘 {url} · Ctrl+C 退出")
    catalog = app.extract_state["catalog"]
    if (collector and cfg.auto_extract and not args.no_auto_extract
            and not app.auto_extract_backoff()
            and not (args.data or cfg.data_feed_url or args.templates or cfg.templates_dir)
            and (catalog.get("extract_revision", 0) < 2 or not any(library.counts().values()))):
        print("[MidwayHud] 首次生成本机数据和图标模板，进度见仪表盘")
        app.start_extract()
    if args.open or (getattr(sys, "frozen", False) and len(sys.argv) == 1):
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
                        on_move=_save_pos, compact=cfg.compact_hud, url=url).run()
            except Exception as exc:  # 无显示环境等：降级为仅仪表盘
                print(f"[MidwayHud] 悬浮窗不可用（{exc}），仅运行仪表盘 {url}")
                thread.join()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        if collector:
            collector.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
