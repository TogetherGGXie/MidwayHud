"""手选流派应压过战报、异流派纪念品、商店和装备栏的干扰。"""
import tempfile
import unittest
from pathlib import Path

from midway_hud.data_pack import DataPack, load_seed
from midway_hud.engine import recommend_all
from midway_hud.models import RunState, StateStore
from midway_hud.overlay import overlay_text
from midway_hud.server import App, _manual_payload_error

MIRANA = "npc_dota_hero_mirana"


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.pack = DataPack(load_seed())
        self.hero = self.pack.hero(MIRANA)
        for name in ["唤星者之视", "月光箭羽"]:
            self.pack.souvenirs[name] = dict(name_zh=name, tags=[], heroes=[MIRANA])
        self.hero["routes"] = [dict(name="混合战报", publication="report",
                                    items=["玲珑心", "蝴蝶", "法术棱镜"],
                                    souvenirs=["唤星者之视", "日耀箭袋"],
                                    augments=["群星风暴 · 伤害", "太阳金辉 · 总持续时间",
                                              "跳跃 · 攻击速度加成", "月神之箭 · 伤害"])]
        self.state = RunState(hero_id=MIRANA, build_style="physical", locked_route="混合战报",
                              owned_souvenirs=["唤星者之视"], shop_offers=["玲珑心", "法术棱镜"],
                              gold=9999, scene="combat", lives=1)

    def test_physical_mirana_ignores_stale_lock_and_spell_relic(self):
        r = recommend_all(self.state, self.pack)
        self.assertFalse(r["route"]["locked"])
        self.assertFalse(r["route"]["suggested_route"])
        self.assertFalse(r["guide"]["alternative"])
        self.assertEqual(r["guide"]["ignored"], ["唤星者之视"])
        self.assertEqual(r["guide"]["souvenirs"], ["日耀箭袋", "踏月鞍"])
        self.assertNotIn("群星风暴", str(r["guide"]))
        self.assertIn("太阳金辉", r["guide"]["wave"])
        self.assertIn("太阳金辉", str(r["guide"]["augments"]))
        self.assertEqual(r["talents"]["steps"][0]["row"], "进攻")
        self.assertFalse({"玲珑心", "法术棱镜"}.intersection(i["name"] for i in r["items"]))
        self.assertEqual(r["items"][0]["name"], r["buy_order"]["next_item"])
        self.assertIn("物理", overlay_text({"state": self.state.to_dict(),
                                          "recommendations": r}, compact=True))
        self.state.build_style = "auto"
        self.assertTrue(recommend_all(self.state, self.pack)["route"]["locked"])

    def test_mirana_switch_updates_card_picks_and_talent_tree(self):
        self.state.scene = "augment"
        self.state.augment_candidates = ["群星风暴 · 伤害", None, "跳跃 · 攻击速度加成"]
        self.state.souvenir_candidates = ["月光箭羽", None, "日耀箭袋"]
        physical = recommend_all(self.state, self.pack)
        self.assertIn("第 3 张", physical["guide"]["action"])
        self.assertTrue(physical["souvenir_compare"]["slots"][2]["pick"])
        self.state.build_style = "magic"
        magic = recommend_all(self.state, self.pack)
        self.assertIn("第 1 张", magic["guide"]["action"])
        self.assertTrue(magic["souvenir_compare"]["slots"][0]["pick"])
        self.assertEqual(magic["talents"]["steps"][0]["row"], "技能")
        self.assertIn("玲珑心", magic["buy_order"]["next_item"])

    def test_no_star_for_off_style_only(self):
        self.state.scene = "souvenir"
        self.state.souvenir_candidates = [None, "月光箭羽", None]
        r = recommend_all(self.state, self.pack)
        self.assertNotIn("pick", r["souvenirs"][0])
        self.assertIn("偏离流派", r["guide"]["action"])

    def test_pool_filter_and_hotkey(self):
        self.hero["pool_items"] = [self.pack.items[n]["internal"]
                                   for n in ["蝴蝶", "玲珑心", "代达罗斯之殇"]]
        app = App(self.pack)
        app.store.update_manual({"build_style": "physical", "manual_hero_id": MIRANA})
        app.store.update_screen({"shop_offers": ["蝴蝶"], "gold": 9999})
        self.assertEqual(app.mark_next_route_item(), "蝴蝶")
        self.assertEqual(app.mark_next_route_item(), "代达罗斯之殇")
        self.assertIsNone(app.mark_next_route_item())

    def test_persist_scope_and_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.json"
            store = StateStore(path)
            store.update_screen({"hero_id": MIRANA})
            store.update_manual({"build_style": "physical"})
            restored = StateStore(path)
            restored.update_screen({"hero_id": "npc_dota_hero_lina"})
            self.assertEqual(restored.get().to_dict()["build_style"], "auto")
            restored.update_screen({"hero_id": MIRANA})
            self.assertEqual(restored.get().effective_build, "physical")
            restored.reset_run()
            restored.update_screen({"hero_id": MIRANA})
            self.assertEqual(restored.get().effective_build, "auto")
        self.assertTrue(_manual_payload_error({"build_style": "something"}))
        self.assertFalse(_manual_payload_error({"build_style": "magic"}))
