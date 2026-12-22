"""v0.2.7：HUD 快捷键 Ctrl+Alt+B 标记下一件已买（局内入口）。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from midway_hud.data_pack import DataPack, load_seed
from midway_hud.overlay import VK_B, VK_H, hotkey_pressed
from midway_hud.server import App

SNIPER = "npc_dota_hero_sniper"
ROUTE = ["艾莫克之鞋", "代达罗斯之殇", "怪蛇之息",
         "雷神之锤", "蝴蝶", "撒旦之邪力"]


class FakeUser32:
    def __init__(self, down):
        self.down = set(down)

    def GetAsyncKeyState(self, vk):
        return 0x8000 if vk in self.down else 0


class TestBuyHotkey(unittest.TestCase):
    def test_hotkey_pressed_per_key(self):
        ctrl_alt = {0x11, 0x12}
        self.assertTrue(hotkey_pressed(FakeUser32(ctrl_alt | {VK_B}), VK_B))
        self.assertFalse(hotkey_pressed(FakeUser32(ctrl_alt | {VK_B}), VK_H))
        self.assertFalse(hotkey_pressed(FakeUser32({VK_B}), VK_B))

    def test_mark_next_advances_until_done(self):
        app = App(DataPack(load_seed()))
        app.store.update_manual({"manual_hero_id": SNIPER})
        for expected in ROUTE:
            self.assertEqual(app.mark_next_route_item(), expected)
        self.assertIsNone(app.mark_next_route_item())  # 买完不再改状态
        self.assertEqual(app.store.get().manual_items, ROUTE)
        order = app.state_payload()["recommendations"]["buy_order"]
        self.assertEqual(order["owned_count"], 6)
        self.assertIsNone(order["next_item"])

    def test_mark_next_without_hero_is_noop(self):
        app = App(DataPack(load_seed()))
        self.assertIsNone(app.mark_next_route_item())
        self.assertEqual(app.store.get().manual_items, [])


if __name__ == "__main__":
    unittest.main()
