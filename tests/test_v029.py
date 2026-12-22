"""v0.2.9：对比 Run Advisor 补功能（自有数据支撑范围内）。"""
import json
import tempfile
import unittest
from pathlib import Path

from midway_hud.config import Config
from midway_hud.data_pack import DataPack, load_seed
from midway_hud.engine import (augment_progress, recommend_all,
                               route_status, souvenir_compare,
                               souvenir_partners, souvenir_tier)
from midway_hud.models import RunState, StateStore
from midway_hud.overlay import overlay_text
from midway_hud.server import App
from midway_hud.vision.recognize import Observation, ObservationFilter

PACK = DataPack(load_seed())
SNIPER = "npc_dota_hero_sniper"


def sniper_state(**kw):
    return RunState(hero_id=SNIPER, **kw)


class TestSouvenirTierPartnersCompare(unittest.TestCase):
    def test_tier_mapping(self):
        self.assertEqual(souvenir_tier(70), "T0")
        self.assertEqual(souvenir_tier(65), "T1")
        self.assertEqual(souvenir_tier(55), "T2")
        self.assertEqual(souvenir_tier(None), "T2")

    def test_partners_from_popular_cooccurrence(self):
        hero = PACK.hero(SNIPER)
        a, b = hero["popular_souvenirs"]
        self.assertIn(b, souvenir_partners(a, PACK))
        self.assertEqual(souvenir_partners("不存在的纪念品", PACK), [])

    def test_compare_slots_coverage_and_tier(self):
        state = sniper_state(scene="souvenir",
                             souvenir_candidates=["弹鼓", None, "救命锁链"])
        cmp_ = souvenir_compare(state, PACK)
        self.assertEqual([s["slot"] for s in cmp_["slots"]], [1, 2, 3])
        self.assertTrue(cmp_["slots"][1]["unrecognized"])
        self.assertEqual((cmp_["recognized"], cmp_["total"]), (2, 3))
        self.assertIn("认出 2 张", cmp_["coverage_note"])
        known = [s for s in cmp_["slots"] if s.get("known")]
        self.assertTrue(all(s["tier"] in ("T0", "T1", "T2") for s in known))
        self.assertTrue(any(s.get("pick") for s in cmp_["slots"]))

    def test_overlay_compare_coverage(self):
        app = App(PACK)
        app.store.update_screen({
            "scene": "souvenir", "hero_id": SNIPER,
            "souvenir_candidates": ["弹鼓", None]})
        text = overlay_text(app.state_payload())
        self.assertIn("认出 1 张", text)
        self.assertIn("未认清卡位", text)


class TestRouteAdaptation(unittest.TestCase):
    def test_mid_run_swap_triggers_suggestion(self):
        popular = PACK.hero(SNIPER)["popular_souvenirs"][0]
        state = sniper_state(owned_souvenirs=["无关纪念品", popular])
        status = route_status(state, PACK)
        self.assertTrue(status["suggested_route"])
        self.assertIn(popular, status["suggested_reason"])

    def test_locked_but_swapped_away_warns_and_l_unlocks(self):
        app = App(PACK)
        popular = PACK.hero(SNIPER)["popular_souvenirs"][0]
        app.store.update_screen({"hero_id": SNIPER})
        app.store.update_manual({"locked_route": "通用路线",
                                 "opening_souvenir": popular,
                                 "owned_souvenirs": ["别的纪念品"]})
        status = route_status(app.store.get(), PACK)
        self.assertTrue(status["suggested_unlock"])
        self.assertIn("解锁", status["route_warning"])
        self.assertEqual(app.accept_route_suggestion(), "")
        self.assertEqual(app.store.get().locked_route, "")


class TestAugmentCore(unittest.TestCase):
    def test_core_progress_and_persist(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "run_state.json"
            store = StateStore(persist_path=path)
            self.assertTrue(store.set_core_augment("玻璃大炮强化", True))
            store.add_owned_augment("拿走金钱")
            store.update_manual({"augment_target": 3})
            prog = augment_progress(store.get())
            self.assertEqual((prog["owned_count"], prog["core_count"],
                              prog["remaining"]), (2, 1, 2))
            restored = StateStore(persist_path=path).get()
            self.assertEqual(restored.core_augments, ["玻璃大炮强化"])
            self.assertEqual(restored.augment_target, 3)
            store.remove_owned_augment("玻璃大炮强化")
            self.assertEqual(store.get().core_augments, [])


class TestAuditSmallItems(unittest.TestCase):
    def test_scene_two_frame_vote_no_flicker(self):
        filt = ObservationFilter(required=3)
        self.assertEqual(filt.apply(Observation(scene="shop")), {})
        self.assertEqual(filt.apply(Observation(scene="combat")), {})
        self.assertEqual(filt.apply(Observation(scene="combat")),
                         {"scene": "combat"})

    def test_config_type_validation(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "config.json"
            path.write_text(json.dumps(
                {"port": "abc", "match_threshold": 1, "vote_frames": 2.0,
                 "overlay_x": "x", "unknown": 1}), encoding="utf-8")
            cfg = Config.load(path)
            self.assertEqual(cfg.port, 41906)
            self.assertEqual(cfg.match_threshold, 1.0)
            self.assertEqual(cfg.vote_frames, 2)
            self.assertEqual(cfg.overlay_x, 24)

    def test_meta_heroes_overview_and_diagnostics(self):
        app = App(PACK)
        payload = recommend_all(sniper_state(), PACK)
        self.assertIn("souvenir_compare", payload)
        self.assertIn("augment_progress", payload)
        self.assertEqual(len(PACK.data["heroes"]), 31)
        self.assertTrue(all(h["routes"] and h["popular_souvenirs"]
                            for h in PACK.data["heroes"]))


if __name__ == "__main__":
    unittest.main()
