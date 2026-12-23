"""识别性能门控测试（v0.3.1 候选）：面板/锚点门控后，
无关槽位不做模板匹配，场景与候选结果与全量匹配一致。

合成帧复用 test_vision 的图案/帧构造；SpyLibrary 统计每类
match 调用次数，证明门控真的跳过了槽位而非只改了结果。
"""
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from test_vision import base_frame, make_library, paste_roi, pattern

from midway_hud.vision import Frame, Recognizer, TemplateLibrary, build_layout


class SpyLibrary(TemplateLibrary):
    """在 make_library 模板之上计数 match 调用（按类别）。"""

    def __init__(self, base: TemplateLibrary):
        super().__init__()
        self._layers = base._layers
        self._refresh()
        self.calls: dict[str, int] = {}

    def match(self, category, roi_frame, candidates=None):
        self.calls[category] = self.calls.get(category, 0) + 1
        return super().match(category, roi_frame, candidates)


class TestGating(unittest.TestCase):
    def setUp(self):
        self.layout = build_layout()
        self.lib = SpyLibrary(make_library())
        # 强化模板（make_library 无 augments 类别模板）
        self.lib.add("augments", "玻璃大炮强化", pattern("aug-glass"))
        self.lib.add("augments", "拿走金钱", pattern("aug-gold"))
        self.recognizer = Recognizer(self.lib, self.layout)

    def recognize(self, frame):
        self.lib.calls.clear()
        return self.recognizer.recognize(frame)

    def test_combat_skips_augment_and_probes_only(self):
        obs = self.recognize(base_frame(self.layout))
        self.assertEqual(obs.scene, "combat")
        self.assertEqual(obs.hero, "npc_dota_hero_sniper")
        self.assertEqual(obs.inventory[0], "item_greater_crit")
        self.assertEqual(obs.gold, 5300)
        # 无绿卡面板：强化整类不匹配（854 池的主要浪费）
        self.assertEqual(self.lib.calls.get("augments", 0), 0)
        self.assertEqual(obs.confidences["matched_augment"], 0)
        # 商店只探针目标槽且前两槽未命中即停，不扫 15 槽
        self.assertEqual(obs.confidences["matched_shop"], 2)
        # 纪念品探针两槽未命中即停（第 3 槽不可能凑够门槛 2）
        self.assertEqual(obs.confidences["matched_souvenir"], 2)
        # 装备栏 9 槽 + 商店探针 2 槽走 items 类别
        self.assertEqual(self.lib.calls["items"], 11)

    def test_shop_icons_escalate_to_full_shelf(self):
        frame = base_frame(self.layout)
        for slot, name in (("shop_0", "item_black_king_bar"),
                           ("shop_1", "item_butterfly"),
                           ("shop_2", "item_assault")):
            frame = paste_roi(frame, self.layout, slot, pattern(name))
        obs = self.recognize(frame)
        self.assertEqual(obs.scene, "shop")
        self.assertIn("item_black_king_bar", obs.shop_items)
        self.assertIn("item_butterfly", obs.shop_items)
        self.assertIn("item_assault", obs.shop_items)
        # 探针命中 >=2 后补齐全部 15 槽取完整货架
        self.assertEqual(obs.confidences["matched_shop"], 15)
        self.assertEqual(self.lib.calls.get("augments", 0), 0)

    def test_souvenir_icons_candidates_unchanged(self):
        frame = base_frame(self.layout)
        frame = paste_roi(frame, self.layout, "souvenir_0",
                          pattern("souv-弹鼓"))
        frame = paste_roi(frame, self.layout, "souvenir_1",
                          pattern("souv-救命锁链"))
        frame = paste_roi(frame, self.layout, "souvenir_2",
                          pattern("souv-不存在的纪念品"))
        obs = self.recognize(frame)
        self.assertEqual(obs.scene, "souvenir")
        self.assertEqual(obs.souvenir_candidates,
                         ["弹鼓", "救命锁链", None])
        self.assertIn("souvenir:souvenir_2", obs.unknowns)
        self.assertEqual(self.lib.calls.get("augments", 0), 0)
        self.assertEqual(obs.confidences["matched_shop"], 2)

    def _choice_frame(self, orange_icon: bool) -> Frame:
        frame = base_frame(self.layout)
        x, y, w, h = self.layout["souvenir_panel"].to_pixels(frame)
        frame = frame.fill_rect(x, y, w, h, (20, 45, 38))
        if not orange_icon:
            # 纪念品卡面放纪念品图标；强化卡面不会有纪念品图标，
            # 否则纪念品内容分 0.9 会压过强化面板分 0.85
            frame = paste_roi(frame, self.layout, "souvenir_0",
                              pattern("souv-弹鼓"))
            frame = paste_roi(frame, self.layout, "souvenir_1",
                              pattern("souv-救命锁链"))
        if orange_icon:
            x, y, w, h = self.layout["augment_0"].to_pixels(frame)
            frame = frame.fill_rect(x, y, w, h, (200, 120, 40))
        return frame

    def test_choice_panel_matches_both_choice_categories(self):
        obs = self.recognize(self._choice_frame(False))
        self.assertEqual(obs.scene, "souvenir")
        self.assertEqual(obs.souvenir_candidates[:2], ["弹鼓", "救命锁链"])
        # 绿卡面板在场：纪念品与强化都全量（强化命中是
        # is_augment 的回退判定依据，不能只查一类）
        self.assertEqual(obs.confidences["matched_souvenir"], 3)
        self.assertEqual(obs.confidences["matched_augment"], 3)
        self.assertEqual(obs.confidences["matched_shop"], 2)

    def test_choice_panel_with_orange_is_augment(self):
        obs = self.recognize(self._choice_frame(True))
        self.assertEqual(obs.scene, "augment")
        self.assertEqual(len(obs.augment_candidates), 3)
        self.assertEqual(obs.confidences["matched_augment"], 3)
        self.assertEqual(obs.confidences["matched_shop"], 2)

    def test_shop_panel_matches_full_shop_skips_augment(self):
        frame = base_frame(self.layout)
        x, y, w, h = self.layout["shop_panel"].to_pixels(frame)
        frame = frame.fill_rect(x, y, w, h, (30, 22, 38))
        for slot, name in (("shop_0", "item_black_king_bar"),
                           ("shop_1", "item_butterfly"),
                           ("shop_3", "item_assault")):
            frame = paste_roi(frame, self.layout, slot, pattern(name))
        obs = self.recognize(frame)
        self.assertEqual(obs.scene, "shop")
        self.assertIn("item_assault", obs.shop_items)  # 组件槽也识别
        self.assertEqual(obs.confidences["matched_shop"], 15)
        self.assertEqual(self.lib.calls.get("augments", 0), 0)

    def test_ambiguous_shop_panel_band_matches_full(self):
        """darkpurple 占比在模糊带 (0.52, 0.60]：面板分不够判
        商店，但必须全量匹配保内容判定（组件槽命中也能判）。"""
        frame = base_frame(self.layout)
        x, y, w, h = self.layout["shop_panel"].to_pixels(frame)
        frame = frame.fill_rect(x, y, int(w * 0.56), h, (30, 22, 38))
        # 目标槽留空，只在组件槽放已知装备
        for slot, name in (("shop_3", "item_black_king_bar"),
                           ("shop_4", "item_butterfly"),
                           ("shop_5", "item_assault")):
            frame = paste_roi(frame, self.layout, slot, pattern(name))
        feat = self.recognizer._scene_features(frame)
        self.assertGreater(feat["shop_panel"], 0.52)
        self.assertLessEqual(feat["shop_panel"], 0.60)
        obs = self.recognize(frame)
        self.assertEqual(obs.confidences["matched_shop"], 15)
        self.assertEqual(obs.scene, "shop")
        self.assertIn("item_black_king_bar", obs.shop_items)

    def test_augment_anchor_without_panel_still_matches(self):
        frame = base_frame(self.layout)
        frame = paste_roi(frame, self.layout, "augment_anchor",
                          pattern("anchor-augment"))
        obs = self.recognize(frame)
        self.assertEqual(obs.scene, "augment")
        # 锚点可胜出时强化候选必须齐全，不能被门控跳过
        self.assertEqual(obs.confidences["matched_augment"], 3)
        self.assertEqual(len(obs.augment_candidates), 3)


