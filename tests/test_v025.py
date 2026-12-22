"""v0.2.5：路线锁定 / 章节购买顺序 / 强化栏。"""
import copy
import json
import sys
import threading
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from midway_hud.data_pack import DataPack, load_seed
from midway_hud.engine import (buy_order, chapter_buy_order, recommend_all,
                               recommend_augments, recommend_items,
                               recommend_souvenirs, route_status)
from midway_hud.models import RunState, StateStore
from midway_hud.overlay import overlay_text
from midway_hud.server import App, serve

SNIPER = "npc_dota_hero_sniper"
ROUTE = ["艾莫克之鞋", "代达罗斯之殇", "怪蛇之息",
         "雷神之锤", "蝴蝶", "撒旦之邪力"]


class TestRouteLock(unittest.TestCase):
    def setUp(self):
        self.pack = DataPack(load_seed())

    def test_suggested_when_opening_hits_popular(self):
        state = RunState(hero_id=SNIPER, owned_souvenirs=["弹鼓"])
        status = route_status(state, self.pack)
        self.assertFalse(status["locked"])
        self.assertEqual(status["suggested_route"], "通用路线")
        self.assertIn("弹鼓", status["suggested_reason"])

    def test_no_suggestion_when_locked_or_no_hit(self):
        locked = RunState(hero_id=SNIPER, owned_souvenirs=["弹鼓"],
                          locked_route="通用路线")
        self.assertIsNone(route_status(locked, self.pack)["suggested_route"])
        self.assertTrue(route_status(locked, self.pack)["locked"])
        miss = RunState(hero_id=SNIPER, owned_souvenirs=["救命锁链"])
        self.assertIsNone(route_status(miss, self.pack)["suggested_route"])

    def test_locked_weights_route_items_and_demotes_off_route(self):
        base = RunState(hero_id=SNIPER, gold=0, shop_offers=["强袭胸甲"])
        locked = RunState(hero_id=SNIPER, gold=0, shop_offers=["强袭胸甲"],
                          locked_route="通用路线")
        base_by = {r["name"]: r
                   for r in recommend_items(base, self.pack, limit=10)}
        lock_by = {r["name"]: r
                   for r in recommend_items(locked, self.pack, limit=10)}
        self.assertGreater(lock_by["艾莫克之鞋"]["score"],
                           base_by["艾莫克之鞋"]["score"])
        self.assertTrue(any("已锁定路线" in x
                            for x in lock_by["艾莫克之鞋"]["reasons"]))
        self.assertLess(lock_by["强袭胸甲"]["score"],
                        base_by["强袭胸甲"]["score"])
        self.assertFalse(lock_by["强袭胸甲"]["in_route"])
        self.assertTrue(any("降权" in x
                            for x in lock_by["强袭胸甲"]["reasons"]))

    def test_locked_weights_popular_souvenir(self):
        base = RunState(hero_id=SNIPER)
        locked = RunState(hero_id=SNIPER, locked_route="通用路线")
        cands = ["弹鼓", "救命锁链"]
        base_by = {r["name"]: r["score"]
                   for r in recommend_souvenirs(base, self.pack, cands)}
        lock_by = {r["name"]: r["score"]
                   for r in recommend_souvenirs(locked, self.pack, cands)}
        self.assertGreater(lock_by["弹鼓"], base_by["弹鼓"])
        self.assertLess(lock_by["救命锁链"], base_by["救命锁链"])

    def test_multi_route_structure(self):
        # 结构支持多路线：锁定第二条时按第二条推荐（不编造 seed 数据，
        # 这里用内存副本验证结构）
        data = copy.deepcopy(load_seed())
        hero = next(h for h in data["heroes"] if h["id"] == SNIPER)
        hero["routes"].append({"name": "测试路线", "items": ["蝴蝶"] * 6})
        pack = DataPack(data)
        state = RunState(hero_id=SNIPER, locked_route="测试路线")
        self.assertEqual(route_status(state, pack)["active_route"], "测试路线")
        self.assertEqual(route_status(state, pack)["routes"],
                         ["通用路线", "测试路线"])
        # 锁定名对不上时回退第一条且不算已锁
        bad = RunState(hero_id=SNIPER, locked_route="不存在的路线")
        self.assertEqual(route_status(bad, pack)["active_route"], "通用路线")
        self.assertFalse(route_status(bad, pack)["locked"])


class TestChapterBuyOrder(unittest.TestCase):
    def setUp(self):
        self.pack = DataPack(load_seed())

    def test_split_2_2_2(self):
        order = chapter_buy_order(ROUTE, [], chapter=1)
        self.assertEqual([len(c["items"]) for c in order["chapters"]],
                         [2, 2, 2])
        self.assertEqual(order["chapters"][0]["items"][0]["name"], "艾莫克之鞋")
        self.assertEqual(order["next_item"], "艾莫克之鞋")
        self.assertFalse(order["chapter_inferred"])

    def test_infer_chapter_from_owned(self):
        order = chapter_buy_order(ROUTE, ROUTE[:2], chapter=0)
        self.assertEqual(order["current_chapter"], 2)
        self.assertTrue(order["chapter_inferred"])
        self.assertEqual(order["next_item"], "怪蛇之息")
        self.assertTrue(order["chapters"][0]["items"][0]["owned"])
        self.assertTrue(order["chapters"][1]["current"])

    def test_explicit_chapter_wins_and_all_owned(self):
        order = chapter_buy_order(ROUTE, ROUTE[:2], chapter=3)
        self.assertEqual(order["current_chapter"], 3)
        self.assertFalse(order["chapter_inferred"])
        done = chapter_buy_order(ROUTE, ROUTE, chapter=0)
        self.assertIsNone(done["next_item"])
        self.assertEqual(done["owned_count"], 6)

    def test_buy_order_via_state(self):
        state = RunState(hero_id=SNIPER, manual_items=["艾莫克之鞋"])
        order = buy_order(state, self.pack)
        self.assertEqual(order["route"], "通用路线")
        self.assertEqual(order["next_item"], "代达罗斯之殇")
        self.assertIsNone(buy_order(RunState(), self.pack))


