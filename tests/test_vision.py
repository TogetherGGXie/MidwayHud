import hashlib
import io
import json
import os
import random
import struct
import sys
import tempfile
import unittest
import zlib
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from midway_hud.app import main as app_main
from midway_hud.data_pack import DataPack, load_seed
from midway_hud.models import StateStore
from midway_hud.vision import (CaptureUnavailable, Frame, ImageError,
                               ObservationFilter, Recognizer, ScreenCollector,
                               TemplateLibrary, build_layout, capture_frame,
                               decode_image, load_image)
from midway_hud.vision.recognize import GOLD_CELLS

W, H = 1280, 720


def pattern(name: str, size: int = 48) -> Frame:
    """确定性伪随机块图案，模拟图标（不同名字图案差异大）。"""
    seed = int(hashlib.md5(name.encode()).hexdigest()[:8], 16)
    rng = random.Random(seed)
    cells = 6
    cell = size // cells
    frame = Frame.blank(size, size, (30, 30, 30))
    for cy in range(cells):
        for cx in range(cells):
            v = rng.randint(40, 255)
            frame = frame.fill_rect(cx * cell, cy * cell, cell, cell,
                                    (v, (v * 7) % 256, (v * 13) % 256))
    return frame


def make_library() -> TemplateLibrary:
    lib = TemplateLibrary()
    for name in ("item_greater_crit", "item_assault", "item_black_king_bar",
                 "item_butterfly"):
        lib.add("items", name, pattern(name))
    for name in ("弹鼓", "救命锁链", "店主的青睐"):
        lib.add("souvenirs", name, pattern("souv-" + name))
    lib.add("heroes", "npc_dota_hero_sniper", pattern("hero-sniper"))
    for d in "0123456789":
        lib.add("digits", d, pattern("digit-" + d))
    lib.add("anchors", "augment", pattern("anchor-augment"))
    return lib


def paste_roi(frame: Frame, layout: dict, slot: str, icon: Frame) -> Frame:
    x, y, w, h = layout[slot].to_pixels(frame)
    return frame.paste(icon.resize(w, h), x, y)


def base_frame(layout: dict) -> Frame:
    """带英雄头像、装备栏、金币 5300 的底部 HUD 合成帧。"""
    frame = Frame.blank(W, H, (18, 16, 14))
    frame = paste_roi(frame, layout, "hero_portrait", pattern("hero-sniper"))
    frame = paste_roi(frame, layout, "inventory_0",
                      pattern("item_greater_crit"))
    frame = paste_roi(frame, layout, "inventory_1", pattern("item_assault"))
    x, y, w, h = layout["gold"].to_pixels(frame)
    cell_w = w // GOLD_CELLS
    for i, d in enumerate("5300"):
        cell_index = GOLD_CELLS - 4 + i
        frame = frame.paste(pattern("digit-" + d).resize(cell_w, h),
                            x + cell_index * cell_w, y)
    return frame


class TestImageCodecs(unittest.TestCase):
    def test_bmp_png_ppm_roundtrip(self):
        frame = pattern("codec", 40)
        with tempfile.TemporaryDirectory() as tmp:
            bmp = frame.save_bmp(Path(tmp) / "a.bmp")
            png = frame.save_png(Path(tmp) / "a.png")
            self.assertEqual(load_image(bmp).pixels, frame.pixels)
            self.assertEqual(load_image(png).pixels, frame.pixels)
            ppm = Path(tmp) / "a.ppm"
            ppm.write_bytes(b"P6\n40 40\n255\n" + frame.pixels)
            self.assertEqual(load_image(ppm).pixels, frame.pixels)

    def test_png_rgba_with_filters(self):
        # 手工构造 RGBA PNG：行0 用 Sub 过滤，行1 用 Up 过滤
        w, h = 4, 2
        rows = [bytes(range(w * 4)), bytes(range(100, 100 + w * 4))]
        raw = bytearray()
        sub = bytearray(rows[0])
        for i in range(len(sub) - 1, 3, -1):
            sub[i] = (sub[i] - sub[i - 4]) & 0xFF
        raw += b"\x01" + sub
        up = bytes((rows[1][i] - rows[0][i]) & 0xFF for i in range(w * 4))
        raw += b"\x02" + up

        def chunk(tag, data):
            return (struct.pack(">I", len(data)) + tag + data
                    + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

        png = (b"\x89PNG\r\n\x1a\n"
               + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(bytes(raw)))
               + chunk(b"IEND", b""))
        frame = decode_image(png)
        self.assertEqual(frame.get(0, 0), (0, 1, 2))
        self.assertEqual(frame.get(3, 1), (112, 113, 114))

    def test_bad_image_raises(self):
        with self.assertRaises(ImageError):
            decode_image(b"not an image")