class TestMatchExactness(unittest.TestCase):
    """点积微优化后 match 结果与旧实现（生成器乘加+全排序）
    逐项一致，含并列与重名同向量模板。"""

    @staticmethod
    def _old_match(lib, category, roi):
        from midway_hud.vision.templates import is_blank, normalize_icon
        pool = lib.templates.get(category, {})
        if is_blank(roi):
            return None, 0.0, 0.0, None, True
        vector = normalize_icon(roi)
        if vector is None:
            return None, 0.0, 0.0, None, True
        if not pool:
            return None, 0.0, 0.0, None, False
        scored = sorted(
            ((sum(a * b for a, b in zip(vector, tmpl)), name)
             for name, tmpl in pool.items()), reverse=True)
        best_score, best_name = scored[0]
        second_score, second_name = 0.0, None
        for score, name in scored[1:]:
            if pool[name] != pool[best_name]:
                second_score, second_name = score, name
                break
        confidence = max(0.0, min(1.0, best_score))
        margin = best_score - second_score
        if confidence < lib.threshold or margin < lib.min_margin:
            return None, confidence, margin, second_name, False
        return best_name, confidence, margin, second_name, False

    def test_match_matches_old_implementation(self):
        rng = random.Random(7)
        lib = TemplateLibrary()
        for i in range(60):
            lib.add("items", f"item_{i:02d}", pattern(f"exact-{i}"))
        # 重名同向量 + 并列候选
        lib.add("items", "item_dup_a", pattern("exact-0"))
        lib.add("items", "item_dup_b", pattern("exact-0"))
        for trial in range(40):
            if trial % 4 == 0:
                roi = pattern(f"exact-{rng.randrange(60)}")
            else:
                roi = pattern(f"unseen-{trial}")
            got = lib.match("items", roi)
            want = self._old_match(lib, "items", roi)
            # NumPy 矩阵路径浮点舍入与纯 Python 差 ~1e-15，近似比较
            self.assertEqual((got.name, got.second_name, got.blank),
                             (want[0], want[3], want[4]))
            self.assertAlmostEqual(got.confidence, want[1], places=12)
            self.assertAlmostEqual(got.margin, want[2], places=12)


if __name__ == "__main__":
    unittest.main()
