"""自动分流、抗抖与手动优先级。只用合成战报和模拟屏幕，不需要安装游戏。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from midway_hud.data_pack import DataPack, load_seed
from midway_hud.engine import buy_order, recommend_all, route_status
from midway_hud.models import RunState
from midway_hud.overlay import overlay_text
from midway_hud.server import App
from midway_hud.vision.collector import ScreenCollector
from midway_hud.vision.recognize import Observation

MIRANA = "npc_dota_hero_mirana"
SNIPER = "npc_dota_hero_sniper"
PHYS = dict(screen_souvenirs=["日耀箭袋"], items_internal=["item_mjollnir"])
SPELL = dict(screen_souvenirs=["唤星者之视"], items_internal=["item_octarine_core"])


class AutoBuildTests(unittest.TestCase):
    def setUp(self):
        data = load_seed()
        data["souvenirs"].extend(dict(name_zh=n, name_en=n, tags=[], heroes=[MIRANA])
                                 for n in ("唤星者之视", "月光箭羽"))
        self.pack = DataPack(data)
        self.pack.souvenir_aliases["旭日箭袋"] = self.pack.souvenirs["日耀箭袋"]
        self.pack.hero(MIRANA)["routes"] = [dict(
            name="混合", items=["玲珑心", "蝴蝶", "雷神之锤"], publication="sample",
            augments=["太阳金辉 · 攻击速度", "群星风暴 · 伤害"], souvenirs=["日耀箭袋"])]
        self.app = App(self.pack)
        self.store = self.app.store

    def frame(self, number, holdings, **extra):
        self.store.update_screen(dict(hero_id=MIRANA, recognition=dict(frames=number, **extra),
                                      **holdings))
        return self.store.get().build_decision

    def test_offers_preview_opening_and_wrong_hero_are_not_investment(self):
        state = RunState(hero_id=MIRANA, shop_offers=["玲珑心", "法术棱镜"],
                         opening_souvenir="日耀箭袋", owned_souvenirs=["弹鼓", "未知"],
                         souvenir_candidates=["日耀箭袋", "踏月鞍"],
                         manual_items=["黑皇杖", "阿哈利姆神杖", "图纸（蝴蝶）"],
                         augment_candidates=["群星风暴 · 伤害"], core_augments=["跳跃"])
        route = route_status(state, self.pack)
        self.assertIsNone(route["build"])
        self.assertEqual(route["decision"]["scores"], {"physical": 0, "magic": 0})

    def test_early_signal_and_conflict(self):
        state = RunState(hero_id=MIRANA, manual_items=["蝴蝶"])
        self.assertEqual(route_status(state, self.pack)["decision"]["status"], "leaning")
        state.manual_items = ["玲珑心"]
        self.assertIsNone(route_status(state, self.pack)["build"])
        state.owned_souvenirs = ["日耀箭袋", "唤星者之视"]
        self.assertIsNone(route_status(state, self.pack)["build"])
        state.manual_items = ["蝴蝶", "代达罗斯之殇"]
        self.assertEqual(route_status(state, self.pack)["build"]["build"], "physical")

    def test_duplicate_screen_and_manual_records_and_same_skill(self):
        self.frame(1, PHYS)
        self.store.update_manual(dict(owned_souvenirs=["旭日箭袋"], manual_items=["雷神之锤"],
                                      owned_augments=["群星风暴·伤害", "群星风暴（冷却）"]))
        result = self.store.get().build_decision
        self.assertEqual(result["scores"], {"physical": 8, "magic": 3})
        self.assertEqual(result["style"], "physical")
        self.store.set_core_augment("群星风暴·伤害", True)
        result = self.store.get().build_decision
        self.assertEqual(result["scores"]["magic"], 6)
        self.assertEqual(result["status"], "holding")

    def test_one_plan_for_hotkey_cards_gear_and_talents(self):
        self.frame(1, PHYS)
        self.store.update_screen(dict(scene="augment", shop_offers=["玲珑心", "法术棱镜"],
                                      gold=9999, souvenir_candidates=["月光箭羽", "踏月鞍"],
                                      augment_candidates=["群星风暴 · 伤害", None, "太阳金辉 · 攻击速度"]))
        payload = self.app.hud_payload()
        self.assertEqual(payload["state"]["build_style"], "auto")
        self.assertIn("自动物理", overlay_text(payload, compact=True))
        r = payload["recommendations"]
        self.assertIn("第 3 张", r["guide"]["action"])
        self.assertTrue(r["souvenir_compare"]["slots"][1]["pick"])
        self.assertIn("太阳金辉", r["guide"]["wave"])
        self.assertEqual(r["talents"]["steps"][0]["row"], "进攻")
        self.assertFalse({"玲珑心", "法术棱镜"}.intersection(i["name"] for i in r["items"]))
        self.assertEqual(r["items"][0]["name"], self.app.mark_next_route_item())

    def test_only_new_stable_frames_switch_and_votes_reset(self):
        self.frame(1, PHYS)
        self.assertEqual(self.frame(2, SPELL)["votes"], 1)
        self.assertEqual(self.frame(2, SPELL)["votes"], 1)
        self.store.update_manual({"gold": 500})
        self.store.update_screen({"scene": "shop", "shop_offers": ["蝴蝶"]})
        self.assertIn("暂缓购买", self.app.hud_payload()["recommendations"]["guide"]["action"])
        for _ in range(5):
            d = self.app.hud_payload()["recommendations"]["route"]["decision"]
            self.assertEqual((d["style"], d["pending"], d["votes"]), ("physical", "magic", 1))
        self.assertEqual(self.frame(3, SPELL, unknowns=["owned:0"])["votes"], 0)
        self.assertEqual(self.frame(4, SPELL)["votes"], 1)
        self.assertEqual(self.frame(5, PHYS)["votes"], 0)
        self.assertEqual(self.frame(6, SPELL)["votes"], 1)
        self.assertEqual(self.frame(8, SPELL)["votes"], 1)
        self.assertEqual(self.frame(9, SPELL)["votes"], 2)
        self.assertEqual(self.frame(10, SPELL)["style"], "magic")
        r = self.app.hud_payload()["recommendations"]
        self.assertEqual(r["talents"]["steps"][0]["row"], "技能")
        self.assertEqual(r["items"][0]["name"], buy_order(self.store.get(), self.pack)["next_item"])
        self.assertIn("群星风暴", r["guide"]["wave"])
        self.assertNotIn("暂缓购买", r["guide"]["action"])

    def test_pause_and_persistent_opposition(self):
        with patch("midway_hud.models.time.time", side_effect=[100, 101, 110, 111, 112, 113]):
            self.frame(1, PHYS)
            self.frame(2, SPELL)
            self.assertEqual(self.frame(3, SPELL)["votes"], 1)
            mixed = dict(items_internal=["item_mjollnir", "item_octarine_core"],
                         screen_souvenirs=["唤星者之视"])
            for n in (4, 5, 6):
                d = self.frame(n, mixed)
                self.assertEqual((d["style"], d["status"]), ("physical", "holding"))

    def test_no_carry_assumption_from_support_skills(self):
        state = RunState(hero_id="npc_dota_hero_crystal_maiden",
                         owned_augments=["冰霜新星", "极寒领域"])
        self.assertIsNone(route_status(state, self.pack)["build"])
        state.manual_items = ["法术棱镜"]
        self.assertEqual(route_status(state, self.pack)["build"]["build"], "magic")

    def test_screen_hero_change_and_manual_confirmation_under_occlusion(self):
        self.frame(1, PHYS)
        self.store.update_screen({"hero_id": SNIPER, "recognition": {"frames": 2}})
        self.assertIsNone(self.store.get().build_decision["style"])
        self.assertFalse(self.store.get().screen_souvenirs)
        self.frame(3, PHYS, holdings_stable=False)
        self.store.set_core_augment("群星风暴 · 伤害", True)
        self.assertEqual(self.store.get().build_decision["style"], "magic")
        self.store.update_screen({"scene": "shop", "shop_offers": ["雷神之锤"]})
        self.assertEqual(self.store.get().build_decision["style"], "magic")

    def test_core_and_manual_lock_priority(self):
        self.store.update_manual({"manual_hero_id": MIRANA})
        self.store.set_core_augment("群星风暴 · 伤害", True)
        self.assertEqual(self.store.get().build_decision["style"], "magic")
        self.store.update_manual({"locked_route": "混合"})
        self.assertTrue(route_status(self.store.get(), self.pack)["locked"])
        self.store.update_manual({"build_style": "physical"})
        self.frame(1, SPELL)
        self.assertEqual(route_status(self.store.get(), self.pack)["build"]["build"], "physical")
        self.store.update_manual({"build_style": "auto"})
        self.assertTrue(route_status(self.store.get(), self.pack)["locked"])
        self.store.update_manual({"locked_route": ""})
        self.assertEqual(self.store.get().build_decision["style"], "magic")
        self.store.remove_owned_augment("群星风暴 · 伤害")
        self.frame(2, dict(items_internal=[], screen_souvenirs=[]))
        self.assertIsNone(self.store.get().build_decision["style"])

    def test_reset_hero_change_and_no_auto_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            app = App(self.pack, persist_path=path)
            app.store.update_screen(dict(hero_id=MIRANA, **PHYS))
            app.store.update_manual({"difficulty": 5})
            self.assertNotIn("physical", path.read_text(encoding="utf-8"))
            self.assertNotIn("build_decision", path.read_text(encoding="utf-8"))
            app.store.update_manual({"manual_hero_id": SNIPER})
            self.assertIsNone(app.store.get().build_decision["style"])
            app.store.update_manual({"manual_hero_id": MIRANA})
            app.reset_run()
            self.assertIsNone(app.hud_payload()["recommendations"]["route"]["build"])

    def test_real_collector_filter_obstruction_and_turnaround(self):
        recognizer = Mock()
        collector = ScreenCollector(self.store, self.pack, recognizer, capture_fn=Mock(), vote_frames=2)

        def step(gear, relic):
            recognizer.recognize.return_value = Observation(
                hero=MIRANA, inventory=[gear], owned_souvenirs=[relic] if relic else None)
            collector.step()
            return self.store.get().build_decision

        phys = ("item_mjollnir", "日耀箭袋")
        magic = ("item_octarine_core", "唤星者之视")
        step(*phys)
        self.assertEqual(step(*phys)["style"], "physical")
        step(*magic)
        self.assertEqual(step(*magic)["votes"], 1)
        self.assertEqual(step(None, None)["status"], "paused")
        self.assertEqual(step(*magic)["votes"], 1)
        self.assertEqual(step(*magic)["votes"], 2)
        self.assertEqual(step(*magic)["style"], "magic")
