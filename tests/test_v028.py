"""v0.2.8：过期候选清除 / reset 恢复 / 金币未知 / 确认快捷键 /
单实例 / 状态落盘。"""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from midway_hud.app import existing_instance, main as app_main
from midway_hud.data_pack import DataPack, load_seed
from midway_hud.engine import recommend_items
from midway_hud.models import RunState, StateStore
from midway_hud.overlay import VK_1, VK_L, hotkey_pressed, overlay_text
from midway_hud.server import App, serve
from midway_hud.vision.collector import ScreenCollector
from midway_hud.vision.recognize import Observation, ObservationFilter

SNIPER = "npc_dota_hero_sniper"


def obs(scene, **kw):
    return Observation(scene=scene, **kw)


class TestStaleCandidatesCleared(unittest.TestCase):
    def test_leaving_shop_clears_offers(self):
        filt = ObservationFilter(required=3)
        for _ in range(3):
            patch = filt.apply(obs("shop", shop_items=["蝴蝶", None]))
        self.assertEqual(patch["shop_items"], ["蝴蝶", None])
        patches = [filt.apply(obs("combat", hero=SNIPER)) for _ in range(3)]
        # 场景 2 帧提交（v0.2.9），过期清理由场景提交触发
        self.assertEqual(patches[1]["scene"], "combat")
        self.assertEqual(patches[1]["shop_items"], [])  # 过期货架清掉
        self.assertEqual(filt.committed["shop_items"], ())
        # 回商店同货架能重新提交，不被旧 committed 挡住
        for _ in range(3):
            patch = filt.apply(obs("shop", shop_items=["蝴蝶", None]))
        self.assertEqual(patch["shop_items"], ["蝴蝶", None])

    def test_choice_scene_switch_clears_other(self):
        filt = ObservationFilter(required=2)
        for _ in range(2):
            filt.apply(obs("souvenir",
                           souvenir_candidates=["弹鼓", None, "救命锁链"]))
        for _ in range(2):
            patch = filt.apply(obs("augment",
                                   augment_candidates=["拿走金钱", None]))
        self.assertEqual(patch["souvenir_candidates"], [])
        self.assertEqual(patch["augment_candidates"], ["拿走金钱", None])

    def test_collector_state_cleared_and_positions_kept(self):
        store = StateStore()
        pack = DataPack(load_seed())
        collector = ScreenCollector(store, pack, recognizer=None,
                                    capture_fn=lambda: None, vote_frames=2)
        # 直接喂滤波+映射，绕过抓帧/识别
        for o in [obs("souvenir", souvenir_candidates=["弹鼓", None])] * 2:
            store.update_screen(
                collector._to_state_patch(collector.filter.apply(o)))
        self.assertEqual(store.get().souvenir_candidates, ["弹鼓", None])
        for o in [obs("combat", hero=SNIPER)] * 2:
            store.update_screen(
                collector._to_state_patch(collector.filter.apply(o)))
        self.assertEqual(store.get().souvenir_candidates, [])


class TestResetRestores(unittest.TestCase):
    def test_filter_reset_reemits_same_hero(self):
        filt = ObservationFilter(required=3)
        for _ in range(3):
            filt.apply(obs("combat", hero=SNIPER))
        filt.reset()
        patches = [filt.apply(obs("combat", hero=SNIPER))
                   for _ in range(3)]
        self.assertEqual(patches[-1]["hero"], SNIPER)

    def test_app_reset_resets_collector_filter(self):
        app = App(DataPack(load_seed()))
        collector = ScreenCollector(app.store, app.pack, recognizer=None,
                                    capture_fn=lambda: None, vote_frames=2)
        app.collector = collector
        for _ in range(2):
            patch = collector.filter.apply(obs("combat", hero=SNIPER))
        app.store.update_screen(collector._to_state_patch(patch))
        self.assertEqual(app.store.get().hero_id, SNIPER)
        app.reset_run()
        self.assertEqual(app.store.get().hero_id, "")
        for _ in range(2):
            patch = collector.filter.apply(obs("combat", hero=SNIPER))
        self.assertEqual(patch["hero"], SNIPER)  # 同英雄能重新提交


class TestGoldUnknown(unittest.TestCase):
    def setUp(self):
        self.pack = DataPack(load_seed())

    def test_default_none_and_no_diff_reasons(self):
        state = RunState(hero_id=SNIPER)
        self.assertIsNone(state.gold)
        for item in recommend_items(state, self.pack):
            for reason in item["reasons"]:
                self.assertNotIn("还差", reason)
                self.assertNotIn("金币足够", reason)

    def test_manual_gold_enables_and_clears(self):
        store = StateStore()
        store.update_manual({"gold": 6000})
        self.assertEqual(store.get().gold, 6000)
        store.update_manual({"gold": None})
        self.assertIsNone(store.get().gold)
        store.update_manual({"gold": "垃圾"})
        self.assertIsNone(store.get().gold)  # 垃圾值不崩、不覆盖

    def test_overlay_shows_question_mark(self):
        payload = {"state": {"scene": "shop", "gold": None,
                             "shop_offers": ["蝴蝶"],
                             "screen_age_sec": 0.5},
                   "recommendations": {"items": [
                       {"name": "蝴蝶", "score": 90, "cost": 5450,
                        "reasons": ["路线第 5 件"]}]}}
        text = overlay_text(payload)
        self.assertIn("金币 ?", text)
        self.assertNotIn("还差", text)
        self.assertNotIn("差5450", text)


