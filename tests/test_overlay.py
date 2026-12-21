import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from midway_hud.overlay import (HWND_TOPMOST, TOPMOST_FLAGS,
                                WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW,
                                WS_EX_TOPMOST, assert_topmost,
                                exstyle_with_hud_flags, hotkey_pressed,
                                overlay_text)


def payload(scene="combat", **state_over):
    state = {"scene": scene, "gold": 1500, "chapter": 2, "difficulty": 5,
             "lives": 1, "screen_age_sec": 0.4,
             "recognition": {"scene_confidence": 0.9,
                             "unknowns": ["shop:3"]},
             "shop_offers": ["漩涡", "蝴蝶"],
             "augment_candidates": ["玻璃大炮强化", "拿走金钱"],
             "owned_souvenirs": ["飞行员电台"]}
    state.update(state_over)
    return {"state": state,
            "recommendations": {
                "hero": {"name_zh": "矮人直升机", "tier": "S",
                         "roles": ["清波输出", "首领输出"]},
                "owned_items": ["相位鞋"],
                "items": [{"name": "漩涡", "score": 120, "cost": 2000,
                           "reasons": ["路线第 1 件"]},
                          {"name": "蝴蝶", "score": 90, "cost": 1000,
                           "reasons": ["商店当前有售"]}],
                "souvenirs": [{"name": "礼菇吉娜披风", "score": 85,
                               "pick": True, "reasons": ["热门纪念品"]},
                              {"name": "飞行员电台", "score": 40,
                               "reasons": ["通用强度"]}],
                "augments": [{"ability": "镶嵌工具提示", "score": 0,
                              "reasons": ["强化复制器给核心技能翻倍"]}],
                "team_gaps": ["队伍缺「前排承伤」，优先补位"]},
            "board": {"cells": ["unknown"] * 24, "recommendations": []}}


class TestOverlayText(unittest.TestCase):
    def test_header_and_common_sections(self):
        text = overlay_text(payload())
        self.assertIn("矮人直升机（S）·清波输出/首领输出", text)
        self.assertIn("战斗", text)
        self.assertIn("金币 1500", text)
        self.assertIn("第2章", text)
        self.assertIn("难度5", text)
        self.assertIn("生命1", text)
        self.assertIn("识别 0.4s 前", text)
        self.assertIn("未认清: shop:3", text)
        self.assertIn("漩涡（120）2000金 差500", text)
        self.assertIn("蝴蝶（90）1000金✓", text)
        self.assertIn("已有装备: 相位鞋", text)
        self.assertIn("已有纪念品: 飞行员电台", text)
        self.assertIn("队伍缺「前排承伤」", text)

    def test_stale_warning(self):
        text = overlay_text(payload(screen_age_sec=9.0))
        self.assertIn("⚠ 识别停滞 9s", text)
        text = overlay_text(payload(screen_age_sec=None))
        self.assertIn("尚无识别帧", text)

    def test_souvenir_scene(self):
        text = overlay_text(payload(scene="souvenir"))
        self.assertIn("选纪念品", text)
        self.assertIn("★ 礼菇吉娜披风（85） — 热门纪念品", text)
        self.assertIn("飞行员电台（40）", text)

    def test_augment_scene_shows_candidates(self):
        text = overlay_text(payload(scene="augment"))
        self.assertIn("选强化", text)
        self.assertIn("玻璃大炮强化", text)
        self.assertIn("拿走金钱", text)
        self.assertIn("强化复制器给核心技能翻倍", text)

    def test_shop_scene_marks_route_and_afford(self):
        text = overlay_text(payload(scene="shop"))
        self.assertIn("商店在售", text)
        self.assertIn("★ 漩涡 2000金 还差500", text)
        self.assertIn("★ 蝴蝶 1000金 ✓买得起", text)

    def test_empty_payload_does_not_crash(self):
        text = overlay_text({})
        self.assertIn("未识别英雄", text)


class FakeUser32:
    def __init__(self, pressed=()):
        self.calls = []
        self.pressed = set(pressed)

    def SetWindowPos(self, *args):
        self.calls.append(args)
        return 1

    def GetAsyncKeyState(self, vk):
        return 0x8000 if vk in self.pressed else 0


class TestTopmost(unittest.TestCase):
    def test_exstyle_flags(self):
        style = exstyle_with_hud_flags(0x00000100)
        self.assertTrue(style & WS_EX_TOPMOST)
        self.assertTrue(style & WS_EX_TOOLWINDOW)
        self.assertTrue(style & WS_EX_NOACTIVATE)
        self.assertTrue(style & 0x00000100)  # 原标志保留

    def test_assert_topmost_args(self):
        fake = FakeUser32()
        self.assertTrue(assert_topmost(12345, user32=fake))
        self.assertEqual(fake.calls,
                         [(12345, HWND_TOPMOST, 0, 0, 0, 0, TOPMOST_FLAGS)])
        # SWP_NOACTIVATE 必须在 flags 里（不抢焦点）
        self.assertTrue(TOPMOST_FLAGS & 0x0010)

    def test_assert_topmost_bad_hwnd(self):
        self.assertFalse(assert_topmost(0, user32=FakeUser32()))

    def test_hotkey(self):
        self.assertTrue(hotkey_pressed(FakeUser32(pressed=(0x11, 0x12, 0x48))))
        self.assertFalse(hotkey_pressed(FakeUser32(pressed=(0x11, 0x48))))


if __name__ == "__main__":
    unittest.main()
