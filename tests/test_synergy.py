"""纪念品换装、技能和别名都在本地快照上验证。"""
import unittest

from midway_hud.data_pack import DataPack, load_seed, merge_catalog
from midway_hud.engine import recommend_all
from midway_hud.models import Ability, RunState
from midway_hud.server import App

SNIPER = "npc_dota_hero_sniper"


class SynergyTest(unittest.TestCase):
    def setUp(self):
        self.pack = DataPack(load_seed())
        hero = self.pack.hero(SNIPER)
        hero["routes"] = [dict(name="固定路线", items=["代达罗斯之殇", "艾莫克之鞋", "玲珑心"])]
        self.state = RunState(hero_id=SNIPER, locked_route="固定路线")

    def test_same_route_changes_with_relic(self):
        for held, target in [([], "代达罗斯之殇"), (["弹鼓"], "艾莫克之鞋"),
                             (["训练瞄准镜"], "玲珑心"), (["未知"], "代达罗斯之殇")]:
            with self.subTest(held=held):
                self.state.owned_souvenirs = held
                result = recommend_all(self.state, self.pack)
                self.assertEqual(result["items"][0]["name"], target)
                self.assertEqual(result["buy_order"]["next_item"], target)
                self.assertTrue(result["route"]["locked"])
                if result["guide"]["priorities"]:
                    self.assertIn(held[0], result["guide"]["reason"])

    def test_confirm_swap_and_clear(self):
        app = App(self.pack)
        app.store.update_screen({"hero_id": SNIPER, "scene": "souvenir",
                                 "souvenir_candidates": [None, "弹鼓", None]})
        self.assertEqual(app.confirm_candidate(1), "弹鼓")
        self.assertEqual(app.mark_next_route_item(), "艾莫克之鞋")
        app.store.update_manual({"owned_souvenirs": [], "manual_items": []})
        self.assertEqual(app.store.get().opening_souvenir, "")
        for names, target in [(["训练瞄准镜"], "玲珑心"), (["弹鼓"], "艾莫克之鞋"),
                              ([], "代达罗斯之殇")]:
            app.store.update_screen({"screen_souvenirs": names})
            self.assertEqual(app.hud_payload()["recommendations"]["buy_order"]["next_item"], target)

    def test_affordable_shop_and_duplicates(self):
        self.state.owned_souvenirs = ["训练瞄准镜"]
        self.state.shop_offers = ["艾莫克之鞋"]
        self.pack.items["艾莫克之鞋"]["cost"] = 1000
        self.state.gold = 1000
        result = recommend_all(self.state, self.pack)
        self.assertEqual(result["items"][0]["name"], "艾莫克之鞋")
        self.state.owned_souvenirs *= 2
        self.assertEqual(result["items"], recommend_all(self.state, self.pack)["items"])

    def test_augment_selection_and_souvenir_synergy(self):
        self.state.scene = "augment"
        self.state.abilities = [Ability("瞄准", 2), Ability("暗杀", 2)]
        self.state.augment_candidates = ["瞄准 · 持续时间", None, "暗杀 · 伤害"]
        self.state.souvenir_candidates = ["静心面具", "救命锁链", "训练瞄准镜"]
        self.state.owned_souvenirs = ["训练瞄准镜"]
        result = recommend_all(self.state, self.pack)
        self.assertIn("第 3 张", result["guide"]["action"])
        self.assertEqual(result["augments"][0]["ability"], "暗杀")
        self.assertEqual(result["souvenirs"][0]["name"], "静心面具")
        self.assertIn("训练瞄准镜", result["souvenirs"][0]["reasons"][0])
        self.state.owned_souvenirs = ["弹鼓"]
        self.assertIn("第 1 张", recommend_all(self.state, self.pack)["guide"]["action"])

    def test_alternative_in_pool_only_when_unlocked(self):
        hero = self.pack.hero(SNIPER)
        hero["routes"][0]["items"].remove("玲珑心")
        hero["pool_items"] = [self.pack.items["玲珑心"]["internal"]]
        self.state.owned_souvenirs = ["训练瞄准镜"]
        self.assertFalse(recommend_all(self.state, self.pack)["guide"]["alternative"])
        self.state.locked_route = ""
        self.assertIn("玲珑心", recommend_all(self.state, self.pack)["guide"]["alternative"])
        self.state.manual_items = ["玲珑心"]
        self.assertFalse(recommend_all(self.state, self.pack)["guide"]["alternative"])

    def test_tie_between_reports_prefers_linked_ability(self):
        hero = self.pack.hero(SNIPER)
        hero["routes"] = [dict(name=skill, items=["艾莫克之鞋"], souvenirs=["训练瞄准镜"],
                               augments=[skill + " · 伤害"], publication=skill)
                          for skill in ("瞄准", "暗杀")]
        self.state.owned_souvenirs = ["训练瞄准镜"]
        self.assertEqual(recommend_all(self.state, self.pack)["route"]["active_route"], "暗杀")
        self.state.locked_route = "瞄准"
        self.assertEqual(recommend_all(self.state, self.pack)["route"]["active_route"], "瞄准")

    def test_game_name_and_seed_name_are_the_same_relic(self):
        seed = load_seed()
        pack = DataPack(merge_catalog(seed, {"souvenirs": {
            "id": {"name_zh": "散射铁手", "name_en": "Spread Shooter"}}}))
        state = RunState(hero_id="npc_dota_hero_snapfire", owned_souvenirs=["散射铁手"],
                         souvenir_candidates=["散弹发射器", "救命锁链"])
        rec = recommend_all(state, pack)
        self.assertIn("霹雳铁手", rec["guide"]["priorities"][0])
        self.assertTrue(rec["souvenir_compare"]["slots"][1]["pick"])
        self.assertEqual(rec["route"]["suggested_route"], "通用路线")
