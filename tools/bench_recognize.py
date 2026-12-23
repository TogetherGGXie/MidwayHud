"""识别性能基准：模拟提取后模板池规模的 4K 帧耗时。

用法：python tools/bench_recognize.py
池规模按 2026-12-23 审计量级：items 415 / augments 854 /
souvenirs 120 / heroes 124 / digits 10。帧为合成最坏情况：
各槽位均为非纯色噪声（空槽有 blank 快捷路径，真实画面
槽位多为图标/游戏世界，接近非纯色）。结果见 docs/PERFORMANCE.md。
"""
import os
import random
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from midway_hud.vision import Frame, Recognizer, TemplateLibrary, build_layout
from midway_hud.vision.layout import (AUGMENT_SLOTS, SHOP_SLOTS,
                                      SOUVENIR_SLOTS)

W, H = 3840, 2160


def pattern_frame(rng: random.Random, size: int = 48) -> Frame:
    cells, cell = 6, size // 6
    frame = Frame.blank(size, size, (30, 30, 30))
    for cy in range(cells):
        for cx in range(cells):
            v = rng.randint(40, 255)
            frame = frame.fill_rect(cx * cell, cy * cell, cell, cell,
                                    (v, (v * 7) % 256, (v * 13) % 256))
    return frame


def noise_patch(frame: Frame, layout: dict, slot: str) -> Frame:
    x, y, w, h = layout[slot].to_pixels(frame)
    return frame.paste(Frame(w, h, os.urandom(w * h * 3)), x, y)


def main() -> int:
    rng = random.Random(42)
    lib = TemplateLibrary()
    hero_icon = pattern_frame(rng)
    lib.add("heroes", "hero_0", hero_icon)
    for category, count in (("items", 415), ("augments", 854),
                            ("souvenirs", 120), ("heroes", 123),
                            ("digits", 10)):
        for i in range(count):
            lib.add(category, f"{category}_{i}", pattern_frame(rng))
    print("模板池:", lib.counts())
    layout = build_layout()
    recognizer = Recognizer(lib, layout)

    noise = Frame(W, H, os.urandom(W * H * 3))
    x, y, w, h = layout["hero_portrait"].to_pixels(noise)
    combat = noise.paste(hero_icon.resize(w, h), x, y)

    shop = combat
    x, y, w, h = layout["shop_panel"].to_pixels(shop)
    shop = shop.fill_rect(x, y, w, h, (30, 22, 38))
    for slot in SHOP_SLOTS:
        shop = noise_patch(shop, layout, slot)

    choice = combat
    x, y, w, h = layout["souvenir_panel"].to_pixels(choice)
    choice = choice.fill_rect(x, y, w, h, (20, 45, 38))
    for slot in SOUVENIR_SLOTS + AUGMENT_SLOTS:
        choice = noise_patch(choice, layout, slot)

    for label, frame in (("unknown 噪声帧", noise),
                         ("combat 战斗帧", combat),
                         ("shop 商店帧", shop),
                         ("choice 绿卡选择帧", choice)):
        recognizer.recognize(frame)  # 预热
        times = []
        obs = None
        for _ in range(5):
            started = time.perf_counter()
            obs = recognizer.recognize(frame)
            times.append((time.perf_counter() - started) * 1000)
        matched = {k: obs.confidences.get(k) for k in
                   ("matched_shop", "matched_souvenir", "matched_augment")}
        print(f"{label}: 中位 {statistics.median(times):.0f} ms/帧 "
              f"scene={obs.scene} matched={matched}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
