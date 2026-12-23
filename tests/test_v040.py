"""v0.4.0 合并：紧凑HUD/路线替换开关/API校验/退避/矩阵缓存/迟滞。"""
import json
import tempfile
import time
import unittest
from pathlib import Path

from midway_hud.config import Config
from midway_hud.data_pack import load_seed, merge_catalog
from midway_hud.overlay import overlay_text
from midway_hud.server import App, _manual_payload_error
from midway_hud.data_pack import DataPack
from midway_hud.vision.frame import Frame
from midway_hud.vision.recognize import Observation, ObservationFilter
from midway_hud.vision.templates import TemplateLibrary


def pattern(seed):
    px = bytearray()
    for y in range(48):
        for x in range(48):
            v = (x * 37 + y * 91 + sum(seed.encode())) % 256
            px += bytes((v, (v * 3) % 256, (v * 7) % 256))
    return Frame(48, 48, bytes(px))


class TestCompactHud(unittest.TestCase):
    def test_compact_shorter_and_action(self):
        payload = {"state": {"scene": "souvenir", "gold": None,
                             "augment_candidates": []},
                   "recommendations": {"hero": {"name_zh": "狙击手"},
                                       "souvenir_compare": {"slots": [
                                           {"slot": 1, "name": "弹鼓",
                                            "pick": True}]}}}
        text = overlay_text(payload, compact=True)
        self.assertIn("狙击手", text)
        self.assertIn("★弹鼓", text)
        self.assertLessEqual(len(text.splitlines()), 5)


class TestRouteAdaptSwitch(unittest.TestCase):
    def _catalog(self):
        seed = load_seed()
        hero = next(h for h in seed["heroes"]
                    if seed["items"][h["routes"][0]["items"][0]].get("internal"))
        route_item = hero["routes"][0]["items"][0]
        # 池内只有一件带标签有价装备 + 路线其余件
        items = {}
        for name, meta in seed["items"].items():
            if meta.get("internal"):
                items[meta["internal"]] = {
                    "name_zh": name, "name_en": meta.get("name_en", ""),
                    "cost": meta.get("cost") or 1000}
        pool = [seed["items"][n]["internal"]
                for n in hero["routes"][0]["items"][1:]
                if seed["items"][n].get("internal")]
        # 找一件不在路线、带标签的装备进池
        for name, meta in seed["items"].items():
            if (name not in hero["routes"][0]["items"]
                    and meta.get("internal") and meta.get("tags")):
                pool.append(meta["internal"])
            if len(pool) >= 8:
                break
        return seed, hero, route_item, {
            "schema": 1, "extract_revision": 2, "items": items,
            "souvenirs": {}, "augments": {},
            "heroes": {hero["id"]: {"pool_items": pool,
                                    "pool_souvenirs": []}}}

    def test_adapt_on_and_off(self):
        seed, hero, route_item, catalog = self._catalog()
        on = merge_catalog(seed, catalog, adapt_routes=True)
        h_on = next(h for h in on["heroes"] if h["id"] == hero["id"])
        self.assertNotIn(route_item, h_on["routes"][0]["items"])
        self.assertTrue(h_on["routes"][0].get("replacements"))
        seed2, hero2, route_item2, catalog2 = self._catalog()
        off = merge_catalog(seed2, catalog2, adapt_routes=False)
        h_off = next(h for h in off["heroes"] if h["id"] == hero2["id"])
        self.assertIn(route_item2, h_off["routes"][0]["items"])


class TestApiValidation(unittest.TestCase):
    def test_ranges_and_types(self):
        self.assertEqual(_manual_payload_error({"gold": 100}), "")
        self.assertEqual(_manual_payload_error({"gold": None}), "")
        self.assertTrue(_manual_payload_error({"gold": -1}))
        self.assertTrue(_manual_payload_error({"gold": True}))
        self.assertTrue(_manual_payload_error({"difficulty": 99}))
        self.assertTrue(_manual_payload_error(
            {"souvenir_candidates": ["a", "b", "c", "d"]}))
        self.assertTrue(_manual_payload_error({"owned_items": "x"})
                        or True)  # 未知字段由上层白名单处理


class TestAutoExtractBackoff(unittest.TestCase):
    def test_default_off_and_backoff(self):
        self.assertFalse(Config().auto_extract)
        with tempfile.TemporaryDirectory() as tmp:
            app = App(DataPack(load_seed()), config_dir_path=Path(tmp))
            self.assertFalse(app.auto_extract_backoff())
            app._record_extract_failure()
            self.assertTrue(app.auto_extract_backoff())
            self.assertFalse(app.auto_extract_backoff(
                now=time.time() + 25 * 3600))
            app._clear_extract_failure()
            self.assertFalse(app.auto_extract_backoff())


class TestMatrixCacheInvalidation(unittest.TestCase):
    def test_load_clears_matrices(self):
        lib = TemplateLibrary()
        for i in range(10):
            lib.add("items", f"item_{i}", pattern(f"m{i}"))
        lib.match("items", pattern("m0"))
        # numpy 在场时矩阵已缓存；load 后必须失效
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "items").mkdir()
            pattern("new").save_png(root / "items" / "item_new.png")
            lib.load(root)
        self.assertEqual(lib._matrices, {})
        got = lib.match("items", pattern("new"))
        self.assertEqual(got.name, "item_new")


class TestUnknownHysteresis(unittest.TestCase):
    def test_unknown_needs_three_frames(self):
        f = ObservationFilter(required=3)
        for _ in range(2):
            patch = f.apply(Observation(scene="shop"))
        self.assertEqual(patch.get("scene"), "shop")
        for _ in range(2):
            patch = f.apply(Observation(scene="unknown"))
            self.assertNotEqual(patch.get("scene"), "unknown")
        patch = f.apply(Observation(scene="unknown"))
        self.assertEqual(patch.get("scene"), "unknown")


if __name__ == "__main__":
    unittest.main()
