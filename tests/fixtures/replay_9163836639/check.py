"""Local replay fixtures. Run FixtureChecks separately from VisionChecks."""
import hashlib
import json
import os
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
CASES = DATA["cases"]


class FixtureChecks(unittest.TestCase):
    def test_files(self):
        self.assertEqual([c["id"] for c in CASES], list(range(1, 19)))
        self.assertEqual(len({c["sha256"] for c in CASES}), 18)
        for case in CASES:
            with self.subTest(file=case["file"]):
                data = (ROOT / case["file"]).read_bytes()
                self.assertEqual(hashlib.sha256(data).hexdigest(), case["sha256"])
                self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
                self.assertEqual(struct.unpack_from(">II", data, 16),
                                 (DATA["width"], DATA["height"]))

    def test_labels(self):
        self.assertEqual(sum(c["panel"] == "shop" for c in CASES), 10)
        for case in CASES:
            with self.subTest(file=case["file"]):
                slots = case["hud"]["inventory"]
                self.assertEqual(len(slots), 9)
                if case["panel"] != "shop":
                    self.assertIn(len(case["choices"]), (2, 3))
                    continue
                self.assertEqual(len(case["shop"]), 3)
                for offer in case["shop"]:
                    with self.subTest(item=offer["name"]):
                        self.assertTrue(set(offer["owned"]).issubset(slots))
                        self.assertTrue(set(offer["missing"]).isdisjoint(slots))
                        self.assertEqual(sum(offer["missing"].values()) + offer["recipe"],
                                         offer["remaining"])


class VisionChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT.parents[2] / "src"))
        from midway_hud.vision import TemplateLibrary

        templates = Path(os.environ["LOCALAPPDATA"]) / "MidwayHud" / "templates_extract"
        cls.library = TemplateLibrary(templates)
        for category in ("heroes", "items", "souvenirs"):
            if not cls.library.templates.get(category):
                raise RuntimeError(f"缺少本地模板 {templates / category}")

    def test_single_frames(self):
        from midway_hud.vision import Recognizer
        from midway_hud.vision.frame import load_image

        for case in CASES:
            with self.subTest(file=case["file"]):
                frame = load_image(ROOT / case["file"])
                obs = Recognizer(self.library).recognize(frame)
                for key, expected in case["hud"].items():
                    with self.subTest(field=key):
                        self.assertEqual(getattr(obs, key), expected)
                if case["panel"] == "shop":
                    self.assertEqual(obs.scene, "shop")
                    self.assertEqual(obs.shop_items[:3], [o["item"] for o in case["shop"]])
                    # 扣除已拥有的暗色行，直购商品不再作为自己的散件出现。
                    parts = [item for offer in case["shop"] for item in offer["missing"]
                             if item != offer["item"]]
                    self.assertCountEqual(obs.shop_items[3:], parts)
                elif case["panel"] == "souvenir":
                    self.assertEqual(obs.scene, "souvenir")
                    count = 3 if case["id"] == 1 else 2
                    self.assertEqual(obs.souvenir_candidates[:count], case["choices"][:count])
                    self.assertEqual(obs.souvenir_candidates[count:], [None] * (3 - count))
                else:
                    self.assertNotIn(obs.scene, ("shop", "souvenir"))


if __name__ == "__main__":
    unittest.main()