class TestConfirmHotkeys(unittest.TestCase):
    def setUp(self):
        self.app = App(DataPack(load_seed()))

    def test_confirm_souvenir_first_fills_opening(self):
        self.app.store.update_screen(
            {"scene": "souvenir",
             "souvenir_candidates": [None, "弹鼓", "救命锁链"]})
        self.assertIsNone(self.app.confirm_candidate(0))   # 未认清卡位
        self.assertEqual(self.app.confirm_candidate(1), "弹鼓")
        state = self.app.store.get()
        self.assertEqual(state.owned_souvenirs, ["弹鼓"])
        self.assertEqual(state.opening_souvenir, "弹鼓")  # 首件自动填
        self.assertIsNone(self.app.confirm_candidate(1))   # 去重不重复
        self.assertIsNone(self.app.confirm_candidate(5))   # 卡位不存在
        self.assertEqual(self.app.confirm_candidate(2), "救命锁链")
        self.assertEqual(self.app.store.get().opening_souvenir, "弹鼓")

    def test_confirm_augment_and_wrong_scene(self):
        self.app.store.update_screen(
            {"scene": "augment",
             "augment_candidates": ["玻璃大炮强化", None]})
        self.assertEqual(self.app.confirm_candidate(0), "玻璃大炮强化")
        self.assertEqual(self.app.store.get().owned_augments,
                         ["玻璃大炮强化"])
        self.app.store.update_screen({"scene": "combat"})
        self.assertIsNone(self.app.confirm_candidate(0))  # 非选择场景

    def test_accept_route_suggestion(self):
        self.assertIsNone(self.app.accept_route_suggestion())  # 无建议
        self.app.store.update_manual({"manual_hero_id": SNIPER,
                                      "owned_souvenirs": ["弹鼓"]})
        self.assertEqual(self.app.accept_route_suggestion(), "通用路线")
        state = self.app.store.get()
        self.assertEqual(state.locked_route, "通用路线")
        self.assertEqual(state.opening_souvenir, "弹鼓")
        self.assertIsNone(self.app.accept_route_suggestion())  # 已锁

    def test_hotkey_vk_codes(self):
        class FakeUser32:
            def __init__(self, down):
                self.down = set(down)

            def GetAsyncKeyState(self, vk):
                return 0x8000 if vk in self.down else 0

        ctrl_alt = {0x11, 0x12}
        self.assertTrue(hotkey_pressed(FakeUser32(ctrl_alt | {VK_1}), VK_1))
        self.assertFalse(hotkey_pressed(FakeUser32(ctrl_alt | {VK_1}), VK_L))
        self.assertTrue(hotkey_pressed(FakeUser32(ctrl_alt | {VK_L}), VK_L))


class TestSingleInstance(unittest.TestCase):
    def test_existing_instance_probe(self):
        app = App(DataPack(load_seed()))
        server = serve(app, 0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            self.assertTrue(existing_instance(port))
        finally:
            server.shutdown()
            server.server_close()
        self.assertFalse(existing_instance(port))

    def test_main_second_launch_opens_dashboard_not_crash(self):
        app = App(DataPack(load_seed()))
        server = serve(app, 0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with mock.patch("midway_hud.app.webbrowser.open") as opened:
                code = app_main(["--port", str(port), "--no-screen",
                                 "--no-overlay"])
            self.assertEqual(code, 0)
            opened.assert_called_once_with(f"http://127.0.0.1:{port}/")
        finally:
            server.shutdown()
            server.server_close()


class TestPersistence(unittest.TestCase):
    def test_roundtrip_and_reset_clears(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run_state.json"
            store = StateStore(persist_path=path)
            store.add_manual_item("蝴蝶")
            store.add_owned_augment("玻璃大炮强化")
            store.add_owned_souvenir("弹鼓")
            store.update_manual({"locked_route": "通用路线",
                                 "difficulty": 5, "chapter": 2})
            self.assertTrue(path.exists())
            restored = StateStore(persist_path=path).get()
            self.assertEqual(restored.manual_items, ["蝴蝶"])
            self.assertEqual(restored.owned_augments, ["玻璃大炮强化"])
            self.assertEqual(restored.owned_souvenirs, ["弹鼓"])
            self.assertEqual(restored.opening_souvenir, "弹鼓")
            self.assertEqual(restored.locked_route, "通用路线")
            self.assertEqual(restored.difficulty, 5)
            self.assertEqual(restored.chapter, 2)
            store.reset_run()
            self.assertFalse(path.exists())  # reset 清落盘
            self.assertEqual(
                StateStore(persist_path=path).get().manual_items, [])

    def test_expired_and_corrupt_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run_state.json"
            path.write_text(json.dumps({
                "saved_at": time.time() - 13 * 3600,
                "state": {"manual_items": ["蝴蝶"], "difficulty": 5}}),
                encoding="utf-8")
            state = StateStore(persist_path=path).get()
            self.assertEqual(state.manual_items, [])  # >12h 不恢复
            self.assertEqual(state.difficulty, 0)
            path.write_text("{损坏的 json", encoding="utf-8")
            self.assertEqual(
                StateStore(persist_path=path).get().manual_items, [])
            path.write_text(json.dumps({
                "saved_at": time.time(),
                "state": {"manual_items": "不是列表", "difficulty": "五",
                          "locked_route": 123}}), encoding="utf-8")
            state = StateStore(persist_path=path).get()  # 类型不对忽略
            self.assertEqual(state.manual_items, [])
            self.assertEqual(state.difficulty, 0)
            self.assertEqual(state.locked_route, "")


if __name__ == "__main__":
    unittest.main()