class TestRecognition(unittest.TestCase):
    def setUp(self):
        self.layout = build_layout()
        self.recognizer = Recognizer(make_library(), self.layout)

    def test_combat_hero_inventory_gold(self):
        obs = self.recognizer.recognize(base_frame(self.layout))
        self.assertEqual(obs.scene, "combat")
        self.assertEqual(obs.hero, "npc_dota_hero_sniper")
        self.assertEqual(obs.inventory[0], "item_greater_crit")
        self.assertEqual(obs.inventory[1], "item_assault")
        self.assertIsNone(obs.inventory[2])  # 空槽
        self.assertEqual(obs.gold, 5300)

    def test_shop_scene_and_items(self):
        frame = base_frame(self.layout)
        for slot, name in (("shop_0", "item_black_king_bar"),
                           ("shop_1", "item_butterfly"),
                           ("shop_2", "item_assault")):
            frame = paste_roi(frame, self.layout, slot, pattern(name))
        obs = self.recognizer.recognize(frame)
        self.assertEqual(obs.scene, "shop")
        self.assertIn("item_black_king_bar", obs.shop_items)
        self.assertIn("item_butterfly", obs.shop_items)
        self.assertEqual(obs.souvenir_candidates, [])

    def test_souvenir_scene_and_unknown_not_guessed(self):
        frame = base_frame(self.layout)
        frame = paste_roi(frame, self.layout, "souvenir_0",
                          pattern("souv-弹鼓"))
        frame = paste_roi(frame, self.layout, "souvenir_1",
                          pattern("souv-救命锁链"))
        frame = paste_roi(frame, self.layout, "souvenir_2",
                          pattern("souv-不存在的纪念品"))
        obs = self.recognizer.recognize(frame)
        self.assertEqual(obs.scene, "souvenir")
        self.assertEqual(obs.souvenir_candidates[0], "弹鼓")
        self.assertEqual(obs.souvenir_candidates[1], "救命锁链")
        self.assertIsNone(obs.souvenir_candidates[2])  # 未知不猜
        self.assertIn("souvenir:souvenir_2", obs.unknowns)

    def test_augment_anchor_scene_mutually_exclusive(self):
        frame = base_frame(self.layout)
        frame = paste_roi(frame, self.layout, "augment_anchor",
                          pattern("anchor-augment"))
        obs = self.recognizer.recognize(frame)
        self.assertEqual(obs.scene, "augment")

    def test_empty_library_all_unknown(self):
        obs = Recognizer(TemplateLibrary(), self.layout).recognize(
            base_frame(self.layout))
        self.assertEqual(obs.scene, "unknown")
        self.assertIsNone(obs.hero)
        self.assertIsNone(obs.gold)  # 无数字模板明确未知
        self.assertTrue(any("templates:" in u for u in obs.unknowns))

    def test_layout_override(self):
        layout = build_layout({"gold": [0.1, 0.1, 0.2, 0.05]})
        self.assertEqual(layout["gold"].x, 0.1)
        with self.assertRaises(ValueError):
            build_layout({"gold": [2, 0, 0.1, 0.1]})


