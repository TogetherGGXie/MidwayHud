"""局内攻略使用合成数据验证，不依赖本机战报和游戏目录。"""
import unittest

from midway_hud.community import apply_routes
from midway_hud.data_pack import DataPack, load_seed
from midway_hud.engine import recommend_all
from midway_hud.models import RunState
from midway_hud.overlay import overlay_text
from midway_hud.server import App
from test_community import example_data, example_routes
from test_crafting import fixture


class GuideTests(unittest.TestCase):
    def setUp(self):
        data = example_data()
        self.affix = "item_dark_carnival_affix_attack"
        data["augments"] = {self.affix: {}}
        self.pack = DataPack(data)
        snapshot = example_routes()
        snapshot["labels"]["Attack"] = "精准 · 攻击力"
        snapshot["heroes"]["甲"][0]["augments"] = ["Attack"]
        apply_routes(self.pack, snapshot)
        self.state = RunState(hero_id="甲")

    def test_each_hero_has_two_distinct_tactics(self):
        pack = DataPack(load_seed())
        for hero in pack.heroes:
            guide = recommend_all(RunState(hero_id=hero), pack)["guide"]
            self.assertTrue(guide["wave"] and guide["boss"], hero)
            self.assertNotEqual(guide["wave"], guide["boss"])
        self.assertEqual(recommend_all(RunState(), pack)["guide"]["action"], "")

    def test_report_tie_uses_inventory_but_respects_lock(self):
        self.state.items_internal = ["i6"]
        routes = self.pack.hero("甲")["routes"]
        self.assertEqual(recommend_all(self.state, self.pack)["route"]["active_route"],
                         routes[2]["name"])
        self.state.owned_souvenirs = ["纪念品5"]
        self.assertEqual(recommend_all(self.state, self.pack)["route"]["active_route"],
                         routes[4]["name"])
        self.state.locked_route = routes[1]["name"]
        self.assertEqual(recommend_all(self.state, self.pack)["route"]["active_route"],
                         routes[1]["name"])

    def test_shop_and_hotkey_follow_same_report_target(self):
        app = App(self.pack)
        app.store.update_screen({"hero_id": "甲", "scene": "shop",
                                 "gold": 300, "shop_offers": ["装备3", "装备4"]})
        rec = app.hud_payload()["recommendations"]
        self.assertIn("先买 装备3", rec["guide"]["action"])
        self.assertEqual(rec["buy_order"]["next_item"], "装备3")
        self.assertEqual(app.mark_next_route_item(), "装备3")
        self.assertIn("差 100 金", app.hud_payload()["recommendations"]["guide"]["action"])

    def test_no_shop_evidence_and_unknown_gold(self):
        rec = recommend_all(self.state, self.pack)
        self.assertIn("优先找", rec["guide"]["action"])
        self.state.shop_offers = ["装备1"]
        action = recommend_all(self.state, self.pack)["guide"]["action"]
        self.assertIn("在售", action)
        self.assertNotIn("先买", action)
        self.assertNotIn("差", action)

    def test_never_spend_for_off_route_after_completion(self):
        self.state.manual_items = ["装备1", "装备2", "装备3", "装备4"]
        self.state.shop_offers = ["装备7"]
        self.assertIn("已齐", recommend_all(self.state, self.pack)["guide"]["action"])

    def test_card_position_tie_partial_and_duplicate(self):
        self.state.scene = "souvenir"
        self.state.souvenir_candidates = ["纪念品1", None, "纪念品4"]
        rec = recommend_all(self.state, self.pack)
        self.assertIn("1、3 张同分", rec["guide"]["action"])
        self.assertFalse(any(card.get("pick") for card in rec["souvenirs"]))
        self.state.owned_souvenirs = ["纪念品1"]
        rec = recommend_all(self.state, self.pack)
        self.assertIn("第 3 张", rec["guide"]["action"])
        self.assertTrue(rec["souvenir_compare"]["slots"][2]["pick"])
        text = overlay_text({"state": self.state.to_dict(), "recommendations": rec}, compact=True)
        self.assertIn("第 3 张", text)
        self.assertIn("2/3", text)
        self.assertLessEqual(len(text.splitlines()), 5)

    def test_augment_labels_and_skip_registered_choice(self):
        self.state.scene = "augment"
        label = self.pack.augment_name_zh(self.affix)
        self.assertEqual(label, "精准 · 攻击力")
        self.state.augment_candidates = ["攻击力", None, label]
        rec = recommend_all(self.state, self.pack)
        self.assertIn("第 3 张", rec["guide"]["action"])
        self.assertIn("未认清", rec["guide"]["reason"])
        self.state.owned_augments = [label]
        self.assertIn("第 1 张", recommend_all(self.state, self.pack)["guide"]["action"])

    def test_missing_augment_icons_show_manual_targets_without_guessing_slot(self):
        self.state.scene = "augment"
        self.state.augment_candidates = [None] * 3
        rec = recommend_all(self.state, self.pack)
        self.assertIn("精准 · 攻击力", rec["guide"]["reason"])
        self.assertNotIn("第", rec["guide"]["action"])
        text = overlay_text({"state": self.state.to_dict(), "recommendations": rec}, compact=True)
        self.assertIn("点选补录", text)

    def test_direct_price_and_component_price_are_independent(self):
        pack, hero = fixture()
        state = RunState(hero_id=hero, manual_items=["中件"], gold=350,
                         shop_offers=["大件"], scene="shop")
        rec = recommend_all(state, pack)
        self.assertTrue(rec["items"][0]["affordable"])
        self.assertFalse(rec["items"][0]["can_buy_direct"])
        self.assertIn("差 350 金", rec["guide"]["action"])
        self.assertNotIn("先买", rec["guide"]["action"])
        state.shop_offers.append("乙")
        rec = recommend_all(state, pack)
        self.assertIn("先买 乙", rec["guide"]["action"])
        state.items_internal = ["item_dc_mid", "item_dc_mid"]
        self.assertEqual(recommend_all(state, pack)["guide"]["action"], "合成 大件")