class TestAugmentBar(unittest.TestCase):
    def setUp(self):
        self.pack = DataPack(load_seed())

    def test_store_add_remove_dedupe(self):
        store = StateStore()
        self.assertTrue(store.add_owned_augment("玻璃大炮强化"))
        self.assertFalse(store.add_owned_augment("玻璃大炮强化"))
        self.assertFalse(store.add_owned_augment("  "))
        self.assertEqual(store.get().owned_augments, ["玻璃大炮强化"])
        self.assertTrue(store.remove_owned_augment("玻璃大炮强化"))
        self.assertFalse(store.remove_owned_augment("玻璃大炮强化"))
        self.assertEqual(store.get().owned_augments, [])

    def test_manual_whitelist_new_fields(self):
        store = StateStore()
        store.update_manual({"locked_route": "通用路线",
                             "opening_souvenir": "弹鼓",
                             "owned_augments": ["拿走金钱"]})
        state = store.get()
        self.assertEqual(state.locked_route, "通用路线")
        self.assertEqual(state.opening_souvenir, "弹鼓")
        self.assertEqual(state.owned_augments, ["拿走金钱"])
        store.reset_run()
        self.assertEqual(store.get().locked_route, "")
        self.assertEqual(store.get().owned_augments, [])

    def test_duplicate_candidate_tip(self):
        state = RunState(hero_id=SNIPER, owned_augments=["玻璃大炮强化"],
                         augment_candidates=["玻璃大炮强化", "拿走金钱"])
        tips = recommend_augments(state, self.pack)[-1]["reasons"]
        self.assertTrue(any("强化栏已有 1 个" in t for t in tips))
        self.assertTrue(any("同名" in t and "玻璃大炮强化" in t for t in tips))
        self.assertTrue(any("复制器" in t for t in tips))  # 原提示保留

    def test_recommend_all_shape(self):
        state = RunState(hero_id=SNIPER, locked_route="通用路线",
                         owned_augments=["拿走金钱"])
        out = recommend_all(state, self.pack)
        self.assertTrue(out["route"]["locked"])
        self.assertEqual(out["buy_order"]["total"], 6)
        self.assertEqual(out["owned_augments"], ["拿走金钱"])


class TestOverlayV025(unittest.TestCase):
    def _payload(self):
        pack = DataPack(load_seed())
        state = RunState(hero_id=SNIPER, gold=3000, scene="combat",
                         locked_route="通用路线", opening_souvenir="弹鼓",
                         manual_items=["艾莫克之鞋"],
                         owned_augments=["玻璃大炮强化", "拿走金钱"])
        state_dict = state.to_dict()
        state_dict["screen_age_sec"] = 0.4
        return {"state": state_dict,
                "recommendations": recommend_all(state, pack),
                "board": {"cells": ["unknown"] * 24, "recommendations": []}}

    def test_route_buy_augment_lines(self):
        text = overlay_text(self._payload())
        self.assertIn("路线🔒 通用路线 · 开局 弹鼓", text)
        self.assertIn("购装 第1章（推断）: 艾莫克之鞋✓ 代达罗斯之殇←下件", text)
        self.assertIn("强化: 玻璃大炮强化 · 拿走金钱", text)

    def test_suggested_line_and_empty_augment_bar(self):
        pack = DataPack(load_seed())
        state = RunState(hero_id=SNIPER, scene="combat",
                         owned_souvenirs=["弹鼓"])
        state_dict = state.to_dict()
        state_dict["screen_age_sec"] = 0.4
        text = overlay_text({"state": state_dict,
                             "recommendations": recommend_all(state, pack),
                             "board": {}})
        self.assertIn("建议锁定路线「通用路线」", text)
        self.assertNotIn("强化: ", text)


class TestAugmentApi(unittest.TestCase):
    def test_augment_endpoint_and_lock_via_manual(self):
        app = App(DataPack(load_seed()))
        app.store.update_screen({"hero_id": SNIPER, "scene": "augment",
                                 "augment_candidates": ["玻璃大炮强化"]})
        server = serve(app, 0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            def post(path, body):
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    data=json.dumps(body).encode(),
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    return json.loads(resp.read())

            payload = post("/api/augment",
                           {"action": "add", "name": "玻璃大炮强化"})
            self.assertEqual(payload["recommendations"]["owned_augments"],
                             ["玻璃大炮强化"])
            payload = post("/api/manual", {"locked_route": "通用路线",
                                           "opening_souvenir": "弹鼓"})
            self.assertTrue(payload["recommendations"]["route"]["locked"])
            self.assertEqual(payload["recommendations"]["buy_order"]["total"], 6)
            payload = post("/api/augment",
                           {"action": "remove", "name": "玻璃大炮强化"})
            self.assertEqual(payload["recommendations"]["owned_augments"], [])
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                post("/api/augment", {"action": "bogus", "name": "x"})
            self.assertEqual(ctx.exception.code, 400)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