class TestTemporalAndCollector(unittest.TestCase):
    def setUp(self):
        self.layout = build_layout()
        self.recognizer = Recognizer(make_library(), self.layout)
        frame = base_frame(self.layout)
        for i, name in enumerate(("弹鼓", "救命锁链", "店主的青睐")):
            frame = paste_roi(frame, self.layout, f"souvenir_{i}",
                              pattern("souv-" + name))
        self.frame = frame

    def test_voting_requires_consecutive_frames(self):
        filt = ObservationFilter(required=3)
        obs = self.recognizer.recognize(self.frame)
        self.assertEqual(filt.apply(obs), {})
        # 场景 2 帧投票先提交（v0.2.9 防闪烁），其余字段仍 3 帧
        self.assertEqual(filt.apply(obs), {"scene": "souvenir"})
        patch = filt.apply(obs)
        self.assertEqual(patch["hero"], "npc_dota_hero_sniper")
        self.assertEqual(patch["gold"], 5300)
        # 单帧异值不覆盖已提交
        other = self.recognizer.recognize(base_frame(self.layout))
        self.assertNotIn("scene", filt.apply(other))

    def test_collector_writes_state_after_votes(self):
        store = StateStore()
        collector = ScreenCollector(store, DataPack(load_seed()),
                                    self.recognizer,
                                    capture_fn=lambda: self.frame,
                                    vote_frames=3)
        collector.step()
        collector.step()
        self.assertEqual(store.get().souvenir_candidates, [])
        collector.step()
        state = store.get()
        self.assertEqual(state.scene, "souvenir")
        self.assertEqual(state.source, "screen")
        self.assertEqual(state.hero_id, "npc_dota_hero_sniper")
        self.assertEqual(state.gold, 5300)
        self.assertEqual(state.souvenir_candidates,
                         ["弹鼓", "救命锁链", "店主的青睐"])
        self.assertIn("item_greater_crit", state.items_internal)
        self.assertEqual(collector.interval, collector.fast_interval)
        self.assertTrue(state.recognition["confidences"])


class TestCalibrationCli(unittest.TestCase):
    def test_extract_and_recognize_image(self):
        layout = build_layout()
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            frame = base_frame(layout)
            sample = frame.save_bmp(tmp / "sample.bmp")
            # 裁英雄头像为模板，再用它识别原图
            roi = layout["hero_portrait"]
            out = tmp / "templates" / "heroes" / "npc_dota_hero_sniper.bmp"
            with redirect_stdout(io.StringIO()):
                code = app_main(["--extract-template", str(sample),
                                 "--roi", f"{roi.x},{roi.y},{roi.w},{roi.h}",
                                 "--out", str(out)])
            self.assertEqual(code, 0)
            self.assertTrue(out.exists())
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = app_main(["--recognize-image", str(sample),
                                 "--templates", str(tmp / "templates")])
            self.assertEqual(code, 0)
            obs = json.loads(buf.getvalue())
            self.assertEqual(obs["hero"], "npc_dota_hero_sniper")

    @unittest.skipIf(os.name == "nt", "Windows 上捕获可用")
    def test_capture_unavailable_off_windows(self):
        with self.assertRaises(CaptureUnavailable):
            capture_frame()


if __name__ == "__main__":
    unittest.main()


class TestCalibratedLayoutV023(unittest.TestCase):
    """v0.2.3 实机校准：槽位结构 + 颜色特征场景判定。"""

    def setUp(self):
        self.layout = build_layout()
        self.recognizer = Recognizer(make_library(), self.layout)

    def test_slot_counts_and_positions(self):
        from midway_hud.vision.layout import SHOP_SLOTS
        self.assertEqual(len(SHOP_SLOTS), 15)  # 3 目标 + 3列x4行组件
        hero = self.layout["hero_portrait"]
        self.assertLess(hero.y, 0.05)  # 顶部队伍栏，非底部 HUD
        self.assertAlmostEqual(self.layout["shop_0"].x, 0.364, places=3)
        self.assertAlmostEqual(self.layout["souvenir_0"].x, 0.599, places=3)
        self.assertAlmostEqual(self.layout["augment_0"].x, 0.746, places=3)

    def _choice_frame(self, orange_icon: bool) -> Frame:
        frame = base_frame(self.layout)
        # 绿卡面板区（实测卡面色约 RGB 20,45,38）
        x, y, w, h = self.layout["souvenir_panel"].to_pixels(frame)
        frame = frame.fill_rect(x, y, w, h, (20, 45, 38))
        if orange_icon:
            x, y, w, h = self.layout["augment_0"].to_pixels(frame)
            frame = frame.fill_rect(x, y, w, h, (200, 120, 40))
        return frame

    def test_green_panel_without_orange_is_souvenir(self):
        obs = self.recognizer.recognize(self._choice_frame(False))
        self.assertEqual(obs.scene, "souvenir")

    def test_green_panel_with_orange_gear_is_augment(self):
        obs = self.recognizer.recognize(self._choice_frame(True))
        self.assertEqual(obs.scene, "augment")

    def test_darkpurple_panel_is_shop(self):
        frame = base_frame(self.layout)
        x, y, w, h = self.layout["shop_panel"].to_pixels(frame)
        frame = frame.fill_rect(x, y, w, h, (30, 22, 38))
        obs = self.recognizer.recognize(frame)
        self.assertEqual(obs.scene, "shop")
